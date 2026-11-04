"""Нарезать STL в Bambu Studio без окна и узнать точные время печати и массу пластика.

Только стандартная библиотека Python. Нужен установленный Bambu Studio (проверено на 02.08).
    python -I slice_check.py деталь.stl [ещё.stl ...] [--infill 15%] [--price 1200] [--keep папка] [--json]

Все переданные STL кладутся на один стол (Bambu Studio сам расставит; не влезут — займут ещё столы).
Пресеты по умолчанию — принтер и пластик пользователя, их можно задать переменными окружения:
  BAMBU_PRINTER="Bambu Lab A1 0.4 nozzle"     пресет принтера (имя как в Bambu Studio);
  BAMBU_PROCESS="0.20mm Standard @BBL A1"     пресет печати (слой, стенки, заполнение);
  BAMBU_FILAMENT="Bambu PETG Basic @BBL A1"   пресет пластика;
  BAMBU_BED="Textured PEI Plate"              тип стола (с Cool Plate PETG не режется);
  BAMBU_STUDIO=путь к bambu-studio.exe        если установлен не в обычную папку;
  FILAMENT_PRICE=1200                          цена пластика, ₽ за кг (для оценки стоимости).

Почему не просто --load-settings с системным пресетом: пресеты Bambu наследуют друг друга («inherits»), а CLI
наследование не разворачивает — молча берёт PLA и пишет массу 0 г. Скрипт сам собирает полный пресет.

Код возврата: 0 — нарезано, 1 — слайсер сообщил ошибку или деталь вне стола, 2 — нет слайсера/пресета/файла.
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

DEFAULT_PRINTER = "Bambu Lab A1 0.4 nozzle"
DEFAULT_PROCESS = "0.20mm Standard @BBL A1"
DEFAULT_FILAMENT = "Bambu PETG Basic @BBL A1"
DEFAULT_BED = "Textured PEI Plate"
SLICE_TIMEOUT_S = 900       # крупный стол режется до пары минут; 15 мин — заведомо зависание
MAX_INHERIT_DEPTH = 12      # в системных пресетах цепочка 3–5 уровней; больше — ошибка в файлах
KINDS = ("machine", "process", "filament")
# Служебные предупреждения слайсера, не относящиеся к модели (таймлапс без камеры-«традиционного» режима).
IGNORED_WARNINGS = {"not_support_traditional_timelapse"}


class SliceError(Exception):
    """Ошибка с понятным текстом для пользователя; code — код возврата."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def find_slicer() -> Path | None:
    """Путь к bambu-studio: переменная BAMBU_STUDIO, обычные папки установки, PATH."""
    env = os.environ.get("BAMBU_STUDIO")
    candidates = [Path(env)] if env else []
    candidates += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Bambu Studio" / "bambu-studio.exe",
                   Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")]
    for c in candidates:
        if c.is_file():
            return c
    found = shutil.which("bambu-studio") or shutil.which("BambuStudio")
    return Path(found) if found else None


def preset_roots() -> list[Path]:
    """Папки пресетов: сначала свои (user/*), потом системные (system/BBL). Переменная BAMBU_PRESETS — своя папка."""
    roots: list[Path] = []
    if os.environ.get("BAMBU_PRESETS"):
        roots.append(Path(os.environ["BAMBU_PRESETS"]))
    base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "BambuStudio"
    if not base.is_dir():
        base = Path.home() / "Library" / "Application Support" / "BambuStudio"
    user = base / "user"
    if user.is_dir():
        roots += sorted(p for p in user.iterdir() if p.is_dir())
    roots.append(base / "system" / "BBL")
    return roots


def _find_file(kind: str, name: str, roots: list[Path]) -> Path:
    for root in roots:
        p = root / kind / f"{name}.json"
        if p.is_file():
            return p
    known = sorted({p.stem for r in roots if (r / kind).is_dir() for p in (r / kind).glob("*.json")})
    close = difflib.get_close_matches(name, known, n=5, cutoff=0.4)
    hint = f" Похожие: {', '.join(close)}" if close else ""
    raise SliceError(f"пресет {kind} «{name}» не найден в {', '.join(str(r) for r in roots)}.{hint}")


def load_preset(kind: str, name: str, roots: list[Path], depth: int = 0) -> dict:
    """Пресет со всей цепочкой наследования, развёрнутый в один словарь (потомок переопределяет предка)."""
    if depth > MAX_INHERIT_DEPTH:
        raise SliceError(f"пресет {kind} «{name}»: слишком длинная цепочка inherits (зацикливание?)")
    data = json.loads(_find_file(kind, name, roots).read_text(encoding="utf-8"))
    parent = data.get("inherits")
    merged = load_preset(kind, parent, roots, depth + 1) if parent else {}
    merged.update(data)
    merged.pop("inherits", None)
    return merged


