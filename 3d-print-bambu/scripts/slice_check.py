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
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.etree import ElementTree
from pathlib import Path

DEFAULT_PRINTER = "Bambu Lab A1 0.4 nozzle"
DEFAULT_PROCESS = "0.20mm Standard @BBL A1"
DEFAULT_FILAMENT = "Bambu PETG Basic @BBL A1"
DEFAULT_BED = "Textured PEI Plate"
SLICE_TIMEOUT_S = 900       # крупный стол режется до пары минут; 15 мин — заведомо зависание
MAX_INHERIT_DEPTH = 12      # в системных пресетах цепочка 3–5 уровней; больше — ошибка в файлах
SLICED_3MF = "sliced.gcode.3mf"
PROCESS_PROFILE = "process_profile.json"
KINDS = ("machine", "process", "filament")
AMS_CHOICES = ("unknown", "none", "lite", "hub")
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


def _nozzle_size(value) -> float | None:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return None
    return size if math.isfinite(size) and size > 0 else None


def _physical_nozzle_arg(value: str) -> float:
    size = _nozzle_size(value)
    if size is None:
        raise argparse.ArgumentTypeError("ожидается положительный диаметр сопла в мм")
    return size


def write_presets(workdir: Path, presets: dict) -> dict:
    """Передать подготовленные пресеты CLI и вычислить отпечатки именно этих файлов."""
    hashes = {}
    for kind, data in presets.items():
        contents = json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
        (workdir / f"{kind}.json").write_bytes(contents)
        hashes[kind] = hashlib.sha256(contents).hexdigest()
    return hashes


def build_process_profile(summary: dict, names: dict, presets: dict, preset_hashes: dict,
                          base_process: dict, *, bed: str, orient: bool = False,
                          physical: dict | None = None) -> dict:
    physical = {"nozzle_mm": None, "plate": None, "ams": "unknown", "filament": None} | (physical or {})
    model = _first(presets["machine"].get("printer_model"))
    nozzle = _nozzle_size(_first(presets["machine"].get("nozzle_diameter")))
    actual_nozzle = physical["nozzle_mm"]
    actual_plate = physical["plate"]
    a_series = model in {"Bambu Lab A1", "Bambu Lab A1 mini"}
    issues = []
    if nozzle is not None and actual_nozzle is not None and not math.isclose(nozzle, actual_nozzle):
        issues.append({"code": "nozzle_mismatch", "message":
                       f"Сопло в пресете {nozzle:g} мм, на принтере указано {actual_nozzle:g} мм."})
    if actual_plate and actual_plate.strip().casefold() != bed.strip().casefold():
        issues.append({"code": "plate_mismatch", "message":
                       f"В слайсере выбрана {bed}, на принтере указана {actual_plate}."})
    if a_series and len(summary["plates"]) > 1:
        issues.append({"code": "a1_multi_plate", "message": "Для A1 отправляйте столы по одному."})
    version = summary["studio_version"]
    return {
        "schema": "3d-slice-profile/v1",
        "studio_version": version,
        "studio_version_source": "gcode_header" if version else None,
        "printer_model": model,
        "preset_nozzle_mm": nozzle,
        "material": _first(presets["filament"].get("filament_type")),
        "slicer_plate": bed,
        "physical": physical,
        "presets": {kind: {"name": names[kind], "sha256": preset_hashes[kind]}
                    for kind in KINDS},
        "process_override_keys": sorted(key for key, value in presets["process"].items()
                                        if base_process.get(key) != value),
        "auto_orient": orient,
        "multi_plate_send": "one_plate_at_a_time" if a_series else None,
        "issues": issues,
        "physical_verification": "pending",
    }


