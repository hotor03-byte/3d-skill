"""Прочность печатной детали: аналитические оценки (не FEM) + учёт направления слоёв FDM.

Зачем: «влезает на стол и замкнута» не значит «выдержит нагрузку». Скрипт считает напряжения
по формулам сопротивления материалов, сравнивает с консервативными свойствами пластика и
даёт запас прочности (SF). Главная особенность FDM: деталь ломается по слоям - если растяжение
идёт ПОПЕРЁК слоёв, допускается меньшее напряжение.

Запуск (trimesh/numpy/scipy/manifold3d - постоянный Python figkit):
    python strength_check.py loads.json [--json] [--out отчёт.json]

loads.json (размеры мм, сила Н, напряжения МПа; пути STL относительно папки loads.json):
{
  "material": "PETG",
  "parts": {"кронштейн": "STL/кронштейн.stl"},
  "cases": [
    {"id": "полка", "type": "cantilever", "axis": "x", "L": 50, "F": 10, "force_dir": "z",
     "b": 20, "h": 5, "layers": "z", "sf_min": 2, "defl_max": 1.0},
    {"id": "полка-по-STL", "type": "cantilever", "axis": "x", "L": 50, "F": 10, "force_dir": "z",
     "section": {"part": "кронштейн", "axis": "x", "at": 0}, "layers": "z"},
    {"id": "ось", "type": "pin_shear", "axis": "z", "d": 5, "F": 100, "planes": 2, "layers": "z"},
    {"id": "стойка", "type": "column", "axis": "z", "L": 100, "F": 100, "b": 10, "h": 10,
     "end": "pinned", "layers": "z"},
    {"id": "тяга", "type": "tensile", "axis": "x", "d": 5, "F": 500, "layers": "z"}
  ]
}

Типы расчётов:
  cantilever        консоль с силой на конце: sigma = 6FL/(b h^2), прогиб = 4FL^3/(E b h^3).
  simply_supported  балка на двух опорах, сила посередине: sigma = 3FL/(2 b h^2),
                    прогиб = FL^3/(4 E b h^3).
  pin_shear         штырь/ось на срез: tau = F/(planes * pi d^2/4), planes 1 или 2.
  column            стойка: Эйлер F_cr = pi^2 E I_min/(K L)^2 (end: fixed-free K=2 по умолчанию,
                    pinned K=1, fixed-fixed K=0.5) + смятие F/(b h).
  tensile           растяжение: sigma = F/A (b*h или pi d^2/4).

Сечение: b (ширина) и h (высота ВДОЛЬ силы) задаются явно ИЛИ меряются по STL:
"section": {"part": ..., "axis": ..., "at": ...} - габарит сечения. Полое сечение (больше одного
контура) - предупреждение: габаритный прямоугольник завышает жёсткость, задай b/h явно.

layers - ось нормали слоёв (как деталь стоит на столе при печати, по умолчанию z).
Растяжение ПОПЕРЁК слоёв (ось детали вдоль нормали слоёв) считается по uts_z;
срез - когда плоскость среза режет слои (ось детали лежит в плоскости слоёв).

Материалы (консервативные стартовые оценки, МПа; проверять пробной печатью):
  PETG: uts_xy 50, uts_z 30, E 2100;  PLA: 60/30, E 3500;  ABS: 40/20, E 2000;  ASA: 45/22, E 2200.
Допускаемый срез = 0,6 * uts. Свои числа: "material_props": {"uts_xy": ..., "uts_z": ..., "E": ...}.

Границы: формулы для прямых балок/стоек без концентраторов напряжений (острые углы, отверстия
рядом с нагруженным сечением снижают реальную прочность); динамика/удар - поднимай sf_min до 4+.
Это оценка для решения «печатать/усилить», не инженерный расчёт ответственной детали.

Код возврата: 0 - все PASS, 1 - есть FAIL/ERROR, 2 - файл не прочитан.
"""
from __future__ import annotations

from efficiency import evidence_fields, sha256

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from spec_check import AXES, PLANE_AXES, load_mesh, section_loops

MATERIALS = {
    "PETG": {"uts_xy": 50.0, "uts_z": 30.0, "E": 2100.0},
    "PLA": {"uts_xy": 60.0, "uts_z": 30.0, "E": 3500.0},
    "ABS": {"uts_xy": 40.0, "uts_z": 20.0, "E": 2000.0},
    "ASA": {"uts_xy": 45.0, "uts_z": 22.0, "E": 2200.0},
}
SHEAR_FACTOR = 0.6
END_K = {"fixed-free": 2.0, "pinned": 1.0, "fixed-fixed": 0.5}


