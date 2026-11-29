"""Настройки печати Bambu Studio для Bambu Lab A1: подобрать, проверить, прогнать слайсером.

Зачем: поддержки, стенки, кайму и скорости выбирают по форме детали, а не «на глаз» и не по
скопированным таблицам. Скрипт читает настоящие пресеты из установленного Bambu Studio,
применяет правила памятки (references/print-settings-core.md) и пишет JSON, который понятен
и человеку, и слайсеру.

Запуск (нужны trimesh, numpy, scipy и установленный Bambu Studio; Python figkit подходит):
    python print_settings.py pick модель.stl --class корпус [--priority прочность|вид|точность|скорость]
        [--material petg|pla|petg-hf|tpu|abs|asa|pla-cf | --filament "Имя пресета @BBL A1"]
        [--ams lite|hub|none] [--hardened-nozzle] [--supports auto|on|off] [--rotate N]
        [--request "текст запроса"] [--no-geo] [--out настройки.json] [--json]
    python print_settings.py validate настройки.json
    python print_settings.py slice настройки.json [--baseline] [--keep папка] [--no-iterate] [--json]
    python print_settings.py presets [--filament "Имя пресета"]      таблицы пресетов из Studio
    python print_settings.py keys [слово]                              белый список ключей

Что делает код, а что модель:
  код      отчёт по геометрии (geo_report.py), выбор пресета по классу, правила GR1-GR12,
           решение по поддержкам, ворота PG, проверка значений, слайсер
  модель   класс детали и приоритет по словам пользователя, до 3 правок ключей из белого списка
           (каждая с причиной), шаги, которые делаются только в интерфейсе
  человек  предпросмотр слайса и решение печатать

Границы: геометрия считается по сетке приближённо (сечения и лучи - выборка), слайсер -
единственный судья времени, массы и того, где реально встанут поддержки.

Код возврата: 0 - готово, 1 - есть ошибки (проверка не пройдена, preflight, слайсер), 2 - файл/аргумент.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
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

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ.get("BAMBU_BASE", Path.home() / ".claude" / "skills" / "3d-print-bambu"))
for _p in (str(HERE), str(BASE / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from efficiency import evidence_fields, sha256

import geo_report as gr  # noqa: E402
import slice_check as sc  # noqa: E402

WHITELIST = json.loads((HERE / "print_keys.json").read_text(encoding="utf-8"))
RULES: dict = WHITELIST["keys"]
SCHEMA = "print-settings/3"
BED_DEFAULT = os.environ.get("BAMBU_BED", "Textured PEI Plate")
PRINTER_DEFAULT = os.environ.get("BAMBU_PRINTER", "Bambu Lab A1 0.4 nozzle")
FILAMENT_DEFAULT = os.environ.get("BAMBU_FILAMENT", "Bambu PETG Basic @BBL A1")
MATERIALS = {
    "pla": "Bambu PLA Basic @BBL A1", "petg": "Bambu PETG Basic @BBL A1", "petg-hf": "Bambu PETG HF @BBL A1",
    "tpu": "Bambu TPU 95A @BBL A1", "abs": "Bambu ABS @BBL A1", "asa": "Bambu ASA @BBL A1 0.4 nozzle",
    "pla-cf": "Bambu PLA-CF @BBL A1",
}
SPEED_KEYS = ("outer_wall_speed", "inner_wall_speed", "sparse_infill_speed", "top_surface_speed",
              "internal_solid_infill_speed", "bridge_speed", "support_speed")
BRIDGE_MM = 10.0
SMALL_SUPPORT_AREA = 50.0
SMALL_SUPPORT_SHARE = 0.05

CLASSES = {
    "prototype": dict(ru="прототип", keys=("прототип", "чернов", "draft", "посадк", "пригонк"),
                      process="0.28mm Extra Draft @BBL A1", walls=(2, 2), top=4, bottom=3,
                      infill=("8%", "10%"), pattern="grid", style="tree_hybrid"),
    "decor": dict(ru="декор, фигурка", keys=("декор", "фигурк", "миниатюр", "статуэт", "персонаж", "моделька"),
                  process="0.12mm High Quality @BBL A1", walls=(2, 3), top=5, bottom=5,
                  infill=("10%", "10%"), pattern="gyroid", style="tree_slim"),
    "visible": dict(ru="видимая поверхность", keys=("видим", "гаджет", "подставк", "держател"),
                    process="0.16mm High Quality @BBL A1", walls=(3, 3), top=6, bottom=4,
                    infill=("10%", "15%"), pattern="gyroid", style="tree_hybrid"),
    "household": dict(ru="бытовая деталь", keys=("быт", "корпус", "крепеж", "крепёж", "запчаст", "полк", "ящик", "крючок"),
                      process="0.20mm Standard @BBL A1", walls=(3, 3), top=5, bottom=3,
                      infill=("15%", "15%"), pattern="gyroid", style="tree_hybrid"),
    "strength": dict(ru="нагруженная механика", keys=("нагрузк", "механик", "прочност", "рычаг", "срез", "зажим", "стяжк", "шарнир"),
                     process="0.20mm Strength @BBL A1", walls=(4, 6), top=5, bottom=3,
                     infill=("20%", "25%"), pattern="gyroid", style="tree_hybrid"),
    "panel": dict(ru="крупная плоская панель", keys=("панел", "пластина", "плит"),
                  process="0.20mm Standard @BBL A1", walls=(3, 4), top=5, bottom=4,
                  infill=("10%", "15%"), pattern="gyroid", style="snug"),
    "container": dict(ru="ёмкость, герметичность", keys=("ёмкост", "емкост", "герметич", "бак", "лоток", "контейнер", "воронк"),
                      process="0.20mm Standard @BBL A1", walls=(4, 4), top=6, bottom=4,
                      infill=("15%", "20%"), pattern="gyroid", style="tree_hybrid", nozzle_delta=5),
    "vase": dict(ru="ваза, кашпо", keys=("ваз", "кашпо", "горшок"),
                 process="0.20mm Standard @BBL A1", walls=(1, 1), top=0, bottom=3,
                 infill=("0%", "0%"), pattern="grid", style=None),
    "flexible": dict(ru="гибкая деталь", keys=("гибк", "tpu", "резин", "амортиз", "бампер", "ремешок"),
                     process="0.20mm Standard @BBL A1", walls=(2, 3), top=4, bottom=4,
                     infill=("10%", "20%"), pattern="gyroid", style="tree_hybrid"),
    "text": dict(ru="мелкий текст, резьба", keys=("текст", "резьб", "надпис", "шрифт"),
                 process="0.12mm High Quality @BBL A1", walls=(3, 3), top=5, bottom=5,
                 infill=("10%", "15%"), pattern="gyroid", style="tree_hybrid"),
}
PRIORITIES = {"прочность": "strength", "strength": "strength", "прочн": "strength",
              "вид": "appearance", "внешний вид": "appearance", "appearance": "appearance",
              "точность": "accuracy", "accuracy": "accuracy",
              "скорость": "speed", "speed": "speed"}


class SettingsError(Exception):
    """Ошибка с понятным текстом для пользователя."""


def to_float(value) -> float | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return None
    return None


def same_value(a, b) -> bool:
    fa, fb = to_float(a), to_float(b)
    if fa is not None and fb is not None:
        return abs(fa - fb) < 1e-9
    return str(a).strip().lower() == str(b).strip().lower()


def to_slicer(value, spec: dict) -> str:
    if spec["type"] == "bool":
        return "1" if to_float(value) == 1 else "0"
    number = to_float(value)
    if spec["type"] == "percent":
        return f"{number:g}%" if number is not None else str(value)
    return f"{number:g}" if number is not None else str(value)


def parse_class(text: str) -> str | None:
    low = (text or "").lower()
    for name, spec in CLASSES.items():
        if any(key in low for key in spec["keys"]):
            return name
    return None


def choose(lo, hi, priority: str, unit: str):
    if priority == "speed":
        return lo
    if priority == "strength":
        return hi
    a, b = to_float(lo), to_float(hi)
    mid = (a + b) / 2 if (a is not None and b is not None) else (a if a is not None else b)
    if unit == "int":
        return int(round(mid))
    return f"{mid:g}%"


def resolve_filament(name: str, roots) -> tuple[str, dict]:
    try:
        return name, sc.load_preset("filament", name, roots)
    except sc.SliceError as exc:
        folder = next((r / "filament" for r in roots if (r / "filament").is_dir()), None)
        if folder:
            cands = [p.stem for p in folder.glob(f"{name}*.json")
                     if "A1 mini" not in p.stem and "A1M" not in p.stem and "nozzle" not in p.stem.split("@")[-1]]
            if len(cands) == 1:
                return cands[0], sc.load_preset("filament", cands[0], roots)
        raise SettingsError(str(exc)) from None


class Context:
    """Пресеты из установленного Studio: станок, процесс, филамент (развёрнутые по inherits)."""

    def __init__(self, printer: str, process: str, filament: str) -> None:
        self.roots = sc.preset_roots()
        self.printer = printer
        self.process_name = process
        try:
            self.machine = sc.load_preset("machine", printer, self.roots)
            self.process = sc.load_preset("process", process, self.roots)
            self.filament_name, self.filament = resolve_filament(filament, self.roots)
        except sc.SliceError as exc:
            raise SettingsError(str(exc)) from None
        found = re.search(r"(\d\.\d) nozzle", printer)
        self.nozzle = float(found.group(1)) if found else 0.4

    def base_for(self, spec: dict) -> dict:
        return {"filament": self.filament, "machine": self.machine}.get(spec.get("scope"), self.process)

    @property
    def filament_type(self) -> str:
        ftype = str(sc._first(self.filament.get("filament_type"), "")).upper()
        return "TPU" if ftype == "TPU-AMS" else ftype

    @property
    def required_hrc(self) -> float:
        return to_float(sc._first(self.filament.get("required_nozzle_HRC"))) or 0.0


def studio_version(exe: Path) -> str | None:
    try:
        env = os.environ.copy()
        env["PRINT_SETTINGS_STUDIO_EXE"] = str(exe)
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-Item -LiteralPath $env:PRINT_SETTINGS_STUDIO_EXE).VersionInfo.FileVersion"],
                             capture_output=True, text=True, timeout=30, env=env).stdout.strip()
        return out or None
    except Exception:
        return None


class Builder:
    """Собирает overrides вида {ключ: {value, reason, source}}; совпадающее с базой не пишет."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.overrides: dict = {}
        self.filament_overrides: dict = {}
        self.rules: list[str] = []
        self.manual: list[str] = []
        self.checks: list[str] = []
        self.warnings: list[str] = []
        self.assumptions: list[str] = []

    def set(self, key: str, value, reason: str, source: str) -> None:
        spec = RULES.get(key)
        if spec is None:
            raise SettingsError(f"ключ {key} не входит в белый список print_keys.json")
        target = self.filament_overrides if spec.get("scope") == "filament" else self.overrides
        base = self.ctx.base_for(spec)
        if key in base and same_value(value, base[key]):
            return
        target[key] = {"value": value, "reason": reason, "source": source}

    def rule(self, rule_id: str, text: str) -> None:
        if rule_id not in self.rules:
            self.rules.append(rule_id)
        self.manual.append(text)


