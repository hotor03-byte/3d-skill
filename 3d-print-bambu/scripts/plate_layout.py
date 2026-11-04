"""Раскладка готовых STL по столам принтера: плотно, с зазором, передний левый угол свободен.

Запуск (нужны numpy, scipy, shapely, trimesh, pillow — через uv, см. SKILL.md):
    python -I plate_layout.py a.stl b.stl#4 --out STL/столы [--prefix Стол] [--gap 5] [--step 90]

  * «файл.stl#4» — четыре копии детали; без «#N» — одна.
  * Детали должны уже лежать так, как печатать (плоской стороной вниз): скрипт поворачивает только вокруг Z
    с шагом --step градусов (90 — быстро; 15 — плотнее, для длинных деталей по диагонали).
  * Порядок: крупные детали первыми, каждая — на первый стол, где помещается; не влезла — новый стол.
  * Bambu Studio ставит загруженный стол по центру, поэтому запретный угол (PRINTER_ZONE + зазор)
    проверяется для уже отцентрованной раскладки.

Результат в --out: «<prefix>_1.stl», «<prefix>_2.stl», … (детали стола одним файлом, центр в 0),
«<prefix>_раскладка.png» (план всех столов) и «<prefix>_раскладка.json» (повороты и сдвиги).
Код возврата: 0 — всё разложено, 1 — какая-то деталь не влезает даже на пустой стол, 2 — ошибка ввода.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # общие настройки принтера из check_fit.py

import numpy as np  # noqa: E402
import shapely  # noqa: E402
import trimesh  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from scipy.ndimage import binary_dilation  # noqa: E402
from scipy.signal import fftconvolve  # noqa: E402
from shapely import affinity  # noqa: E402

from check_fit import BED_X, BED_Y, ZONE_X, ZONE_Y  # noqa: E402

RES = 0.5               # мм на пиксель растра: точность укладки; итог перепроверяется точной геометрией
EDGE_MARGIN = 3.0       # мм до края стола (кайма в 1–2 линии и неточность центровки)
MIN_AREA = 1e-6         # мм²: треугольники меньше — вырожденные, в след детали не идут
GAP_TOLERANCE = 0.05    # мм: допуск точной проверки зазора (растр даёт запас ≥ RES)


@dataclass
class Part:
    name: str
    mesh: trimesh.Trimesh
    footprint: shapely.Geometry


@dataclass
class Placed:
    part: Part
    angle: float
    shift: tuple[float, float]          # сдвиг в координатах стола до центровки, мм
    poly: shapely.Geometry              # след на столе до центровки


@dataclass
class Plate:
    occ: np.ndarray                     # занятые пиксели (без зазора)
    items: list[Placed] = field(default_factory=list)


def footprint(mesh: trimesh.Trimesh) -> shapely.Geometry:
    """След детали на столе: объединение проекций всех треугольников на XY."""
    tri = mesh.triangles[:, :, :2]
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    area = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
    poly = shapely.union_all(shapely.polygons(tri[area > MIN_AREA]))
    return poly.buffer(0.05).buffer(-0.05)  # склеить щели между треугольниками


def load_parts(specs: list[str]) -> list[Part]:
    """«файл.stl#N» → N деталей; сетку ставит на z = 0."""
    parts = []
    for spec in specs:
        path_s, _, count_s = spec.rpartition("#") if "#" in Path(spec).name else (spec, "", "1")
        path, count = Path(path_s), int(count_s or 1)
        if not path.is_file():
            raise SystemExit(f"нет файла: {path}")
        mesh = trimesh.load_mesh(path)
        mesh.apply_translation([0, 0, -mesh.bounds[0][2]])
        fp = footprint(mesh)
        for k in range(count):
            parts.append(Part(f"{path.stem}" + (f" #{k + 1}" if count > 1 else ""), mesh, fp))
    return parts


def raster(poly: shapely.Geometry, res: float) -> tuple[np.ndarray, tuple[float, float]]:
    """Растр следа [ix, iy] и координата пикселя (0, 0) в мм (с полем в 1 пиксель)."""
    minx, miny, maxx, maxy = poly.bounds
    w, h = int(np.ceil((maxx - minx) / res)) + 2, int(np.ceil((maxy - miny) / res)) + 2
    img = Image.new("1", (w, h), 0)
    draw = ImageDraw.Draw(img)
    to_px = lambda c: [((x - minx) / res + 1, (y - miny) / res + 1) for x, y in c]  # noqa: E731
    for g in getattr(poly, "geoms", [poly]):
        draw.polygon(to_px(g.exterior.coords), fill=1)
        for hole in g.interiors:
            draw.polygon(to_px(hole.coords), fill=0)
    return np.array(img, bool).T, (minx - res, miny - res)