def keep_slice(workdir: Path, keep: Path, profile: dict) -> None:
    """Сохранить нарезанный проект, G-code и паспорт в выбранной папке."""
    try:
        keep.mkdir(parents=True, exist_ok=True)
        for path in [workdir / SLICED_3MF, *workdir.glob("plate_*.gcode")]:
            if path.is_file():
                shutil.copy2(path, keep / path.name)
        (keep / PROCESS_PROFILE).write_text(
            json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        raise SliceError(f"не удалось сохранить нарезку и паспорт: {e}", code=1) from None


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


def _studio_version(archive: zipfile.ZipFile, plate_id: int) -> str | None:
    with archive.open(f"Metadata/plate_{plate_id}.gcode") as handle:
        header = handle.read(4096)
    version = re.search(rb"^;[ \t]*BambuStudio[ \t-]+(\d+(?:\.\d+){1,3}(?:[-+][\w.-]+)?)\b",
                        header, re.MULTILINE)
    return version[1].decode("ascii") if version else None


def _plate_metadata(xml: str | bytes) -> list[tuple[str | None, dict]]:
    plates = []
    for plate in ElementTree.fromstring(xml).findall("plate"):
        meta = {node.get("key"): node.get("value") for node in plate.findall("metadata")}
        flags = {key: {"true": True, "false": False}.get(meta.get(key))
                 for key in ("support_used", "outside")}
        flags["warnings"] = [node.get("msg") for node in plate.findall("warning") if node.get("msg")]
        plates.append((meta.get("index"), flags))
    return plates


def parse_slice_info(xml: str) -> list[dict]:
    """По столам из Metadata/slice_info.config: поддержки, вне стола, предупреждения."""
    return [details for _, details in _plate_metadata(xml)]


def _archive_guard(archive: zipfile.ZipFile) -> None:
    entries = archive.infolist()
    if len(entries) > 20_000 or sum(item.file_size for item in entries) > 2 * 1024 ** 3:
        raise SliceError("3MF превышает лимит распакованного архива", code=1)
    names = set()
    for item in entries:
        name = item.filename
        parts = name.replace("\\", "/").split("/")
        if name.startswith(("/", "\\")) or ".." in parts or ":" in parts[0] or name in names:
            raise SliceError("3MF содержит небезопасный или повторный путь", code=1)
        names.add(name)
    try:
        metadata = archive.getinfo("Metadata/slice_info.config")
    except KeyError:
        return
    if metadata.file_size > 4 * 1024 ** 2:
        raise SliceError("метаданные 3MF превышают 4 МиБ", code=1)


def _line_type_counts(path: Path) -> dict:
    counts = {}
    with zipfile.ZipFile(path) as archive:
        _archive_guard(archive)
        for name in archive.namelist():
            if not re.fullmatch(r"Metadata/plate_\d+\.gcode", name):
                continue
            with archive.open(name) as stream:
                for line in stream:
                    match = re.match(rb";\s*(?:FEATURE|TYPE)\s*:\s*(.+?)\s*$", line)
                    if match:
                        key = match[1].decode("utf-8", errors="replace")
                        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def summarize(workdir: Path, filament: dict, price_per_kg: float | None, process_code: int = 0) -> dict:
    """Сводка по результатам нарезки в папке workdir."""
    result_file = workdir / "result.json"
    if not result_file.is_file():
        raise SliceError("слайсер не записал result.json", code=1)
    try:
        res = json.loads(result_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise SliceError(f"не удалось прочитать result.json: {e}", code=1) from None
    if not isinstance(res, dict):
        raise SliceError("неверный формат result.json", code=1)
    return_code = res.get("return_code")
    if type(return_code) is not int:
        raise SliceError("result.json не содержит код нарезки", code=1)
    if process_code and return_code == 0:
        raise SliceError(f"Bambu Studio завершился с кодом {process_code}, хотя result.json сообщает об успехе", code=1)
    result_plates = res.get("sliced_plates", [])
    if not isinstance(result_plates, list) or any(not isinstance(plate, dict) for plate in result_plates):
        raise SliceError("неверный список столов в result.json", code=1)
    info = {}
    studio_version = None
    if return_code == 0:
        if not result_plates:
            raise SliceError("result.json не содержит нарезанных столов", code=1)
        if any(type(plate.get("id")) is not int or plate["id"] < 1 for plate in result_plates):
            raise SliceError("result.json содержит стол без корректного id", code=1)
        ids = {str(plate["id"]) for plate in result_plates}
        try:
            with zipfile.ZipFile(workdir / SLICED_3MF) as archive:
                _archive_guard(archive)
                metadata = _plate_metadata(archive.read("Metadata/slice_info.config"))
                files = {entry.filename for entry in archive.infolist() if entry.file_size > 0}
                if any(f"Metadata/plate_{plate_id}.gcode" not in files for plate_id in ids):
                    raise SliceError("3MF не содержит G-code для всех нарезанных столов", code=1)
                studio_version = _studio_version(archive, result_plates[0]["id"])
        except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as e:
            raise SliceError(f"не удалось проверить поддержки и выход за стол в 3MF: {e}", code=1) from None
        info = dict(metadata)
        if len(info) != len(metadata) or len(ids) != len(result_plates) or ids != info.keys():
            raise SliceError("столы в 3MF и result.json не совпадают", code=1)
        if any(details[key] is None for details in info.values() for key in ("support_used", "outside")):
            raise SliceError("3MF не подтверждает поддержки или выход за стол", code=1)
    plates = []
    for i, p in enumerate(result_plates, start=1):
        plate_id = p.get("id", i)
        g = sum(x.get("total_used_g", 0.0) for x in p.get("filaments", []))
        gcode = workdir / f"plate_{plate_id}.gcode"
        head = parse_gcode_header(gcode.read_text(encoding="utf-8", errors="replace")[:200_000]) \
            if gcode.is_file() else {}
        if g <= 0 and head.get("length_mm"):
            g = grams_from_length(head["length_mm"], filament)  # CLI иногда пишет 0 г — считаем по длине
        extra = info.get(str(plate_id), {})
        raw_warnings = [p.get("warning_message", "")] + extra.get("warnings", [])
        warnings = list(dict.fromkeys(w for w in raw_warnings if w and w not in IGNORED_WARNINGS))
        plates.append({"plate": plate_id, "time_s": round(p.get("total_predication", 0.0)),
                       "grams": round(g, 1), "length_m": round(head.get("length_mm", 0.0) / 1000, 2),
                       "objects": [o.get("name") for o in p.get("objects", [])],
                       "support_used": extra.get("support_used"),
                       "outside": extra.get("outside"),
                       "warnings": warnings})
    total_g = round(sum(p["grams"] for p in plates), 1)
    outside = any(p["outside"] for p in plates)
    return {"ok": return_code == 0 and not outside,
            "message": "деталь вне стола" if outside else res.get("error_string", ""),
            "plates": plates,
            "studio_version": studio_version,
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
    profile = s.get("process_profile", {})
    if profile.get("studio_version"):
        lines.append(f"  Bambu Studio {profile['studio_version']}")
    lines.extend(f"  предупреждение: {issue['message']}" for issue in profile.get("issues", []))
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
                keep: Path | None = None, price_per_kg: float | None = None,
                line_types: bool = False, *, physical_nozzle_mm: float | None = None,
                physical_plate: str | None = None, ams: str = "unknown",
                loaded_filament: str | None = None) -> dict:
    """Нарезать STL и вернуть сводку (словарь); при ошибке — SliceError."""
    exe = find_slicer()
    if not exe:
        raise SliceError("Bambu Studio не найден: установите его или задайте BAMBU_STUDIO=<путь к bambu-studio>")
    missing = [str(p) for p in stls if not p.is_file()]
    if missing:
        raise SliceError(f"нет файлов: {', '.join(missing)}")
    if physical_nozzle_mm is not None and _nozzle_size(physical_nozzle_mm) is None:
        raise SliceError("диаметр установленного сопла должен быть положительным")
    if ams not in AMS_CHOICES:
        raise SliceError("значение AMS должно быть unknown, none, lite или hub")
    roots = preset_roots()
    base_process = load_preset("process", process, roots)
    presets = {"machine": load_preset("machine", printer, roots),
               "process": apply_overrides(base_process, infill, sets or []),
               "filament": load_preset("filament", filament, roots)}
    physical = {"nozzle_mm": _nozzle_size(physical_nozzle_mm), "plate": physical_plate,
                "ams": ams, "filament": loaded_filament}
    workdir = Path(tempfile.mkdtemp(prefix="slice_check_"))
    try:
        preset_hashes = write_presets(workdir, presets)
        cmd = [str(exe), "--arrange", "1", "--curr-bed-type", bed,
               "--load-settings", f"{workdir / 'machine.json'};{workdir / 'process.json'}",
               "--load-filaments", str(workdir / "filament.json"),
               "--slice", "0", "--outputdir", str(workdir), "--export-3mf", SLICED_3MF]
        if orient:
            cmd[1:1] = ["--orient", "1"]
        cmd += [str(p.resolve()) for p in stls]
        try:
            run = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, errors="replace",
                                 timeout=SLICE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise SliceError(f"слайсер не ответил за {SLICE_TIMEOUT_S} с", code=1) from None
        except OSError as e:
            raise SliceError(f"не удалось запустить Bambu Studio: {e}") from None
        tail = (run.stdout + "\n" + run.stderr).strip()[-800:]
        try:
            s = summarize(workdir, presets["filament"], price_per_kg, process_code=run.returncode)
        except (TypeError, ValueError, OverflowError, AttributeError, OSError) as e:
            raise SliceError(f"неверные данные результата Bambu Studio: {e}", code=1) from None
        except SliceError as e:
            code_note = f"\nКод процесса Bambu Studio: {run.returncode}" if run.returncode else ""
            raise SliceError(f"{e}{code_note}\n{tail}".rstrip(), e.code) from None
        if line_types and s["ok"]:
            s["line_types"] = _line_type_counts(workdir / SLICED_3MF)
        names = {"machine": printer, "process": process, "filament": filament}
        s["process_profile"] = build_process_profile(s, names, presets, preset_hashes, base_process,
                                                     bed=bed, orient=orient, physical=physical)
        if keep and s["ok"]:
            keep_slice(workdir, keep, s["process_profile"])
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
    ap.add_argument("--physical-nozzle-mm", type=_physical_nozzle_arg, help="фактический диаметр сопла в мм")
    ap.add_argument("--physical-plate", help="тип пластины, установленной на принтере")
    ap.add_argument("--ams", choices=AMS_CHOICES, default="unknown", help="фактически подключённый AMS")
    ap.add_argument("--loaded-filament", help="фактически загруженный пластик")
    ap.add_argument("--infill", help="заполнение, например 15%% (по умолчанию — как в пресете печати)")
    ap.add_argument("--set", action="append", default=[], metavar="КЛЮЧ=ЗНАЧЕНИЕ",
                    help="заменить параметр пресета печати, например wall_loops=3 (можно несколько)")
    ap.add_argument("--orient", action="store_true", help="разрешить слайсеру повернуть деталь")
    ap.add_argument("--price", type=float, default=float(os.environ.get("FILAMENT_PRICE", 0) or 0) or None,
                    help="цена пластика, ₽/кг — для оценки стоимости")
    ap.add_argument("--keep", type=Path, help="сохранить сюда нарезанный .gcode.3mf, G-code и паспорт")
    ap.add_argument("--json", action="store_true", help="вывести JSON")
    ap.add_argument("--line-types", action="store_true", help="сводка Line Type из G-code в JSON")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251
    try:
        s = slice_files(args.stl, args.printer, args.process, args.filament, args.bed, args.infill,
                        args.set, args.orient, args.keep, args.price, args.line_types,
                        physical_nozzle_mm=args.physical_nozzle_mm, physical_plate=args.physical_plate,
                        ams=args.ams, loaded_filament=args.loaded_filament)
    except SliceError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return e.code
    if args.json:
        # -I keeps the project directory off sys.path. Load only our own helper.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            from efficiency import evidence_fields, compact_json, sha256
        finally:
            sys.path.pop(0)
        input_hashes = [sha256(path) for path in args.stl]
        combined = input_hashes[0] if len(input_hashes) == 1 else hashlib.sha256(
            compact_json(input_hashes).encode("utf-8")).hexdigest()
        s.update(evidence_fields(
            "PROVEN" if s["ok"] else "HEURISTIC", Path(__file__), combined,
            ["Physical printability has not been verified."],
            printer=args.printer, process=args.process, filament=args.filament,
        ))
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print(text_report(s, args.filament))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