def support_decision(geo: dict | None, b: Builder, cls: str, want: str) -> dict:
    """Решение по поддержкам по §7.1: auto (по геометрии), on, off."""
    ctx = b.ctx
    style = CLASSES[cls]["style"] or ("tree_hybrid" if want == "on" else None)
    if cls == "vase" and want != "on":
        return {"enable_support": False, "style": None, "reason": "вазе поддержки не нужны"}
    if want == "off":
        b.set("enable_support", 0, "явный запрет --supports off", "GR2")
        return {"enable_support": False, "style": None, "reason": "выключено флагом --supports off"}
    if geo is None:
        b.assumptions.append("геометрического отчёта нет: поддержки решать по предпросмотру")
        b.manual.append("Предпросмотр: если под навесами пусто или есть предупреждение о висящей части, включить поддержку")
        if want == "on":
            style = style or "tree_hybrid"
            support_type = "normal(auto)" if style == "snug" else "tree(auto)"
            b.set("enable_support", 1, "явное включение --supports on без отчёта по геометрии", "GR2")
            b.set("support_type", support_type, "стиль поддержки по классу детали", "§7.2")
            b.set("support_style", style, "стиль поддержки по классу детали", "§7.2")
            if support_type == "tree(auto)":
                b.set("max_bridge_length", int(BRIDGE_MM), "мосты до 10 мм печатать без опоры", "GR4")
            if "GR2" not in b.rules:
                b.rules.append("GR2")
            return {"enable_support": True, "style": style, "type": support_type,
                    "reason": "включены флагом --supports on без отчёта по геометрии"}
        return {"enable_support": False, "style": None, "reason": "нет отчёта по геометрии"}
    regions = [r for r in geo.get("overhang_regions", []) if not r["small"]]
    need = [r for r in regions if not r["bridge_like"]]
    slope = to_float(geo.get("overhang", {}).get("slope_30_45_mm2")) or 0.0
    slope_needs = ctx.filament_type in ("PETG", "TPU") or cls in ("decor", "visible")
    cantilever = any(r["anchored_ends"] in (0, 1) for r in need)
    share = to_float(geo.get("overhang", {}).get("share")) or 0.0
    enable = bool(need) or (slope_needs and slope > SMALL_SUPPORT_AREA)
    if want == "on":
        enable = True
    elif enable and share <= SMALL_SUPPORT_SHARE and not cantilever and max(
            (r["area_mm2"] for r in need), default=0.0) < SMALL_SUPPORT_AREA:
        enable = False
        b.manual.append("Нависания мелкие: поддержки не включать; если в предпросмотре провисают, закрасить только эти места (Support Enforcer)")
    if not enable:
        if slope > SMALL_SUPPORT_AREA and not slope_needs:
            b.warnings.append(f"Пологие склоны 30-45°: {slope} мм2. PLA обычно печатает их без опоры, проверить низ в предпросмотре")
        if not regions:
            reason = "нависаний нет"
        elif not need:
            reason = "нависания не шире 10 мм: печатаются как мосты, без опоры"
        else:
            reason = "нависания мелкие (менее 5 % поверхности и менее 50 мм2): опора не нужна"
        return {"enable_support": False, "style": None, "reason": reason, "regions": len(need)}
    biggest = max(need, key=lambda r: r["area_mm2"], default=None)
    if biggest and biggest["area_mm2"] >= 300 and biggest["mean_angle_deg"] < 10 \
            and cls in ("household", "panel", "visible", "strength", "prototype"):
        style = "snug"
    support_type = "normal(auto)" if style == "snug" else "tree(auto)"
    if biggest:
        reason = (f"плоский навес {biggest['area_mm2']} мм2 шире 10 мм" if style == "snug"
                  else f"нависание {geo['overhang']['area_mm2']} мм2 ({share * 100:.0f} % поверхности) шире 10 мм")
        enable_reason = (f"нависание {geo['overhang']['area_mm2']} мм2 ({share * 100:.0f} % поверхности), "
                         f"шире {BRIDGE_MM:.0f} мм или закреплена только с одного конца: мостом не напечатается")
    elif want == "on":
        reason = "включены флагом --supports on"
        enable_reason = reason
    else:
        reason = f"пологие склоны 30-45°: {slope} мм2, материалу или видимой поверхности нужна опора"
        enable_reason = reason
    if "GR2" not in b.rules:
        b.rules.append("GR2")
    b.set("enable_support", 1, enable_reason, "GR2")
    b.set("support_type", support_type, "плоский широкий навес" if style == "snug" else "смешанные навесы и мелкие детали", "§7.2")
    b.set("support_style", style, "стиль по классу детали и форме навеса", "§7.2")
    if support_type == "tree(auto)":
        b.set("max_bridge_length", int(BRIDGE_MM), "мосты до 10 мм печатать без опоры (в профиле 0 - дерево подпирает все мосты)", "GR4")
    if biggest and biggest["model_below"] and biggest["model_below"] > 0.5:
        b.manual.append("Навес над другой частью модели: поддержка будет стоять на детали. Проверить в предпросмотре, "
                        "где она касается видимых граней; лишнее закрыть Support Blocker")
    if cantilever:
        b.manual.append("Есть консоль: в предпросмотре убедиться, что под её концом есть опора")
    b.checks.append("Поддержки: под навесами шире 10 мм есть опора, под мостами до 10 мм её нет, видимые грани не закрыты")
    return {"enable_support": True, "style": style, "type": support_type, "regions": len(need),
            "biggest_region_mm2": biggest["area_mm2"] if biggest else 0.0, "cantilever": cantilever,
            "reason": reason + ": мостом не напечатается" if biggest else reason}