def section_dims(mesh, axis: int, at: float, force_dir: int | None) -> tuple[float, float, bool]:
    """b, h сечения по STL; h - вдоль силы. Третий элемент: сечение полое/с вырезами."""
    loops = section_loops(mesh, axis, at)
    if not loops:
        raise ValueError(f"сечение на {at} пустое")
    pts = np.vstack(loops)
    ext = pts.max(axis=0) - pts.min(axis=0)
    keep = PLANE_AXES[axis]
    if force_dir is None:
        return float(ext[0]), float(ext[1]), len(loops) > 1
    if force_dir == axis:
        raise ValueError("сила должна быть поперёк оси детали")
    i_h = keep.index(force_dir)
    i_b = 1 - i_h
    return float(ext[i_b]), float(ext[i_h]), len(loops) > 1


def resolve_bh(case: dict, meshes: dict, force_dir: int | None) -> tuple[float, float, list[str]]:
    notes = []
    if "section" in case:
        s = case["section"]
        b, h, hollow = section_dims(meshes[s["part"]], AXES[s["axis"]], float(s["at"]), force_dir)
        if hollow:
            notes.append("сечение полое: габарит завышает жёсткость, задай b/h явно для точности")
    else:
        b, h = float(case["b"]), float(case["h"])
    if b <= 0 or h <= 0:
        raise ValueError("b и h должны быть > 0")
    return b, h, notes


def allowable(props: dict, axis: int, layers: int, shear: bool = False) -> tuple[float, str]:
    # растяжение: ось вдоль нормали слоёв = разрыв по слоям;
    # срез: плоскость среза поперёк оси детали; она режет слои, когда ось ЛЕЖИТ в плоскости слоёв
    across = (axis != layers) if shear else (axis == layers)
    uts = props["uts_z"] if across else props["uts_xy"]
    note = "ПОПЕРЁК слоёв (uts_z)" if across else "вдоль слоёв (uts_xy)"
    return (SHEAR_FACTOR * uts if shear else uts), note


def calc_case(case: dict, meshes: dict, props: dict) -> dict:
    cid = case.get("id", case.get("type", "?"))
    ctype = case.get("type", "")
    res = {"id": cid, "type": ctype, "verdict": "ERROR", "note": ""}
    notes: list[str] = []
    try:
        axis = AXES[case.get("axis", "z")]
        layers = AXES[case.get("layers", "z")]
        F = float(case["F"])
        sf_min = float(case.get("sf_min", 2.0))
        if F <= 0:
            raise ValueError("F должна быть > 0")
        E = props["E"]

        if ctype in ("cantilever", "simply_supported"):
            force_dir = AXES[case.get("force_dir", "z")]
            L = float(case["L"])
            b, h, n = resolve_bh(case, meshes, force_dir)
            notes += n
            if ctype == "cantilever":
                sigma = 6 * F * L / (b * h * h)
                defl = 4 * F * L ** 3 / (E * b * h ** 3)
            else:
                sigma = 3 * F * L / (2 * b * h * h)
                defl = F * L ** 3 / (4 * E * b * h ** 3)
            allow, layer_note = allowable(props, axis, layers)
            sf = allow / sigma
            ok = sf >= sf_min
            if "defl_max" in case:
                ok = ok and defl <= float(case["defl_max"])
                if defl > float(case["defl_max"]):
                    notes.append(f"прогиб {defl:.2f} > лимита {case['defl_max']}")
            res.update(stress_MPa=round(sigma, 2), allowable_MPa=round(allow, 1),
                       SF=round(sf, 2), deflection_mm=round(defl, 3),
                       b=b, h=h, layers_note=layer_note,
                       verdict="PASS" if ok else "FAIL")
        elif ctype == "pin_shear":
            d = float(case["d"])
            planes = int(case.get("planes", 1))
            if planes not in (1, 2):
                raise ValueError("planes: 1 или 2")
            area = planes * math.pi * d * d / 4
            tau = F / area
            allow, layer_note = allowable(props, axis, layers, shear=True)
            sf = allow / tau
            res.update(stress_MPa=round(tau, 2), allowable_MPa=round(allow, 1),
                       SF=round(sf, 2), layers_note=layer_note,
                       verdict="PASS" if sf >= sf_min else "FAIL")
        elif ctype == "column":
            L = float(case["L"])
            b, h, n = resolve_bh(case, meshes, None)
            notes += n
            K = END_K[case.get("end", "fixed-free")]
            I_min = min(b * h ** 3, h * b ** 3) / 12
            F_cr = math.pi ** 2 * E * I_min / (K * L) ** 2
            sf_buck = F_cr / F
            sigma = F / (b * h)
            allow, layer_note = allowable(props, axis, layers)
            sf_crush = allow / sigma
            sf = min(sf_buck, sf_crush)
            res.update(F_cr_N=round(F_cr, 1), SF_buckling=round(sf_buck, 2),
                       stress_MPa=round(sigma, 2), SF_crushing=round(sf_crush, 2),
                       SF=round(sf, 2), layers_note=layer_note,
                       verdict="PASS" if sf >= sf_min else "FAIL")
            if sf_buck < sf_crush:
                notes.append("теряет устойчивость раньше смятия (Эйлер)")
        elif ctype == "tensile":
            if "d" in case:
                area = math.pi * float(case["d"]) ** 2 / 4
            else:
                b, h, n = resolve_bh(case, meshes, None)
                notes += n
                area = b * h
            sigma = F / area
            allow, layer_note = allowable(props, axis, layers)
            sf = allow / sigma
            res.update(stress_MPa=round(sigma, 2), allowable_MPa=round(allow, 1),
                       SF=round(sf, 2), layers_note=layer_note,
                       verdict="PASS" if sf >= sf_min else "FAIL")
        else:
            raise ValueError(f"неизвестный тип расчёта: {ctype!r}")
        notes.append("оценка без концентраторов; ответственную деталь проверять пробой")
        res["note"] = "; ".join(notes)
    except KeyError as exc:
        res["note"] = f"нет детали или поля {exc}"
    except Exception as exc:
        res["note"] = str(exc)
    return res