def apply_overrides(process: dict, infill: str | None, sets: list[str]) -> dict:
    """Новая копия пресета печати с заменой заполнения и ключей вида key=value."""
    out = dict(process)
    if infill:
        out["sparse_infill_density"] = infill if infill.endswith("%") else f"{infill}%"
    for item in sets:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise SliceError(f"--set {item!r}: нужно ключ=значение")
        out[key.strip()] = value.strip()
    return out


def _first(value, default=None):
    """В пресетах Bambu числа часто лежат списком строк: ["1.27"]."""
    if isinstance(value, list):
        value = value[0] if value else default
    return default if value in (None, "") else value


def grams_from_length(length_mm: float, filament: dict) -> float:
    """Масса по длине нити: π·(d/2)²·L·ρ."""
    d = float(_first(filament.get("filament_diameter"), 1.75))
    rho = float(_first(filament.get("filament_density"), 1.27))
    return math.pi * (d / 2) ** 2 * length_mm * rho / 1000.0


def parse_gcode_header(text: str) -> dict:
    """Длина и масса нити из шапки G-code («; total filament length [mm] : 1177.89»)."""
    out = {}
    for key, pat in (("length_mm", r"total filament length \[mm\]\s*:\s*([\d.]+)"),
                     ("weight_g", r"total filament weight \[g\]\s*:\s*([\d.]+)")):
        m = re.search(pat, text)
        if m:
            out[key] = float(m.group(1))
    return out


def parse_slice_info(xml: str) -> list[dict]:
    """По столам из Metadata/slice_info.config: поддержки, вне стола, предупреждения."""
    plates = []
    for block in re.findall(r"<plate>(.*?)</plate>", xml, flags=re.S):
        meta = dict(re.findall(r'<metadata key="([^"]+)" value="([^"]*)"', block))
        plates.append({"support_used": meta.get("support_used") == "true",
                       "outside": meta.get("outside") == "true",
                       "warnings": re.findall(r'<warning msg="([^"]+)"', block)})
    return plates


def summarize(workdir: Path, filament: dict, price_per_kg: float | None) -> dict:
    """Сводка по результатам нарезки в папке workdir."""
    result_file = workdir / "result.json"
    if not result_file.is_file():
        raise SliceError("слайсер не записал result.json — смотрите вывод Bambu Studio выше", code=1)
    res = json.loads(result_file.read_text(encoding="utf-8"))
    info: list[dict] = []
    for f in workdir.glob("*.3mf"):
        with zipfile.ZipFile(f) as z:
            if "Metadata/slice_info.config" in z.namelist():
                info = parse_slice_info(z.read("Metadata/slice_info.config").decode("utf-8", "replace"))
    plates = []
    for i, p in enumerate(res.get("sliced_plates", [])):
        g = sum(x.get("total_used_g", 0.0) for x in p.get("filaments", []))
        gcode = workdir / f"plate_{p.get('id', i + 1)}.gcode"
        head = parse_gcode_header(gcode.read_text(encoding="utf-8", errors="replace")[:200_000]) \
            if gcode.is_file() else {}
        if g <= 0 and head.get("length_mm"):
            g = grams_from_length(head["length_mm"], filament)  # CLI иногда пишет 0 г — считаем по длине
        extra = info[i] if i < len(info) else {}
        raw_warnings = [p.get("warning_message", "")] + extra.get("warnings", [])
        warnings = list(dict.fromkeys(w for w in raw_warnings if w and w not in IGNORED_WARNINGS))
        plates.append({"plate": p.get("id", i + 1), "time_s": round(p.get("total_predication", 0.0)),
                       "grams": round(g, 1), "length_m": round(head.get("length_mm", 0.0) / 1000, 2),
                       "objects": [o.get("name") for o in p.get("objects", [])],
                       "support_used": extra.get("support_used", False),
                       "outside": extra.get("outside", False),
                       "warnings": warnings})
    total_g = round(sum(p["grams"] for p in plates), 1)
    return {"ok": res.get("return_code", -1) == 0 and not any(p["outside"] for p in plates),
            "message": res.get("error_string", ""), "plates": plates,
            "total_time_s": sum(p["time_s"] for p in plates), "total_grams": total_g,
            "cost": round(total_g * price_per_kg / 1000, 1) if price_per_kg else None,
            "infill": res.get("sparse_infill_density"), "wall_loops": res.get("wall_loops"),
            "layer_height": round(res.get("layer_height", 0.0), 3)}


def hms(seconds: float) -> str:
    """1326 → «22 мин», 5000 → «1 ч 23 мин»."""
    m = round(seconds / 60)
    return f"{m // 60} ч {m % 60} мин" if m >= 60 else f"{m} мин"