def apply_geometry_rules(geo: dict | None, b: Builder, cls: str, priority: str) -> None:
    """Правила по геометрии GR1, GR5-GR8, GR10, GR12 (решение по поддержкам - в support_decision)."""
    if not geo:
        return
    pre = geo["preflight"]
    tall = geo["tall_thin"]
    if tall["tall_thin"]:
        for key in ("outer_wall_speed", "inner_wall_speed"):
            base = to_float(b.ctx.process.get(key)) or 200.0
            b.set(key, int(round(base * 0.75 / 5.0) * 5),
                  f"высокая тонкая деталь (высота/ширина {tall['slenderness']}): скорость стенок -25 %, чтобы не раскачивалась", "GR1")
        b.rule("GR1", "Верх тонкой высокой детали: Height range Modifier или линейное снижение скорости по высоте "
                      "(Bambu Studio 2.2+), если в предпросмотре (Color Scheme -> Speed) она печатается быстро")
        b.checks.append("Color Scheme -> Speed: верх тонкой высокой части должен быть медленнее основания")
        b.set("brim_type", "auto_brim", "высокая тонкая деталь: кайма против раскачки", "GR7")
    bottom = to_float(geo["flat"]["bottom_area_mm2"]) or 0.0
    if bottom > 1000:
        b.set("brim_type", "auto_brim", "большая площадь низа: кайма против коробления", "GR7")
        b.set("brim_width", 8 if bottom > 4000 else 5, "ширина каймы 5-8 мм при большой площади низа", "GR7")
    top = to_float(geo["flat"]["top_area_mm2"]) or 0.0
    if top > 500 and priority == "appearance" and b.ctx.filament_type != "TPU":
        b.set("ironing_type", "topmost", "большой плоский верх и важен внешний вид", "GR8")
        b.set("ironing_flow", "20%", "разглаживание: поток 15-30 %", "GR8")
        b.set("ironing_speed", 40, "разглаживание: скорость 30-60 мм/с", "GR8")
    big = next((h for h in geo["holes"].get("horizontal", [])
                if h.get("shape") == "round" and (to_float(h["d_max"]) or 0) > 10), None)
    if big:
        b.rule("GR5", f"Горизонтальное отверстие Ø{big['d_max']} мм: в модели сделать teardrop 45°; опора внутри отверстия - крайний случай")
    wall = (pre.get("min_wall") or {}).get("min")
    if wall is not None:
        outer_width = to_float(b.ctx.process.get("outer_wall_line_width")) or 0.42
        inner_width = to_float(b.ctx.process.get("inner_wall_line_width")) or outer_width
        if wall < outer_width + inner_width or wall < 1.2:
            b.rule("GR6", f"Толщина по выборке {wall} мм. Уточнить длину и ориентацию участка, "
                          "отличить стенку, мост и нависание. Сравнить Classic и Arachne на том же STL.")
            b.warnings.append(f"Тонкий участок {wall} мм требует проверки траекторий и оценки нагрузки")
            b.checks.append("Line Type: проверить непрерывность, перекрытие, шов и слои поддержек/интерфейса")
    if pre.get("shells", 1) != 1:
        b.rule("GR12", f"В файле {pre['shells']} отдельных тела: убрать лишние фрагменты до печати, иначе каждый станет отдельной неудачей")


def geo_summary(geo: dict | None) -> dict:
    if not geo:
        return {"available": False}
    pre = geo["preflight"]
    holes = geo.get("holes", {})
    return {
        "available": True, "bbox": pre["bbox"], "max_dim": pre["max_dim"], "watertight": pre["watertight"],
        "shells": pre["shells"], "min_wall_mm": (pre.get("min_wall") or {}).get("min"),
        "volume_cm3": pre["volume_cm3"], "tall_thin": geo["tall_thin"]["tall_thin"],
        "preflight_ok": pre["ok"], "preflight_issues": pre["issues"],
        "slenderness": geo["tall_thin"]["slenderness"], "overhang_area_mm2": geo["overhang"]["area_mm2"],
        "overhang_share": geo["overhang"]["share"], "slope_30_45_mm2": geo["overhang"].get("slope_30_45_mm2"),
        "regions": [{"area_mm2": r["area_mm2"], "angle": r["mean_angle_deg"], "z": r["z_range"],
                     "size": [r["length_mm"], r["width_mm"]], "model_below": r["model_below"]}
                    for r in geo["overhang_regions"][:8]],
        "flat_bottom_mm2": geo["flat"]["bottom_area_mm2"], "flat_top_mm2": geo["flat"]["top_area_mm2"],
        "horizontal_holes": [{"d": h["d_max"], "axis": h["axis"]} for h in holes.get("horizontal", [])[:6]],
        "vertical_holes_count": len(holes.get("vertical", [])),
    }