def run(path: Path) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    meshes = {name: load_mesh(base / rel) for name, rel in spec.get("parts", {}).items()}
    mat = spec.get("material", "PETG").upper()
    props = dict(MATERIALS.get(mat, MATERIALS["PETG"]))
    props.update(spec.get("material_props", {}))
    results = [calc_case(c, meshes, props) for c in spec.get("cases", [])]
    n_fail = sum(1 for r in results if r["verdict"] == "FAIL")
    n_err = sum(1 for r in results if r["verdict"] == "ERROR")
    evidence = evidence_fields("HEURISTIC", Path(__file__), sha256(path), ['Analytic strength estimate depends on material, load and layer assumptions.'])
    evidence["mesh_sha256"] = {name: sha256(base / rel) for name, rel in spec.get("parts", {}).items()}
    return {**evidence, "material": mat, "props": props,
            "verdict": "PASS" if results and not n_fail and not n_err else "FAIL",
            "summary": {"total": len(results),
                        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
                        "fail": n_fail, "error": n_err},
            "cases": results}


def print_table(report: dict) -> None:
    print(f"Материал: {report['material']} {report['props']}")
    print(f"{'ID':<16} {'тип':<18} {'напряжение':<12} {'допуск':<10} {'SF':<8} {'вердикт'}")
    for r in report["cases"]:
        print(f"{r['id']:<16} {r['type']:<18} {str(r.get('stress_MPa', '-')):<12} "
              f"{str(r.get('allowable_MPa', '-')):<10} {str(r.get('SF', '-')):<8} {r['verdict']}")
        extra = []
        if "deflection_mm" in r:
            extra.append(f"прогиб {r['deflection_mm']} мм")
        if "F_cr_N" in r:
            extra.append(f"F_cr {r['F_cr_N']} Н")
        if r.get("layers_note"):
            extra.append(r["layers_note"])
        if extra:
            print(f"{'':<16} {'; '.join(extra)}")
        if r.get("note"):
            print(f"{'':<16} {r['note']}")
    s = report["summary"]
    print(f"ИТОГ: {report['verdict']} ({s['pass']}/{s['total']} PASS, "
          f"{s['fail']} FAIL, {s['error']} ERROR)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Прочность печатной детали: аналитика + слои FDM")
    ap.add_argument("loads", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    try:
        report = run(args.loads)
    except Exception as exc:
        print(f"файл не прочитан: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_table(report)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())