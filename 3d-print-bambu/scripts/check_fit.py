"""Проверка STL под принтер пользователя (по умолчанию Bambu Lab A1, стол 250×250×250 мм, PETG).

Только стандартная библиотека Python. Запуск:
    python -I check_fit.py деталь.stl [ещё.stl ...] [--json]

Что проверяет:
  * габариты помещаются в рабочую область стола (PRINTER_BED) (запас по краям);
  * при центровке (Bambu Studio ставит деталь по центру) деталь не попадает
    в запретную зону в переднем левом углу стола ~18 (X) × 28 (Y) мм;
    если не помещается — пробует повернуть на 90° вокруг Z;
  * сетка замкнута (каждое ребро — ровно у двух треугольников), объём > 0;
  * объём и масса PETG при 100 % заполнении (верхняя оценка; реальная меньше).

Код возврата: 0 — всё в порядке, 1 — есть проблема, 2 — файл не прочитан.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
from pathlib import Path

# ── НАСТРОИТЬ ПОД СВОЙ ПРИНТЕР ─────────────────────────────────────────────────────────────
# Числа по умолчанию — принтер автора схемы (Bambu Lab, рабочая область 250 мм, запретная зона в переднем
# левом углу 18×28 мм). Можно не править файл, а задать переменные окружения:
#   PRINTER_BED="250,250,250"   рабочая область X,Y,Z в мм;
#   PRINTER_ZONE="18,28"        запретная зона спереди-слева (серая область на столе в слайсере); нет — "0,0";
#   FILAMENT_DENSITY="1.27"     плотность пластика, г/см³ (PETG 1,27; PLA 1,24; ABS 1,04; TPU 1,21).
def _floats(name: str, default: tuple[float, ...]) -> tuple[float, ...]:
    raw = os.environ.get(name, "")
    try:
        vals = tuple(float(x) for x in raw.replace(";", ",").split(",")) if raw else default
    except ValueError:
        raise SystemExit(f"{name}={raw!r}: нужны числа через запятую")
    if len(vals) != len(default):
        raise SystemExit(f"{name}={raw!r}: нужно {len(default)} числа через запятую")
    return vals


BED_X, BED_Y, BED_Z = _floats("PRINTER_BED", (250.0, 250.0, 250.0))  # мм, рабочая область
ZONE_X, ZONE_Y = _floats("PRINTER_ZONE", (18.0, 28.0))            # мм, запретная зона спереди-слева
EDGE_MARGIN = 2.0                                                 # мм, запас до края стола
PETG_DENSITY = _floats("FILAMENT_DENSITY", (1.27,))[0]           # г/см³ (имя историческое: любой пластик)
WELD_DECIMALS = 4              # округление координат при сварке вершин


def read_stl(path: Path) -> list[tuple[tuple[float, float, float], ...]]:
    data = path.read_bytes()
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + count * 50 == len(data):
            tris = []
            for i in range(count):
                v = struct.unpack_from("<12f", data, 84 + i * 50)
                tris.append((v[3:6], v[6:9], v[9:12]))
            return tris
    text = data.decode("utf-8", errors="replace")
    verts = [tuple(float(x) for x in line.split()[1:4])
             for line in text.splitlines() if line.strip().startswith("vertex")]
    if not verts or len(verts) % 3:
        raise ValueError("не похоже на STL (ни двоичный, ни текстовый)")
    return [tuple(verts[i:i + 3]) for i in range(0, len(verts), 3)]


def mesh_facts(tris) -> dict:
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    volume = 0.0
    edges: dict[tuple, int] = {}
    for a, b, c in tris:
        for p in (a, b, c):
            for k in range(3):
                lo[k] = min(lo[k], p[k])
                hi[k] = max(hi[k], p[k])
        volume += (a[0] * (b[1] * c[2] - b[2] * c[1])
                   - a[1] * (b[0] * c[2] - b[2] * c[0])
                   + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        keys = [tuple(round(x, WELD_DECIMALS) for x in p) for p in (a, b, c)]
        for i in range(3):
            e = tuple(sorted((keys[i], keys[(i + 1) % 3])))
            edges[e] = edges.get(e, 0) + 1
    bad_edges = sum(1 for n in edges.values() if n != 2)
    size = [hi[k] - lo[k] for k in range(3)]
    return {"triangles": len(tris), "size_mm": [round(s, 2) for s in size],
            "volume_cm3": round(abs(volume) / 1000.0, 2),
            "watertight": bad_edges == 0, "open_or_shared_edges": bad_edges}


def zone_hit(w: float, d: float) -> bool:
    """Попадает ли деталь w×d, поставленная по центру, в угловую зону."""
    return (BED_X - w) / 2 < ZONE_X and (BED_Y - d) / 2 < ZONE_Y


def placement(size: list[float]) -> dict:
    w, d, h = size
    limit = BED_X - 2 * EDGE_MARGIN
    variants = []
    for name, (x, y) in (("как есть", (w, d)), ("поворот 90° вокруг Z", (d, w))):
        fits = x <= limit and y <= limit and h <= BED_Z
        variants.append({"variant": name, "x_mm": round(x, 2), "y_mm": round(y, 2),
                         "fits_bed": fits, "hits_corner_zone": zone_hit(x, y)})
    ok = [v for v in variants if v["fits_bed"] and not v["hits_corner_zone"]]
    return {"variants": variants, "ok_variant": ok[0]["variant"] if ok else None,
            "height_ok": h <= BED_Z}


def check(path: Path) -> dict:
    facts = mesh_facts(read_stl(path))
    place = placement(facts["size_mm"])
    weight = round(facts["volume_cm3"] * PETG_DENSITY, 1)
    problems = []
    if not place["ok_variant"]:
        problems.append(f"не помещается на стол {BED_X:g}×{BED_Y:g}×{BED_Z:g} без угловой зоны — резать на части")
    if not facts["watertight"]:
        problems.append(f"сетка не замкнута: {facts['open_or_shared_edges']} рёбер")
    if facts["volume_cm3"] <= 0:
        problems.append("нулевой объём")
    return {"file": str(path), **facts, "placement": place,
            "petg_g_at_100pct": weight, "problems": problems, "ok": not problems}


def summary(r: dict) -> str:
    x, y, z = r["size_mm"]
    lines = [f"{Path(r['file']).name}: {x}×{y}×{z} мм, {r['volume_cm3']} см³, "
             f"PETG ≤ {r['petg_g_at_100pct']} г (при 100 %), треугольников {r['triangles']}"]
    lines.append(f"  размещение: {r['placement']['ok_variant'] or 'НЕТ'}")
    lines += [f"  ПРОБЛЕМА: {p}" for p in r["problems"]] or ["  проблем нет"]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stl", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true", help="вывести JSON")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251
    results, code = [], 0
    for p in args.stl:
        try:
            r = check(p)
        except (OSError, ValueError, struct.error) as e:
            r = {"file": str(p), "ok": False, "problems": [f"не прочитан: {e}"]}
            code = 2
        results.append(r)
        if not r["ok"] and code == 0:
            code = 1
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(summary(r) if "size_mm" in r else f"{r['file']}: {r['problems'][0]}")
    return code


if __name__ == "__main__":
    sys.exit(main())