def disk(r_mm: float, res: float) -> np.ndarray:
    r = int(np.ceil(r_mm / res))
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


class Layout:
    """Жадная укладка «крупные первыми» на растре с проверкой центровки и запретного угла."""

    def __init__(self, gap: float, step: float, res: float = RES) -> None:
        self.gap, self.res = gap, res
        self.angles = [a for a in np.arange(0, 360, step) if a < 360]
        self.nx = int((BED_X - 2 * EDGE_MARGIN) / res)   # предел общего габарита стола, пикселей
        self.ny = int((BED_Y - 2 * EDGE_MARGIN) / res)
        # холст вдвое больше стола: раскладка может расти в любую сторону, потом центруется
        self.canvas = (2 * self.nx, 2 * self.ny)
        self.gap_kernel = disk(gap + res, res)  # +1 пиксель: растр округляет край
        self.plates: list[Plate] = []
        self.bias = 1
        # запретный угол в координатах стола: зона слайсера + зазор
        self.corner = (ZONE_X + gap, ZONE_Y + gap) if ZONE_X > 0 and ZONE_Y > 0 else None

    @staticmethod
    def _bbox(occ: np.ndarray) -> tuple[int, int, int, int] | None:
        """Габарит занятых пикселей [x0, x1) × [y0, y1) или None для пустого стола."""
        if not occ.any():
            return None
        xs, ys = np.nonzero(occ.any(axis=1))[0], np.nonzero(occ.any(axis=0))[0]
        return int(xs[0]), int(xs[-1]) + 1, int(ys[0]), int(ys[-1]) + 1

    def _corner_free(self, occ: np.ndarray, bbox, r: np.ndarray, ix: int, iy: int, cache: dict) -> bool:
        """Свободен ли запретный угол, если поставить растр r в (ix, iy) и отцентровать стол (как Bambu Studio).

        Растр не копируется: проверяются уже занятые пиксели в углу (с кэшем) и кусок самой детали в углу.
        """
        if self.corner is None:
            return True
        w, h = r.shape
        x0, x1, y0, y1 = (ix, ix + w, iy, iy + h) if bbox is None else (
            min(bbox[0], ix), max(bbox[1], ix + w), min(bbox[2], iy), max(bbox[3], iy + h))
        # пиксель i → x = i*res в координатах раскладки; после центровки x_стол = x − центр + BED/2
        lim_x = int(np.ceil((self.corner[0] + (x0 + x1) * self.res / 2 - BED_X / 2) / self.res))
        lim_y = int(np.ceil((self.corner[1] + (y0 + y1) * self.res / 2 - BED_Y / 2) / self.res))
        if lim_x <= 0 or lim_y <= 0:
            return True
        key = (lim_x, lim_y)
        if key not in cache:
            cache[key] = bool(occ[:lim_x, :lim_y].any())
        if cache[key]:
            return False
        if ix >= lim_x or iy >= lim_y:
            return True
        return not r[:lim_x - ix, :lim_y - iy].any()

    def _try(self, plate: Plate, part: Part) -> Placed | None:
        free = ~binary_dilation(plate.occ, self.gap_kernel) if plate.occ.any() else np.ones_like(plate.occ)
        bbox = self._bbox(plate.occ)
        cache: dict = {}
        best = None
        for angle in self.angles:
            poly = affinity.rotate(part.footprint, angle, origin=(0, 0))
            r, origin = raster(poly, self.res)
            if r.shape[0] > self.nx or r.shape[1] > self.ny:
                continue
            bad = fftconvolve((~free).astype(np.float32), r[::-1, ::-1].astype(np.float32), mode="valid")
            pos = np.argwhere(bad < 0.5)
            if not len(pos):
                continue
            score = self._scores(bbox, pos, r.shape, (self.nx, self.ny), self.bias)
            for k in np.argsort(score, kind="stable"):
                if not np.isfinite(score[k]):
                    break  # остальные позиции раздувают габарит больше стола
                if best is not None and score[k] >= best[0]:
                    break  # дальше только хуже уже найденного
                ix, iy = int(pos[k][0]), int(pos[k][1])
                if self._corner_free(plate.occ, bbox, r, ix, iy, cache):
                    shift = (ix * self.res - origin[0], iy * self.res - origin[1])
                    best = (score[k], Placed(part, float(angle), shift, affinity.translate(poly, *shift)), r, ix, iy)
                    break
        if best is None:
            return None
        _, placed, r, ix, iy = best
        plate.occ[ix:ix + r.shape[0], iy:iy + r.shape[1]] |= r
        plate.items.append(placed)
        return placed

    @staticmethod
    def _scores(bbox, pos: np.ndarray, shape: tuple[int, int], limit: tuple[int, int], bias: int) -> np.ndarray:
        """Площадь общего габарита после постановки (меньше — плотнее) + малый «прижим» к углу.

        bias = +1 прижимает к левому нижнему углу холста, −1 — к правому верхнему (для перекладки).
        Позиции, где габарит выходит за размер стола, получают inf.
        """
        x0, y0 = pos[:, 0], pos[:, 1]
        x1, y1 = x0 + shape[0], y0 + shape[1]
        if bbox is not None:
            x0, x1 = np.minimum(x0, bbox[0]), np.maximum(x1, bbox[1])
            y0, y1 = np.minimum(y0, bbox[2]), np.maximum(y1, bbox[3])
        score = ((x1 - x0) * (y1 - y0)).astype(np.float64) + bias * 1e-3 * (pos[:, 0] + pos[:, 1])
        score[((x1 - x0) > limit[0]) | ((y1 - y0) > limit[1])] = np.inf
        return score

    def _repack(self, parts: list[Part]) -> Plate | None:
        """Разложить заново набор деталей на один стол (оба направления прижима); None — не вышло."""
        saved = self.bias
        try:
            for bias in (1, -1):
                self.bias = bias
                plate = Plate(np.zeros(self.canvas, bool))
                if all(self._try(plate, p) for p in sorted(parts, key=lambda p: -p.footprint.area)):
                    return plate
            return None
        finally:
            self.bias = saved

    def add(self, part: Part) -> int | None:
        """Положить деталь; номер стола (с 1) или None, если не влезает даже на пустой стол.

        Порядок: дозаложить на готовый стол → переложить готовый стол целиком вместе с деталью → новый стол.
        """
        for i, plate in enumerate(self.plates):
            if self._try(plate, part):
                return i + 1
        for i, plate in enumerate(self.plates):
            repacked = self._repack([p.part for p in plate.items] + [part])
            if repacked is not None:
                self.plates[i] = repacked
                return i + 1
        plate = Plate(np.zeros(self.canvas, bool))
        if self._try(plate, part):
            self.plates.append(plate)
            return len(self.plates)
        return None