def text_report(s: dict, filament_name: str) -> str:
    """Короткий отчёт для чата."""
    head = (f"нарезано: {filament_name}, слой {s['layer_height']} мм, стенок {s['wall_loops']}, "
            f"заполнение {s['infill']} %") if s["ok"] else f"ОШИБКА слайсера: {s['message']}"
    lines = [head]
    for p in s["plates"]:
        flags = []
        if p["support_used"]:
            flags.append("с поддержками")
        if p["outside"]:
            flags.append("ВНЕ СТОЛА")
        lines.append(f"  стол {p['plate']}: {hms(p['time_s'])}, {p['grams']} г ({p['length_m']} м)"
                     + (f", {', '.join(flags)}" if flags else ""))
        lines += [f"    предупреждение: {w}" for w in p["warnings"]]
    total = f"итого: {hms(s['total_time_s'])}, {s['total_grams']} г"
    if s["cost"] is not None:
        total += f", пластик ≈ {s['cost']:g} ₽"
    lines.append(total)
    return "\n".join(lines)


def slice_files(stls: list[Path], printer: str, process: str, filament: str, bed: str,
                infill: str | None = None, sets: list[str] | None = None, orient: bool = False,
                keep: Path | None = None, price_per_kg: float | None = None) -> dict:
    """Нарезать STL и вернуть сводку (словарь); при ошибке — SliceError."""
    exe = find_slicer()
    if not exe:
        raise SliceError("Bambu Studio не найден: установите его или задайте BAMBU_STUDIO=<путь к bambu-studio>")
    missing = [str(p) for p in stls if not p.is_file()]
    if missing:
        raise SliceError(f"нет файлов: {', '.join(missing)}")
    roots = preset_roots()
    presets = {"machine": load_preset("machine", printer, roots),
               "process": apply_overrides(load_preset("process", process, roots), infill, sets or []),
               "filament": load_preset("filament", filament, roots)}
    workdir = Path(tempfile.mkdtemp(prefix="slice_check_"))
    try:
        for kind in KINDS:
            (workdir / f"{kind}.json").write_text(json.dumps(presets[kind], ensure_ascii=False), encoding="utf-8")
        out3mf = "sliced.gcode.3mf"
        cmd = [str(exe), "--arrange", "1", "--curr-bed-type", bed,
               "--load-settings", f"{workdir / 'machine.json'};{workdir / 'process.json'}",
               "--load-filaments", str(workdir / "filament.json"),
               "--slice", "0", "--outputdir", str(workdir), "--export-3mf", out3mf]
        if orient:
            cmd[1:1] = ["--orient", "1"]
        cmd += [str(p.resolve()) for p in stls]
        try:
            run = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, errors="replace",
                                 timeout=SLICE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise SliceError(f"слайсер не ответил за {SLICE_TIMEOUT_S} с", code=1) from None
        try:
            s = summarize(workdir, presets["filament"], price_per_kg)
        except SliceError as e:
            tail = (run.stdout + run.stderr).strip()[-800:]
            raise SliceError(f"{e}\n{tail}", e.code) from None
        if keep:
            keep.mkdir(parents=True, exist_ok=True)
            for f in [workdir / out3mf, *workdir.glob("plate_*.gcode")]:
                if f.is_file():
                    shutil.copy2(f, keep / f.name)
            s["kept"] = str(keep)
        return s
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stl", nargs="+", type=Path)
    ap.add_argument("--printer", default=os.environ.get("BAMBU_PRINTER", DEFAULT_PRINTER))
    ap.add_argument("--process", default=os.environ.get("BAMBU_PROCESS", DEFAULT_PROCESS))
    ap.add_argument("--filament", default=os.environ.get("BAMBU_FILAMENT", DEFAULT_FILAMENT))
    ap.add_argument("--bed", default=os.environ.get("BAMBU_BED", DEFAULT_BED), help="тип стола")
    ap.add_argument("--infill", help="заполнение, например 15%% (по умолчанию — как в пресете печати)")
    ap.add_argument("--set", action="append", default=[], metavar="КЛЮЧ=ЗНАЧЕНИЕ",
                    help="заменить параметр пресета печати, например wall_loops=3 (можно несколько)")
    ap.add_argument("--orient", action="store_true", help="разрешить слайсеру повернуть деталь")
    ap.add_argument("--price", type=float, default=float(os.environ.get("FILAMENT_PRICE", 0) or 0) or None,
                    help="цена пластика, ₽/кг — для оценки стоимости")
    ap.add_argument("--keep", type=Path, help="сохранить сюда нарезанный .gcode.3mf и G-code")
    ap.add_argument("--json", action="store_true", help="вывести JSON")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251
    try:
        s = slice_files(args.stl, args.printer, args.process, args.filament, args.bed, args.infill,
                        args.set, args.orient, args.keep, args.price)
    except SliceError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return e.code
    print(json.dumps(s, ensure_ascii=False, indent=2) if args.json else text_report(s, args.filament))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
