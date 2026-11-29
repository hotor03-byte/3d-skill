"""Проверка STL под принтер пользователя (по умолчанию Bambu Lab, стол 250×250×250 мм, PETG).

Только стандартная библиотека Python. Запуск:
    python -I check_fit.py деталь.stl [ещё.stl ...] [--json]

Что проверяет:
  * габариты помещаются в рабочую область стола (PRINTER_BED) с запасом по краям;
  * при центровке (Bambu Studio ставит деталь по центру) деталь не попадает
    в запретную зону в переднем левом углу (PRINTER_ZONE); если не помещается — пробует поворот 90° вокруг Z;
  * сетка замкнута (каждое ребро — ровно у двух треугольников), объём > 0, нормали не вывернуты;
  * площадь опоры на столе: высокая деталь на маленьком пятне отрывается и падает — нужна кайма (brim);
  * объём и масса пластика при 100 % заполнении (верхняя оценка; точную даёт slice_check.py).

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


def env_floats(name: str, default: tuple[float, ...]) -> tuple[float, ...]:
    """Числа через запятую из переменной окружения; нет переменной — значения по умолчанию."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        vals = tuple(float(x) for x in raw.replace(";", ",").split(","))
    except ValueError:
        raise SystemExit(f"{name}={raw!r}: нужны числа через запятую") from None
    if not all(map(math.isfinite, vals)):
        raise SystemExit(f"{name}={raw!r}: нужны конечные числа")
    if len(vals) != len(default):
        raise SystemExit(f"{name}={raw!r}: нужно {len(default)} числа через запятую")
    return vals


BED_X, BED_Y, BED_Z = env_floats("PRINTER_BED", (250.0, 250.0, 250.0))  # мм, рабочая область
ZONE_X, ZONE_Y = env_floats("PRINTER_ZONE", (18.0, 28.0))            # мм, запретная зона спереди-слева
DENSITY = env_floats("FILAMENT_DENSITY", (1.27,))[0]                 # г/см³
EDGE_MARGIN = 2.0          # мм: запас до края стола (кромка, кайма в 1–2 линии)
WELD_DECIMALS = 4          # округление координат при сварке вершин (0,1 мкм — склеивает только совпадающие)
BASE_TOL = 0.05            # мм: грань считается лежащей на столе, если все вершины не выше низа + BASE_TOL
TALL_RATIO = 3.0           # высота / меньшая сторона пятна опоры, после которой деталь «высокая»
MIN_BASE_SHARE = 0.10      # доля опоры от габарита XY, ниже которой высокая деталь может оторваться
MIN_BASE_MM2 = 25.0        # мм²: опора меньше — почти всегда нужна кайма или другая ориентация

Tri = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]


def read_stl(path: Path, *, max_bytes: int | None = None, max_faces: int | None = None) -> list[Tri]:
    """Треугольники из двоичного или текстового STL."""
    if max_bytes is None:
        max_bytes = int(os.environ.get("SKILL3D_MAX_STL_MIB", "128")) * 1024 ** 2
    if max_faces is None:
        max_faces = int(os.environ.get("SKILL3D_MAX_TRIANGLES", "1000000"))
    if max_bytes <= 0 or max_faces <= 0:
        raise ValueError("лимиты STL должны быть положительными")
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError(f"STL превышает лимит размера: {size} > {max_bytes} байт")
    with path.open("rb") as stream:
        header = stream.read(min(84, max_bytes + 1))
        if len(header) == 84:
            count = struct.unpack_from("<I", header, 80)[0]
            if 84 + count * 50 == size and count > max_faces:
                raise ValueError(f"STL превышает лимит треугольников: {count} > {max_faces}")
        data = header + stream.read(max_bytes - len(header) + 1)
    if len(data) > max_bytes:
        raise ValueError("STL изменился и превысил лимит размера")
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + count * 50 == len(data):
            if count > max_faces:
                raise ValueError(f"STL превышает лимит треугольников: {count} > {max_faces}")
            tris = [(v[3:6], v[6:9], v[9:12])
                    for v in struct.iter_unpack("<12fH", data[84:])]
            if any(not math.isfinite(x) for tri in tris for vertex in tri for x in vertex):
                raise ValueError("координаты вершины должны быть конечными числами")
            return tris
    text = data.decode("utf-8", errors="replace")
    verts = []
    for line in text.splitlines():
        tokens = line.split()
        if not tokens or tokens[0] != "vertex":
            continue
        if len(tokens) != 4:
            raise ValueError("у вершины STL должно быть три координаты")
        vertex = tuple(float(x) for x in tokens[1:])
        if not all(map(math.isfinite, vertex)):
            raise ValueError("координаты вершины должны быть конечными числами")
        if len(verts) >= 3 * max_faces:
            raise ValueError(f"STL превышает лимит треугольников: {max_faces}")
        verts.append(vertex)
    if not verts or len(verts) % 3:
        raise ValueError("не похоже на STL (ни двоичный, ни текстовый)")
    return [tuple(verts[i:i + 3]) for i in range(0, len(verts), 3)]  # type: ignore[misc]