def centered(plate: Plate) -> tuple[float, float]:
    """Сдвиг, который ставит общий габарит стола по центру (как Bambu Studio)."""
    b = shapely.union_all([p.poly for p in plate.items]).bounds
    return BED_X / 2 - (b[0] + b[2]) / 2, BED_Y / 2 - (b[1] + b[3]) / 2


def verify(plate: Plate, gap: float) -> dict:
    """Точная проверка по геометрии: края стола, запретная зона, зазоры между деталями."""
    dx, dy = centered(plate)
    polys = [affinity.translate(p.poly, dx, dy) for p in plate.items]
    bed = shapely.box(0, 0, BED_X, BED_Y)
    zone = shapely.box(0, 0, ZONE_X, ZONE_Y) if ZONE_X > 0 and ZONE_Y > 0 else None
    errors = []
    for p, poly in zip(plate.items, polys):
        if not bed.contains(poly):
            errors.append(f"{p.part.name}: за краем стола")
        if zone is not None and poly.intersects(zone):
            errors.append(f"{p.part.name}: в запретной зоне")
    gaps = [polys[a].distance(polys[b]) for a, b in itertools.combinations(range(len(polys)), 2)]
    errors += [f"зазор {g:.2f} мм < {gap:g}" for g in gaps if g < gap - GAP_TOLERANCE]
    to_zone = min((poly.distance(zone) for poly in polys), default=None) if zone is not None else None
    fill = sum(p.part.footprint.area for p in plate.items) / (BED_X * BED_Y)
    return {"errors": errors, "min_gap_mm": round(min(gaps), 2) if gaps else None,
            "to_zone_mm": round(to_zone, 1) if to_zone is not None else None, "fill": round(fill, 3)}


def plate_mesh(plate: Plate) -> trimesh.Trimesh:
    """Детали стола одной сеткой; общий габарит по центру в 0, низ на z = 0."""
    meshes = []
    for p in plate.items:
        m = p.part.mesh.copy()
        m.apply_transform(trimesh.transformations.rotation_matrix(np.radians(p.angle), [0, 0, 1]))
        m.apply_translation([p.shift[0], p.shift[1], 0])
        meshes.append(m)
    out = trimesh.util.concatenate(meshes)
    c = out.bounds.mean(axis=0)
    out.apply_translation([-c[0], -c[1], -out.bounds[0][2]])
    return out