def pick(args) -> dict:
    if args.material and args.filament:
        raise SettingsError("--material и --filament вместе не указывать")
    filament = MATERIALS.get(args.material, args.filament or FILAMENT_DEFAULT)
    explicit_class = args.class_name if args.class_name in CLASSES else None
    cls = explicit_class or parse_class(args.class_name or "") or parse_class(args.request or "")
    assumed_class = cls is None
    if cls is None:
        cls = "household"
    if args.material == "tpu" or "tpu" in filament.lower():
        cls = "flexible"
    spec = CLASSES[cls]
    priority = PRIORITIES.get((args.priority or "").strip().lower())
    priority_label = priority or "не указан (средние значения таблицы)"
    process = args.process or spec["process"]
    ctx = Context(args.printer, process, filament)
    if ctx.nozzle != 0.4 and not args.process:
        raise SettingsError("таблица классов проверена для сопла 0.4; для другого сопла укажите --process")
    geo, geo_file = None, None
    if args.geo:
        geo_file = Path(args.geo)
        geo = json.loads(geo_file.read_text(encoding="utf-8"))
    elif not args.no_geo:
        if not args.model:
            raise SettingsError("нужна модель (STL), или --geo файл, или --no-geo")
        mesh = gr.load_mesh(Path(args.model))
        threshold = to_float(ctx.process.get("support_threshold_angle")) or 30.0
        geo = gr.build_report(mesh, threshold, orient=True, with_holes=True, samples=args.samples)
        geo_file = Path(args.model).with_name(f"{Path(args.model).stem}_geo.json")
        geo_file.write_text(json.dumps(geo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    b = Builder(ctx)
    pre = geo["preflight"] if geo else None
    if pre and not pre["ok"]:
        b.warnings.append("Preflight не пройден: " + "; ".join(i["text"] for i in pre["issues"] if i["level"] == "error"))
    if cls == "vase":
        b.set("spiral_mode", 1, "режим вазы: одна стенка, без верха и заполнения", "класс «ваза»")
    else:
        b.set("wall_loops", choose(spec["walls"][0], spec["walls"][1], priority, "int"),
              f"класс «{spec['ru']}»: {spec['walls'][0]}-{spec['walls'][1]} стенок, приоритет {priority_label}", "таблица классов §3")
        b.set("top_shell_layers", spec["top"], f"класс «{spec['ru']}»", "таблица классов §3")
        b.set("sparse_infill_density", choose(spec["infill"][0], spec["infill"][1], priority, "percent"),
              f"класс «{spec['ru']}»: {spec['infill'][0]}-{spec['infill'][1]}, приоритет {priority_label}", "таблица классов §3")
    b.set("bottom_shell_layers", spec["bottom"], f"класс «{spec['ru']}»", "таблица классов §3")
    if cls != "vase":
        b.set("sparse_infill_pattern", spec["pattern"], f"класс «{spec['ru']}»", "таблица классов §3")
    if cls == "text":
        b.set("wall_generator", "arachne", "мелкий текст и резьба: генератор стенок Arachne", "GR10")
    if cls == "container":
        b.set("nozzle_temperature", (to_float(ctx.filament.get("nozzle_temperature")) or 0) + spec["nozzle_delta"],
              "ёмкость: +5 °C к соплу для герметичности (практика сообщества)", "таблица классов §3")
    if cls == "decor" and geo:
        height = max(geo["preflight"]["bbox"])
        if 28 <= height <= 32:
            b.manual.append("Миниатюра 28-32 мм: попробовать пресет 0.08mm High Quality @BBL A1")
    apply_geometry_rules(geo, b, cls, priority)
    support = support_decision(geo, b, cls, args.supports)
    for issue in (pre["issues"] if pre else []):
        if issue["level"] == "warning" and issue["text"] not in b.warnings:
            b.warnings.append(issue["text"])
    orientation = None
    cands = geo.get("orientation", []) if geo else []
    if cands:
        current = next((c for c in cands if c["normal"] == [0.0, 0.0, -1.0]), None)
        best = cands[0]
        current_share = current["overhang_share"] if current else 1.0
        if args.rotate:
            if not args.model:
                raise SettingsError("--rotate требует модель (STL)")
            rotated = Path(args.model).with_name(f"{Path(args.model).stem}_rot{args.rotate}.stl")
            gr.write_rotated(gr.load_mesh(Path(args.model)), cands, int(args.rotate), rotated)
            chosen = next(c for c in cands if c["rank"] == int(args.rotate))
            orientation = {"rank": chosen["rank"], "file": str(rotated), "overhang_share": chosen["overhang_share"],
                           "note": f"деталь повёрнута: грань с нормалью {chosen['normal']} теперь внизу"}
            b.manual.append("Геометрия посчитана до поворота: для повернутого файла повторить pick с новым STL")
        elif best["normal"] != [0.0, 0.0, -1.0] and best["overhang_share"] * 2 <= current_share and current_share > SMALL_SUPPORT_SHARE:
            orientation = {"rank": None, "file": None, "overhang_share": current_share,
                           "note": "текущее положение оставляем, но есть вариант лучше"}
            b.manual.append(f"Поворот: если положение {best['rank']} (грань с нормалью {best['normal']} вниз) не мешает "
                            f"назначению детали, нависание упадёт с {current_share * 100:.0f} до {best['overhang_share'] * 100:.0f} %")
        else:
            orientation = {"rank": None, "file": None, "overhang_share": current_share, "note": "текущее положение оставляем"}
    if assumed_class:
        b.assumptions.append(f"класс не указан, взят «{spec['ru']}»")
    exe = sc.find_slicer()
    input_files = {name: sha256(Path(path)) for name, path in (("mesh", args.model), ("geo", args.geo))
                   if path and Path(path).is_file()}
    settings = {
        "schema": SCHEMA, "created": dt.datetime.now().isoformat(timespec="seconds"),
        "studio_version": studio_version(exe) if exe else None,
        "model": str(args.model) if (args.model and not args.rotate) else (orientation["file"] if orientation and orientation.get("file") else None),
        "printer": ctx.printer, "nozzle_diameter": ctx.nozzle,
        "curr_bed_type": args.bed, "bed_source": "флаг --bed" if args.bed != BED_DEFAULT else "по умолчанию",
        "process_base": ctx.process_name, "filament": ctx.filament_name,
        "support_filament": args.support_filament, "ams": args.ams, "hardened_nozzle": bool(args.hardened_nozzle),
        "class": cls, "class_ru": spec["ru"], "priority": priority,
        "orientation": orientation, "orientation_candidates": cands[:3],
        "geo_file": str(geo_file) if geo_file else None, "geo": geo_summary(geo),
        "support": support, "overrides": b.overrides, "filament_overrides": b.filament_overrides,
        "rules_applied": sorted(set(b.rules)), "manual_steps": b.manual, "assumptions": b.assumptions,
        "checks_in_preview": b.checks, "warnings": b.warnings,
        **evidence_fields("HEURISTIC", Path(__file__),
                          input_files.get("geo", input_files.get("mesh")), b.assumptions),
        "input_files_sha256": input_files,
    }
    validation = validate(settings)
    settings["validation"] = validation
    settings["confidence"] = ("low" if geo is None else "high" if (pre["ok"] and not assumed_class and validation["ok"])
                              else "medium")
    return settings


def check_value(key: str, value, spec: dict) -> list[tuple[str, str]]:
    """Одно значение против описания ключа: список (уровень, текст)."""
    kind = spec["type"]
    if value is None:
        return [("error", "нет значения")]
    if kind == "bool":
        return [] if to_float(value) in (0.0, 1.0) else [("error", "нужно 0 или 1")]
    if kind == "enum":
        text = str(value).strip()
        match = next((v for v in spec["enum"] if v.lower() == text.lower()), None)
        if match:
            return []
        if spec.get("soft"):
            return [("warning", f"значение «{text}» не сверено с перечнем {spec['enum']}: проверить в интерфейсе")]
        return [("error", f"нужно одно из {spec['enum']}")]
    if kind == "percent" and isinstance(value, str):
        if not re.fullmatch(r"\s*\d+(\.\d+)?\s*%\s*", value):
            return [("error", "процент задаётся числом или строкой вида «15%»")]
        value = to_float(value)
    number = to_float(value)
    if number is None:
        return [("error", "должно быть числом")]
    if kind == "int" and abs(number - round(number)) > 1e-9:
        return [("error", "должно быть целым")]
    low, high = spec.get("min"), spec.get("max")
    if kind == "percent":
        high = min(high, 100) if high is not None else 100
    if (low is not None and number < low) or (high is not None and number > high):
        return [("error", f"вне диапазона {low}..{high}")]
    return []


def value_checks(settings: dict, ctx: Context | None) -> tuple[list, list, list]:
    errors, warnings, infos = [], [], []
    for section in ("overrides", "filament_overrides"):
        block = settings.get(section, {})
        if not isinstance(block, dict):
            errors.append({"key": section, "rule": "V1", "text": "должен быть словарём {ключ: {value, reason, source}}"})
            continue
        for key, item in block.items():
            entry = item if isinstance(item, dict) else {"value": item}
            if key in WHITELIST["forbidden"]:
                errors.append({"key": key, "rule": "V2", "text": WHITELIST["forbidden"][key]})
                continue
            spec = RULES.get(key)
            if spec is None:
                errors.append({"key": key, "rule": "V2", "text": "ключа нет в белом списке scripts/print_keys.json"})
                continue
            scope = spec.get("scope", "process")
            if scope == "filament" and section == "overrides":
                warnings.append({"key": key, "rule": "V2", "text": "ключ филамента: перенести в filament_overrides (слайсеру передаётся и так)"})
            if not entry.get("reason"):
                warnings.append({"key": key, "rule": "V3", "text": "не указана причина (reason)"})
            for level, text in check_value(key, entry.get("value"), spec):
                (errors if level == "error" else warnings).append({"key": key, "rule": "V3", "text": text})
            if ctx is not None:
                base = ctx.base_for(spec)
                if key in base and same_value(entry.get("value"), base[key]):
                    infos.append({"key": key, "rule": "V4", "text": "совпадает с базовым пресетом: ключ можно убрать"})
    return errors, warnings, infos


def effective(settings: dict, key: str, ctx: Context):
    for section in ("overrides", "filament_overrides"):
        entry = settings.get(section, {}).get(key)
        if isinstance(entry, dict) and "value" in entry:
            return entry["value"]
        if entry is not None and not isinstance(entry, dict):
            return entry
    return ctx.base_for(RULES[key]).get(key)


def gate_checks(settings: dict, ctx: Context) -> tuple[list, list, list]:
    """Ворота PG1-PG13. То, что кодом не проверить (PG8, PG11, PG12), приходит подсказкой."""
    errors, warnings, infos = [], [], []
    e = lambda rule, key, text: errors.append({"key": key, "rule": rule, "text": text})  # noqa: E731
    w = lambda rule, key, text: warnings.append({"key": key, "rule": rule, "text": text})  # noqa: E731
    i = lambda rule, key, text: infos.append({"key": key, "rule": rule, "text": text})  # noqa: E731
    ftype, name, ams = ctx.filament_type, settings.get("filament", ""), settings.get("ams", "unknown")
    bed = settings.get("curr_bed_type")
    if bed not in WHITELIST["bed_types"]:
        e("PG1", "curr_bed_type", f"неизвестный тип пластины «{bed}»: варианты {WHITELIST['bed_types']}")
    elif bed != BED_DEFAULT:
        i("PG1", "curr_bed_type", "пластина не Textured PEI: убедиться, что она действительно установлена; температуры стола берутся из профиля филамента")
    if ctx.required_hrc >= 40 and not settings.get("hardened_nozzle"):
        e("PG2", "filament", f"«{name}» требует закалённое сопло (required_nozzle_HRC {ctx.required_hrc:g}). "
                            "Указать --hardened-nozzle, если сопло стальное, либо взять другой филамент")
    if ftype in ("ABS", "ASA"):
        size = to_float((settings.get("geo") or {}).get("max_dim"))
        text = f"{ftype}: на открытой A1 только небольшие детали, обдув держать низким, кайма обязательна. Крупное - печатать PETG"
        (w if (size is not None and size > 100) else i)("PG3", "filament", text)
    if ftype == "PC" or ftype.startswith("PA"):
        e("PG4", "filament", f"{ftype} на A1 не печатать: нужен стол 100 °C и закрытая камера")
    if ams == "lite":
        third = not name.startswith("Bambu")
        tpu_for_ams = name.startswith("Bambu TPU for AMS")
        if (ftype in ("TPU", "TPE", "PVA") and not tpu_for_ams) or (third and ("CF" in ftype or "GF" in ftype)):
            e("PG5", "ams", f"{ftype}: в AMS lite не подавать, печатать с внешней катушки")
    elif ams == "unknown" and ftype in ("TPU", "TPE", "PVA"):
        target = "--ams lite или --ams hub" if name.startswith("Bambu TPU for AMS") else "--ams none для внешней катушки или --ams hub для AMS Hub"
        w("PG5", "ams", f"{ftype}: укажите {target}")
    if "support_top_z_distance" in RULES and same_value(effective(settings, "support_top_z_distance", ctx), 0) \
            and not settings.get("support_filament"):
        e("PG6", "support_top_z_distance", "зазор поддержки 0 допустим только с support-филаментом")
    support_name = (settings.get("support_filament") or "").lower()
    if support_name:
        if "support for pla-petg" not in support_name and "support for pla" in support_name and ftype in ("ABS", "ASA", "PC"):
            e("PG7", "support_filament", "Support for PLA не ставится под ABS/ASA/PC")
        if "support for pa" in support_name and ftype in ("PLA", "PETG"):
            e("PG7", "support_filament", "Support for PA/PET не ставится под PLA/PETG")
        i("PG7", "support_filament", "support-филамент идёт только на interface, тело поддержки - основным пластиком")
    layer = to_float(effective(settings, "layer_height", ctx))
    width = to_float(effective(settings, "line_width", ctx)) or 0.42
    flow = to_float(effective(settings, "filament_max_volumetric_speed", ctx))
    if layer and flow:
        v_max = flow / (layer * width)
        hot = {k: to_float(effective(settings, k, ctx)) for k in SPEED_KEYS if k in settings.get("overrides", {})}
        hot = {k: v for k, v in hot.items() if v is not None and v > v_max}
        if hot:
            text = (f"заданная скорость выше объёмного предела {v_max:.0f} мм/с: " +
                    ", ".join(f"{k}={v:g}" for k, v in hot.items()) + ". Слайсер сам ограничит скорость")
            (e if ftype == "TPU" else w)("PG9", ", ".join(hot), text)
    retract = to_float(effective(settings, "retraction_length", ctx))
    if ftype == "PETG" and retract is not None and retract > 2:
        e("PG10", "retraction_length", f"ретракт PETG {retract:g} мм больше 2: риск засора heatbreak")
    if ftype == "TPU" and "retraction_length" in settings.get("overrides", {}):
        base = to_float(ctx.machine.get("retraction_length"))
        if retract is not None and base is not None and retract > base:
            e("PG10", "retraction_length", f"ретракт TPU {retract:g} мм больше профильного {base:g}: не увеличивать")
    if layer and not (0.2 * ctx.nozzle - 1e-9 <= layer <= 0.75 * ctx.nozzle + 1e-9):
        e("V5", "layer_height", f"высота слоя {layer:g} вне 20-75 % сопла {ctx.nozzle:g}")
    spiral = to_float(effective(settings, "spiral_mode", ctx)) == 1
    if spiral and to_float(effective(settings, "enable_support", ctx)) == 1:
        e("V5", "spiral_mode", "режим вазы несовместим с поддержками")
    generator = str(effective(settings, "wall_generator", ctx)).strip().lower()
    explicit_thin_wall = ("detect_thin_wall" in settings.get("overrides", {})
                          or "detect_thin_wall" in settings.get("filament_overrides", {}))
    if generator == "arachne" and explicit_thin_wall and to_float(effective(settings, "detect_thin_wall", ctx)) == 1:
        e("V5", "detect_thin_wall", "Arachne отключает обнаружение тонких стенок: выбрать Classic или убрать явный detect_thin_wall=1")
    walls = to_float(effective(settings, "wall_loops", ctx))
    if walls == 0 and not spiral:
        e("V5", "wall_loops", "0 стенок допустим только в режиме вазы")
    infill = to_float(effective(settings, "sparse_infill_density", ctx))
    if infill is not None and infill > 30:
        w("V5", "sparse_infill_density", f"заполнение {infill:g} %: свыше 30 % почти не добавляет прочности, прочность дают стенки")
    i("PG8", "speed", "скорость менять в слайсере, не кнопкой Sport/Turbo на экране: кнопка не меняет охлаждение и температуру")
    i("PG13", "printer", "новый филамент или новое сопло: перед печатью запустить Flow Dynamics Calibration")
    return errors, warnings, infos


def validate(settings: dict) -> dict:
    errors, warnings, infos = [], [], []
    if not isinstance(settings, dict):
        return {"ok": False, "errors": [{"key": "settings", "rule": "V1", "text": "JSON должен быть объектом"}],
                "warnings": [], "infos": []}
    for field in ("printer", "process_base", "filament", "curr_bed_type"):
        if not settings.get(field):
            errors.append({"key": field, "rule": "V1", "text": "обязательное поле не заполнено"})
    can_load_presets = not errors
    geo = settings.get("geo") or {}
    if geo.get("available") and geo.get("preflight_ok") is False:
        text = "; ".join(i["text"] for i in geo.get("preflight_issues", []) if i.get("level") == "error")
        errors.append({"key": "model", "rule": "PRE1", "text": text or "геометрия не прошла preflight"})
    ctx = None
    if can_load_presets:
        try:
            ctx = Context(settings["printer"], settings["process_base"], settings["filament"])
        except SettingsError as exc:
            errors.append({"key": "presets", "rule": "V1", "text": f"пресеты не загружены, ворота не проверены: {exc}"})
    if ctx is not None:
        e2, w2, i2 = value_checks(settings, ctx)
        errors, warnings, infos = errors + e2, warnings + w2, infos + i2
        e3, w3, i3 = gate_checks(settings, ctx)
        errors, warnings, infos = errors + e3, warnings + w3, infos + i3
    return {"ok": not errors, "errors": errors, "warnings": warnings, "infos": infos}


def applied_from_project(project_3mf: Path, settings: dict, swap: dict | None = None) -> dict:
    """Какие из overrides не дошли до проекта (сверка с Metadata/project_settings.config)."""
    try:
        with zipfile.ZipFile(project_3mf) as archive:
            config = json.loads(archive.read("Metadata/project_settings.config"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        return {"checked": False, "note": f"настройки проекта не прочитаны: {exc}"}
    missing = {}
    for key, expected in (swap or {}).items():
        if key in RULES and (key not in config or not same_value(expected, config[key])):
            missing[key] = {"expected": expected, "in_project": config.get(key)}
    for section in ("overrides", "filament_overrides"):
        for key, item in (settings.get(section) or {}).items():
            if key not in RULES:
                continue
            expected = swap.get(key) if swap and key in swap else (item["value"] if isinstance(item, dict) else item)
            if key not in config or not same_value(expected, config[key]):
                missing[key] = {"expected": expected, "in_project": config.get(key)}
    return {"checked": True, "not_applied": missing}


def run_slice(stls, settings: dict, keep: Path | None = None, swap: dict | None = None,
              only_base: bool = False) -> dict:
    exe = sc.find_slicer()
    if not exe:
        raise SettingsError("Bambu Studio не найден: установите его или задайте BAMBU_STUDIO=<путь к bambu-studio>")
    ctx = Context(settings["printer"], settings["process_base"], settings["filament"])
    machine, process, filament = dict(ctx.machine), dict(ctx.process), dict(ctx.filament)
    if not only_base:
        for section in ("overrides", "filament_overrides"):
            for key, item in (settings.get(section) or {}).items():
                spec = RULES.get(key)
                if spec is None:
                    continue
                value = item["value"] if isinstance(item, dict) else item
                if swap and key in swap:
                    continue
                {"filament": filament, "machine": machine}.get(spec.get("scope"), process)[key] = to_slicer(value, spec)
    for key, value in (swap or {}).items():
        spec = RULES[key]
        {"filament": filament, "machine": machine}.get(spec.get("scope"), process)[key] = to_slicer(value, spec)
    missing = [str(p) for p in stls if not Path(p).is_file()]
    if missing:
        raise SettingsError(f"нет файлов: {', '.join(missing)}")
    workdir = Path(tempfile.mkdtemp(prefix="print_settings_"))
    run = None
    try:
        presets = {"machine": machine, "process": process, "filament": filament}
        preset_hashes = sc.write_presets(workdir, presets)
        out3mf = sc.SLICED_3MF
        cmd = [str(exe), "--arrange", "1", "--curr-bed-type", settings["curr_bed_type"],
               "--load-settings", f"{workdir / 'machine.json'};{workdir / 'process.json'}",
               "--load-filaments", str(workdir / "filament.json"),
               "--slice", "0", "--outputdir", str(workdir), "--export-3mf", out3mf,
               *[str(Path(p).resolve()) for p in stls]]
        run = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, errors="replace",
                             timeout=sc.SLICE_TIMEOUT_S)
        result = sc.summarize(workdir, filament, None, process_code=run.returncode)
        names = {"machine": ctx.printer, "process": ctx.process_name, "filament": ctx.filament_name}
        ams = settings.get("ams")
        physical = {"ams": ams} if ams in sc.AMS_CHOICES else None
        result["process_profile"] = sc.build_process_profile(
            result, names, presets, preset_hashes, ctx.process, bed=settings["curr_bed_type"], physical=physical,
        )
        if keep and result["ok"]:
            sc.keep_slice(workdir, keep, result["process_profile"])
            result["kept"] = str(keep)
            expected = {"overrides": {}, "filament_overrides": {}} if only_base else settings
            result["applied"] = applied_from_project(workdir / out3mf, expected, swap=swap)
        return result
    except sc.SliceError as exc:
        tail = (run.stdout + run.stderr).strip()[-800:] if run else ""
        raise SettingsError(f"{exc}\n{tail}") from None
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def slice_run(result: dict, label: str) -> dict:
    applied = result.get("applied")
    applied_ok = applied is None or (applied.get("checked") is True and not applied.get("not_applied"))
    return {"label": label, "ok": result["ok"], "message": result["message"],
            "time_s": result["total_time_s"], "time": sc.hms(result["total_time_s"]),
            "grams": result["total_grams"], "length_m": sum(p["length_m"] for p in result["plates"]),
            "support_used": any(p["support_used"] for p in result["plates"]),
            "warnings": [w for p in result["plates"] for w in p["warnings"]],
            "process_profile": result["process_profile"],
            "kept": result.get("kept"), "applied": applied, "applied_ok": applied_ok}


def _line_types(directory: Path) -> dict:
    types = Counter()
    for path in sorted(directory.glob("plate_*.gcode")):
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = re.match(r";\s*(?:FEATURE|TYPE)\s*:\s*(.+?)\s*$", line)
                if match:
                    types[match[1]] += 1
    return dict(sorted(types.items()))


def _positive_mm(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("ожидается положительный размер в мм")
    return value


def _cmd_thin_wall(args) -> int:
    exe = sc.find_slicer()
    if not exe or not (version := studio_version(exe)):
        raise SettingsError("не удалось проверить версию Bambu Studio")
    model = args.model.resolve()
    mesh = gr.load_mesh(model)
    if not mesh.is_volume:
        raise SettingsError("для сравнения нужен замкнутый STL с положительным объёмом")
    model_hash = sha256(model)
    filament = MATERIALS[args.material]
    ctx = Context(args.printer, args.process, filament)
    settings = {"printer": ctx.printer, "process_base": ctx.process_name,
                "filament": ctx.filament_name, "curr_bed_type": args.bed}
    args.keep.mkdir(parents=True, exist_ok=True)
    keep = Path(tempfile.mkdtemp(prefix="thin-wall-", dir=args.keep))
    variants = {}
    for mode, detect in (("classic", 1), ("arachne", 0)):
        if sha256(model) != model_hash:
            raise SettingsError("исходный STL изменился во время сравнения")
        folder = keep / mode
        swap = {"wall_generator": mode, "detect_thin_wall": detect}
        result = run_slice([model], settings, folder, swap=swap)
        features = _line_types(folder)
        current = slice_run(result, mode)
        plates = result["plates"]
        verified = (current["ok"] and current["applied_ok"] and bool(features)
                    and bool(plates) and all(plate["outside"] is False for plate in plates))
        variants[mode] = {
            "ok": verified, "evidence_level": "PROVEN" if verified else None,
            "line_types": features, "support_used": current["support_used"],
            "outside": any(plate["outside"] for plate in plates) if plates else None,
            "applied": current["applied"], "warnings": current["warnings"], "artifacts": str(folder),
            "process_profile": current["process_profile"],
        }
    if sha256(model) != model_hash:
        raise SettingsError("исходный STL изменился во время сравнения")
    measurements = gr.preflight(mesh, 400).get("min_wall")
    report = {
        "schema": "3d-tool-result/v1", "tool": "thin-wall",
        "status": "ok" if all(item["ok"] for item in variants.values()) else "failed",
        "summary": {"preview_review": "pending"},
        "artifacts": [str(keep / mode) for mode in variants], "metrics": {}, "log": None,
        **evidence_fields(
            "PROVEN" if all(item["ok"] for item in variants.values()) else "HEURISTIC",
            Path(__file__), model_hash,
            ["Размеры и тип участка заданы оператором. Общие метки G-code не локализуют конкретную стенку."],
            **settings, studio_version=version, nozzle_mm=ctx.nozzle,
            outer_line_width_mm=to_float(ctx.process.get("outer_wall_line_width")),
            inner_line_width_mm=to_float(ctx.process.get("inner_wall_line_width")),
        ),
        "feature": {"type": args.kind, "thickness_mm": args.thickness_mm,
                    "span_mm": args.span_mm, "orientation": args.orientation},
        "sampled_wall": {"evidence_level": "MEASURED", "value": measurements} if measurements else None,
        "variants": variants,
        "review_in_studio": ["Line Type и Line Width в проблемном участке", "Разрывы и перекрытия",
                             "Шов и его положение", "Слои поддержки и интерфейса по отдельности"],
    }
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (keep / "report.json").write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["status"] == "ok" else 1


def support_swap(settings: dict) -> dict:
    cls = settings.get("class", "household")
    style = CLASSES.get(cls, CLASSES["household"])["style"] or "tree_hybrid"
    swap = {"enable_support": 1, "support_type": "normal(auto)" if style == "snug" else "tree(auto)",
            "support_style": style}
    if style != "snug":
        swap["max_bridge_length"] = int(BRIDGE_MM)
    return swap


def cmd_slice(args) -> int:
    settings = json.loads(Path(args.settings).read_text(encoding="utf-8"))
    model = args.model or settings.get("model")
    if not model:
        raise SettingsError("в настройках нет пути к модели: укажите его аргументом")
    verdict = validate(settings)
    if not verdict["ok"] and not args.force:
        print("Настройки не прошли проверку, слайсер не запускался (--force чтобы запустить всё равно):")
        for item in verdict["errors"]:
            print(f"  [{item['rule']}] {item['key']}: {item['text']}")
        return 1
    runs = [slice_run(run_slice([model], settings, args.keep), "подобранные настройки")]
    ctx = Context(settings["printer"], settings["process_base"], settings["filament"])
    supports_off = to_float(effective(settings, "enable_support", ctx)) != 1
    warned = any(re.search(r"cantilever|floating", w, re.I) for w in runs[0]["warnings"])
    if supports_off and warned and not args.no_iterate:
        swap = support_swap(settings)
        keep = args.keep / "suggested_supports" if args.keep else None
        runs.append(slice_run(run_slice([model], settings, keep, swap=swap), "те же настройки + поддержки"))
        settings["suggested_supports"] = swap
    if args.baseline:
        keep = args.keep / "baseline" if args.keep else None
        runs.append(slice_run(run_slice([model], settings, keep, only_base=True), "пресет без правок"))
    settings["slicer"] = {"runs": runs, "model": str(model)}
    Path(args.settings).write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(settings["slicer"], ensure_ascii=False, indent=2))
    else:
        for item in runs:
            flags = []
            if item["support_used"]:
                flags.append("с поддержками")
            print(f"{item['label']}: {item['time']}, {item['grams']} г" + (f" ({', '.join(flags)})" if flags else ""))
            for w in item["warnings"]:
                print(f"  предупреждение слайсера: {w}")
            for issue in item["process_profile"]["issues"]:
                print(f"  предупреждение паспорта: {issue['message']}")
            bad = (item.get("applied") or {}).get("not_applied") or {}
            if bad:
                print(f"  НЕ применились ключи: {', '.join(bad)}")
            elif item.get("applied") and not item["applied"].get("checked"):
                print(f"  Проверка применённых ключей не удалась: {item['applied'].get('note', '')}")
        print(f"записано: {args.settings}")
    return 0 if all(r["ok"] and r["applied_ok"] for r in runs) else 1


def text_summary(settings: dict) -> str:
    lines = [f"Класс: {settings['class_ru']}, приоритет {settings['priority'] or 'не указан (средние значения)'}, уверенность {settings['confidence']}",
             f"Пресет: {settings['process_base']}",
             f"Филамент: {settings['filament']}, пластина {settings['curr_bed_type']} ({settings['bed_source']})"]
    geo = settings.get("geo") or {}
    if geo.get("available"):
        sup = settings.get("support") or {}
        lines.append(f"Геометрия: габарит {geo['bbox']} мм, нависание {geo['overhang_share'] * 100:.1f} %"
                     f"{', высокая тонкая' if geo['tall_thin'] else ''}")
        lines.append(f"Поддержки: {'ВКЛ (' + str(sup.get('type')) + ', ' + str(sup.get('style')) + ')' if sup.get('enable_support') else 'выкл'}"
                     f" - {sup.get('reason', '')}")
    else:
        lines.append("Геометрия: отчёта нет (подбор по описанию)")
    lines.append("Отличия от пресета:")
    for section, title in (("overrides", "печать"), ("filament_overrides", "филамент")):
        for key, item in settings.get(section, {}).items():
            lines.append(f"  {key} = {item['value']}   [{item['source']}] {item['reason']}")
    for title, items in (("Шаги в интерфейсе", settings["manual_steps"]), ("Проверить в предпросмотре", settings["checks_in_preview"]),
                         ("Предупреждения", settings["warnings"]), ("Допущения", settings["assumptions"])):
        for text in items:
            lines.append(f"{title}: {text}")
    return "\n".join(lines)


def cmd_pick(args) -> int:
    settings = pick(args)
    verdict = settings["validation"]
    out = Path(args.out) if args.out else Path.cwd() / "print_settings.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(settings, ensure_ascii=False, indent=2))
    else:
        print(text_summary(settings))
        for item in verdict["errors"]:
            print(f"  ОШИБКА [{item['rule']}] {item['key']}: {item['text']}")
        print(f"записано: {out}")
    return 0 if verdict["ok"] else 1


def cmd_validate(args) -> int:
    settings = json.loads(Path(args.settings).read_text(encoding="utf-8"))
    verdict = validate(settings)
    if args.json:
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
    else:
        print("Проверка пройдена" if verdict["ok"] else f"Ошибок: {len(verdict['errors'])}")
        for level, title in (("errors", "ОШИБКА"), ("warnings", "предупреждение"), ("infos", "подсказка")):
            for item in verdict[level]:
                print(f"  {title} [{item['rule']}] {item['key']}: {item['text']}")
    return 0 if verdict["ok"] else 1


def cmd_presets(args) -> int:
    roots = sc.preset_roots()
    f = sc._first
    if args.filament:
        name, data = resolve_filament(args.filament, roots)
        print(name)
        for key in sorted(RULES):
            if RULES[key].get("scope") == "filament" and key in data:
                print(f"  {key} = {data[key]}")
        return 0
    names: list[str] = []
    for root in roots:
        folder = root / "process"
        if folder.is_dir():
            names += [p.stem for p in sorted(folder.glob("*@BBL A1.json")) if p.stem not in names]
    print("пресет | слой | стенки | верх/низ | заполнение | рисунок | порог | зазор поддержки | наружная/внутренняя/заполнение")
    for name in names:
        try:
            data = sc.load_preset("process", name, roots)
        except sc.SliceError:
            continue
        print(" | ".join(str(x) for x in (
            name, f(data.get("layer_height")), f(data.get("wall_loops")),
            f"{f(data.get('top_shell_layers'))}/{f(data.get('bottom_shell_layers'))}",
            f(data.get("sparse_infill_density")), f(data.get("sparse_infill_pattern")),
            f(data.get("support_threshold_angle")), f(data.get("support_top_z_distance")),
            "/".join(str(f(data.get(k))) for k in ("outer_wall_speed", "inner_wall_speed", "sparse_infill_speed")))))
    print("филаменты:")
    for material, name in MATERIALS.items():
        try:
            _, data = resolve_filament(name, roots)
        except SettingsError as exc:
            print(f"  {material}: не прочитан ({exc})")
            continue
        print(" | ".join(str(x) for x in (
            material, f(data.get("filament_type")), f(data.get("nozzle_temperature")),
            f(data.get("textured_plate_temp")), f(data.get("filament_max_volumetric_speed")),
            f"{f(data.get('fan_min_speed'))}/{f(data.get('fan_max_speed'))}", f(data.get("required_nozzle_HRC")))))
    return 0


def cmd_keys(args) -> int:
    word = (args.word or "").lower()
    for key, spec in RULES.items():
        if word and word not in key.lower() and word not in str(spec.get("ui", "")).lower() and word not in str(spec.get("note", "")).lower():
            continue
        span = spec.get("enum") if spec["type"] == "enum" else f"{spec.get('min', '')}..{spec.get('max', '')}"
        extra = f" ({spec['scope']})" if spec.get("scope") else ""
        print(f"{key}{extra} | {spec['type']} | {span} | {spec.get('ui', '')} | {spec.get('note', '')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Настройки печати Bambu Studio для Bambu Lab A1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pick", help="подобрать настройки по модели и классу")
    p.add_argument("model", nargs="?", type=Path)
    p.add_argument("--class", dest="class_name", help="класс: " + ", ".join(CLASSES) + " (или слово по-русски)")
    p.add_argument("--priority", help="прочность | вид | точность | скорость")
    p.add_argument("--material", choices=sorted(MATERIALS))
    p.add_argument("--filament", help="имя пресета филамента, например «Bambu PLA Basic @BBL A1»")
    p.add_argument("--process", help="свой базовый пресет процесса")
    p.add_argument("--printer", default=PRINTER_DEFAULT)
    p.add_argument("--bed", default=BED_DEFAULT)
    p.add_argument("--ams", default="unknown", choices=("unknown", "none", "lite", "hub"))
    p.add_argument("--hardened-nozzle", action="store_true")
    p.add_argument("--support-filament", default=None)
    p.add_argument("--supports", default="auto", choices=("auto", "on", "off"))
    p.add_argument("--rotate", type=int, help="сохранить STL в варианте положения N")
    p.add_argument("--request", help="запрос пользователя словами: из него берётся класс, если --class не указан")
    p.add_argument("--geo", help="готовый отчёт geo_report.py (JSON)")
    p.add_argument("--no-geo", action="store_true")
    p.add_argument("--samples", type=int, default=400)
    p.add_argument("--out", help="куда записать настройки (по умолчанию print_settings.json в текущей папке)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_pick)
    v = sub.add_parser("validate", help="проверить настройки.json")
    v.add_argument("settings")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_validate)
    s = sub.add_parser("slice", help="нарезать слайсером и сравнить")
    s.add_argument("settings")
    s.add_argument("--model", help="путь к STL, если в настройках его нет")
    s.add_argument("--baseline", action="store_true", help="добавить прогон пресета без правок")
    s.add_argument("--no-iterate", action="store_true", help="не включать поддержки автоматически")
    s.add_argument("--keep", type=Path, help="сохранить нарезанный проект, G-code и паспорт")
    s.add_argument("--force", action="store_true", help="слайсить даже с ошибками проверки")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_slice)
    t = sub.add_parser("thin-wall", help="сравнить Classic и Arachne на одном STL")
    t.add_argument("model", type=Path)
    t.add_argument("--kind", choices=("wall", "bridge", "overhang"), required=True)
    t.add_argument("--thickness-mm", type=_positive_mm, required=True)
    t.add_argument("--span-mm", type=_positive_mm, required=True)
    t.add_argument("--orientation", required=True)
    t.add_argument("--keep", type=Path, required=True)
    t.add_argument("--material", choices=sorted(MATERIALS), default="petg")
    t.add_argument("--printer", default=PRINTER_DEFAULT)
    t.add_argument("--process", default=CLASSES["household"]["process"])
    t.add_argument("--bed", default=BED_DEFAULT)
    t.set_defaults(func=_cmd_thin_wall)
    r = sub.add_parser("presets", help="таблицы пресетов из установленного Studio")
    r.add_argument("--filament")
    r.set_defaults(func=cmd_presets)
    k = sub.add_parser("keys", help="белый список ключей")
    k.add_argument("word", nargs="?")
    k.set_defaults(func=cmd_keys)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (SettingsError, sc.SliceError) as exc:
        print(f"ошибка: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