def _cross(a, b, c) -> tuple[float, float, float]:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)


def mesh_facts(tris: list[Tri]) -> dict:
    """Габариты, объём, замкнутость, вырожденные треугольники, площадь опоры на столе."""
    if not tris:
        raise ValueError("в файле нет треугольников")
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for a, b, c in tris:
        for p in (a, b, c):
            for k in range(3):
                if p[k] < lo[k]:
                    lo[k] = p[k]
                if p[k] > hi[k]:
                    hi[k] = p[k]
    volume = 0.0
    degenerate = 0
    base_area = 0.0
    edges: dict[tuple, int] = {}
    z_floor = lo[2] + BASE_TOL
    for a, b, c in tris:
        volume += (a[0] * (b[1] * c[2] - b[2] * c[1])
                   - a[1] * (b[0] * c[2] - b[2] * c[0])
                   + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        n = _cross(a, b, c)
        area2 = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
        if area2 < 1e-12:
            degenerate += 1
        elif max(a[2], b[2], c[2]) <= z_floor and n[2] / area2 < -0.99:
            base_area += area2 / 2.0
        keys = [tuple(round(x, WELD_DECIMALS) for x in p) for p in (a, b, c)]
        for i in range(3):
            e = (keys[i], keys[(i + 1) % 3]) if keys[i] < keys[(i + 1) % 3] else (keys[(i + 1) % 3], keys[i])
            edges[e] = edges.get(e, 0) + 1
    # нечётное число треугольников у ребра — дыра; чётное > 2 — поверхность касается сама себя (рука у тела
    # на сетке нейросети): тело замкнуто, слайсер печатает — предупреждение, а не проблема (05.11.2026)
    bad_edges = sum(1 for n in edges.values() if n % 2)
    touching = sum(1 for n in edges.values() if n > 2 and n % 2 == 0)
    size = [hi[k] - lo[k] for k in range(3)]
    if not all(map(math.isfinite, (*size, volume, base_area))):
        raise ValueError("не удалось вычислить конечные габариты, объём или опору")
    return {"triangles": len(tris), "size_mm": size,
            "volume_cm3": abs(volume) / 1000.0, "inverted": volume < 0,
            "watertight": bad_edges == 0, "open_or_shared_edges": bad_edges, "touching_edges": touching,
            "degenerate_triangles": degenerate, "base_area_mm2": base_area}


def zone_hit(w: float, d: float) -> bool:
    """Попадает ли габарит w×d, поставленный по центру, в угловую зону (грубая проверка по прямоугольнику)."""
    return (BED_X - w) / 2 < ZONE_X and (BED_Y - d) / 2 < ZONE_Y


def _tri_hits_rect(tri2d: list[tuple[float, float]], x1: float, y1: float) -> bool:
    """Пересекает ли треугольник прямоугольник [0, x1] × [0, y1] (теорема о разделяющей оси)."""
    xs, ys = [p[0] for p in tri2d], [p[1] for p in tri2d]
    if max(xs) <= 0 or min(xs) >= x1 or max(ys) <= 0 or min(ys) >= y1:
        return False
    corners = ((0.0, 0.0), (x1, 0.0), (x1, y1), (0.0, y1))
    for i in range(3):
        (ax, ay), (bx, by) = tri2d[i], tri2d[(i + 1) % 3]
        nx, ny = by - ay, ax - bx                       # нормаль к ребру
        if nx == 0 and ny == 0:
            continue
        t = [nx * px + ny * py for px, py in tri2d]
        r = [nx * px + ny * py for px, py in corners]
        if max(t) <= min(r) or max(r) <= min(t):
            return False
    return True


def zone_hit_exact(tris: list[Tri], rotate90: bool) -> bool:
    """Касается ли сама сетка (а не её габарит) угловой зоны после центровки на столе."""
    pts = [(-p[1], p[0]) if rotate90 else (p[0], p[1]) for t in tris for p in t]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    dx, dy = BED_X / 2 - (min(xs) + max(xs)) / 2, BED_Y / 2 - (min(ys) + max(ys)) / 2
    for i in range(0, len(pts), 3):
        tri2d = [(x + dx, y + dy) for x, y in pts[i:i + 3]]
        if _tri_hits_rect(tri2d, ZONE_X, ZONE_Y):
            return True
    return False


def placement(size: list[float], tris: list[Tri] | None = None) -> dict:
    """Варианты постановки на стол: как есть и с поворотом 90° вокруг Z.

    Если габарит задевает угловую зону, а сетка дана, — точная проверка по треугольникам
    (стол из нескольких деталей часто имеет пустой угол внутри габарита).
    """
    w, d, h = size
    variants = []
    for name, (x, y), rot in (("как есть", (w, d), False), ("поворот 90° вокруг Z", (d, w), True)):
        fits = x <= BED_X - 2 * EDGE_MARGIN and y <= BED_Y - 2 * EDGE_MARGIN and h <= BED_Z
        hit = zone_hit(x, y) and ZONE_X > 0 and ZONE_Y > 0
        if hit and fits and tris is not None:
            hit = zone_hit_exact(tris, rot)
        variants.append({"variant": name, "x_mm": round(x, 2), "y_mm": round(y, 2),
                         "fits_bed": fits, "hits_corner_zone": hit})
    ok = [v for v in variants if v["fits_bed"] and not v["hits_corner_zone"]]
    return {"variants": variants, "ok_variant": ok[0]["variant"] if ok else None,
            "height_ok": h <= BED_Z}


def base_warning(facts: dict) -> str | None:
    """Предупреждение о малой опоре: высокая деталь на маленьком пятне отрывается от стола."""
    w, d, h = facts["size_mm"]
    base = facts["base_area_mm2"]
    if base <= 0:
        return "нет плоской опоры на столе (низ — точка или ребро): переложить, срезать низ или нужны поддержки"
    tall = h > TALL_RATIO * max(min(w, d), 1e-6)
    if base < MIN_BASE_MM2 or (tall and base < MIN_BASE_SHARE * w * d):
        return f"мала площадь опоры ({base:.4g} мм² при высоте {h:.5g} мм): кайма (brim) или другая ориентация"
    return None


def check(path: Path) -> dict:
    """Все проверки одного STL; problems — то, что мешает печати, warnings — на что обратить внимание."""
    tris = read_stl(path)
    facts = mesh_facts(tris)
    place = placement(facts["size_mm"], tris)
    weight = round(facts["volume_cm3"] * DENSITY, 1)
    problems, warnings = [], []
    if not place["ok_variant"]:
        problems.append(f"не помещается на стол {BED_X:g}×{BED_Y:g}×{BED_Z:g} без угловой зоны — резать на части")
    if not facts["watertight"]:
        problems.append(f"сетка не замкнута: {facts['open_or_shared_edges']} открытых рёбер")
    if facts["touching_edges"]:
        warnings.append(f"поверхность касается сама себя по {facts['touching_edges']} рёбрам (обычно безвредно; "
                        "при ошибке слайсера — Repair в Bambu Studio)")
    if facts["volume_cm3"] <= 0:
        problems.append("нулевой объём")
    if facts["inverted"] and facts["volume_cm3"] > 0:
        warnings.append("нормали вывернуты наружу-внутрь (объём со знаком минус): слайсер может понять деталь неверно")
    if facts["degenerate_triangles"]:
        warnings.append(f"вырожденных треугольников: {facts['degenerate_triangles']} (обычно безвредно)")
    bw = base_warning(facts)
    if bw:
        warnings.append(bw)
    facts["volume_cm3"] = float(f"{facts['volume_cm3']:.12g}")
    return {"file": str(path), **facts, "placement": place, "mass_g_at_100pct": weight,
            "density_g_cm3": DENSITY, "problems": problems, "warnings": warnings, "ok": not problems}


def summary(r: dict) -> str:
    """Короткий отчёт в 2–4 строки."""
    x, y, z = (f"{value:.7g}" for value in r["size_mm"])
    lines = [f"{Path(r['file']).name}: {x}×{y}×{z} мм, {r['volume_cm3']:.4g} см³, "
             f"масса ≤ {r['mass_g_at_100pct']} г (при 100 %), опора {r['base_area_mm2']:.5g} мм², "
             f"треугольников {r['triangles']}"]
    lines.append(f"  размещение: {r['placement']['ok_variant'] or 'НЕТ'}")
    lines += [f"  ПРОБЛЕМА: {p}" for p in r["problems"]]
    lines += [f"  внимание: {w}" for w in r["warnings"]]
    if not r["problems"] and not r["warnings"]:
        lines.append("  проблем нет")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stl", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true", help="вывести JSON")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251
    results, code = [], 0
    for p in args.stl:
        try:
            r = check(p)
        except (OSError, ValueError, OverflowError, struct.error) as e:
            r = {"file": str(p), "ok": False, "problems": [f"не прочитан: {e}"], "warnings": []}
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