def draw_plan(plates: list[Plate], path: Path, scale: float = 2.4) -> None:
    """План столов: контуры деталей с номерами, запретная зона, список деталей под каждым столом."""
    w, h, pad = int(BED_X * scale), int(BED_Y * scale), 16
    rows = max((len(p.items) for p in plates), default=0)
    img = Image.new("RGB", (len(plates) * (w + pad) + pad, h + 70 + 18 * rows), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 14)
    except OSError:
        font = ImageFont.load_default()
    palette = ["#f08a5d", "#5aa9e6", "#7bc67b", "#c39bd3", "#f6c85f", "#6fc2c0", "#e57a8f"]
    for i, plate in enumerate(plates):
        ox, oy = pad + i * (w + pad), 40
        px = lambda x, y: (ox + x * scale, oy + h - y * scale)  # noqa: E731  (Y стола — вверх на картинке)
        d.rectangle([ox, oy, ox + w, oy + h], outline="black", width=2)
        if ZONE_X > 0 and ZONE_Y > 0:
            d.rectangle([px(0, ZONE_Y), px(ZONE_X, 0)], fill="#d0d0d0")
        dx, dy = centered(plate)
        for k, p in enumerate(plate.items, 1):
            poly = affinity.translate(p.poly, dx, dy)
            for g in getattr(poly, "geoms", [poly]):
                d.polygon([px(x, y) for x, y in g.exterior.coords], fill=palette[(k - 1) % len(palette)],
                          outline="black")
            c = poly.representative_point()
            d.text(px(c.x, c.y), str(k), fill="black", font=font, anchor="mm")
            d.text((ox, oy + h + 26 + 18 * (k - 1)), f"{k}. {p.part.name} ({p.angle:g}°)", fill="black", font=font)
        d.text((ox, 12), f"Стол {i + 1}: {len(plate.items)} дет.", fill="black", font=font)
    img.save(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stl", nargs="+", help="STL; «файл.stl#N» — N копий")
    ap.add_argument("--out", type=Path, required=True, help="папка для столов")
    ap.add_argument("--prefix", default="Стол")
    ap.add_argument("--gap", type=float, default=5.0, help="зазор между деталями, мм (по умолчанию 5)")
    ap.add_argument("--step", type=float, default=90.0, help="шаг поворота вокруг Z, градусы (90 или 15)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not 0 < args.step <= 360 or args.gap < 0:
        print("ошибка: --step от 0 до 360, --gap не меньше 0", file=sys.stderr)
        return 2
    parts = sorted(load_parts(args.stl), key=lambda p: -p.footprint.area)
    layout = Layout(args.gap, args.step)
    misfits = [p.name for p in parts if layout.add(p) is None]
    args.out.mkdir(parents=True, exist_ok=True)
    report = []
    for i, plate in enumerate(layout.plates, 1):
        path = args.out / f"{args.prefix}_{i}.stl"
        plate_mesh(plate).export(path)
        v = verify(plate, args.gap)
        report.append({"plate": i, "file": str(path), **v,
                       "parts": [{"name": p.part.name, "angle": p.angle, "shift_mm": [round(s, 2) for s in p.shift]}
                                 for p in plate.items]})
        state = "ОШИБКА: " + "; ".join(v["errors"]) if v["errors"] else "проверено"
        print(f"стол {i}: {len(plate.items)} дет., заполнение {v['fill']:.0%}, мин. зазор {v['min_gap_mm']} мм, "
              f"до угла {v['to_zone_mm']} мм — {state}")
        print("  " + ", ".join(f"{p.part.name} ({p.angle:g}°)" for p in plate.items))
    if layout.plates:
        draw_plan(layout.plates, args.out / f"{args.prefix}_раскладка.png")
    (args.out / f"{args.prefix}_раскладка.json").write_text(
        json.dumps({"bed": [BED_X, BED_Y], "zone": [ZONE_X, ZONE_Y], "gap": args.gap, "plates": report,
                    "misfits": misfits}, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in misfits:
        print(f"НЕ ВЛЕЗАЕТ даже на пустой стол: {name} — резать на части или проверить --step 15")
    bad = any(r["errors"] for r in report)
    return 1 if misfits or bad else 0


if __name__ == "__main__":
    sys.exit(main())
