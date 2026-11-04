"""Маска «с трещинами» v3 — по замерам фото товара (ref/фото_товара.webp).

Замеры с фото (вид спереди, масштаб по высоте 186 мм = 440 px → 0,4227 мм/px):
* силуэт вытянутый: ширина/высота 0,79 (подпись «185» на карточке с фото не сходится; 185 — примерно
  ширина по поверхности, с обхватом боков);
* глаза: внутренние углы ±12 мм на 7 мм выше середины, внешние ±62 мм на 18 мм выше; верхний край почти
  прямой (+7 мм от хорды), нижний глубокий (−15 мм) — «прищур» с подъёмом к вискам;
* крепление ремня — на боковом краю на уровне 18 мм выше середины;
* задний край на виде сбоку прямой → весь край в одной плоскости; трещины — выпуклые серебряные валики.

Стенка 5 мм (по нормали). Резинка — сквозные прорези в боковой стенке у края, где стенка уже смотрит вбок:
спереди их почти не видно, ничего не выступает. Печать — лёжа краем на столе (край ровный), без срезов.

Координаты: X — ширина (вправо, если смотреть на маску), Y — высота (лоб +Y), Z — вперёд; край в Z = 0.
Запуск: python src/mask.py
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import shapely
import trimesh
from scipy.interpolate import PchipInterpolator
from scipy.spatial import Delaunay, cKDTree
from shapely.geometry import LineString, Polygon

ROOT = Path(__file__).resolve().parents[1]

HEIGHT = 186.0
H2 = HEIGHT / 2
WALL = 5.0

# ширина силуэта / высоту ÷ √(f(1−f)) по уровням f сверху — замер compare_ref.py с фото
_F = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
_G = [1.87, 1.833, 1.80, 1.68, 1.612, 1.58, 1.531, 1.462, 1.425, 1.333, 1.29]
_g = PchipInterpolator(_F, _G)

DEPTH = 50.0            # глубина над плоскостью края: ~50 мм на виде сбоку; перебор по типовому лицу (tmp/sweep.py)
PROF_A, PROF_B = 0.60, 0.22   # профиль сбоку: самая выпуклая точка у рта, подбородок вперёд (как на фото)
WRAP = 2.4              # чем больше, тем площе середина и круче бока

# глаза (правый; левый — зеркально): внутренний и внешний угол, подъём верхнего и опускание нижнего края
EYE_IN, EYE_OUT = (12.3, 7.4), (62.0, 18.2)
EYE_TOP, EYE_BOT = 6.4, 14.0   # по compare_ref: вырез на фото 39–50 % высоты
EYE_TOP_PEAK, EYE_BOT_PEAK = 0.31, 0.14   # где по хорде (−1 внутр. … +1 наружн.) самая высокая/низкая точка

# прорезь под резинку
SLOT_Y = 18.0
SLOT_L, SLOT_W = 26.0, 4.0     # резинка до 25 мм
SLOT_FROM_EDGE = 9.5           # от края по поверхности до середины прорези (перемычка ~7,5 мм)

SEED = 11


# ---------- форма ----------
def frac(y):
    return np.clip((H2 - np.asarray(y, float)) / HEIGHT, 0.0, 1.0)


def half_width(y):
    f = frac(y)
    return HEIGHT * _g(f) * np.sqrt(f * (1 - f)) / 2


_fp = np.linspace(0, 1, 2001)
_pm = np.max(_fp**PROF_A * (1 - _fp) ** PROF_B)


def profile(y):
    f = frac(y)
    return DEPTH * f**PROF_A * (1 - f) ** PROF_B / _pm


def z_outer(x, y):
    hw = np.maximum(half_width(y), 1e-6)
    return profile(y) * np.clip(1 - np.abs(np.asarray(x) / hw) ** WRAP, 0, None)


def grad(fn, x, y, h=1e-3):
    return ((fn(x + h, y) - fn(x - h, y)) / (2 * h), (fn(x, y + h) - fn(x, y - h)) / (2 * h))


def z_inner(x, y):
    gx, gy = grad(z_outer, x, y)
    return z_outer(x, y) - WALL * np.sqrt(1 + gx**2 + gy**2)


def outline() -> Polygon:
    y = H2 - HEIGHT * (0.5 - 0.5 * np.cos(np.linspace(0, math.pi, 1500)))
    hw = half_width(y)
    pts = np.r_[np.c_[hw, y], np.c_[-hw[::-1], y[::-1]]]
    return Polygon(pts).buffer(0)


def _bump(u, peak, power=1.1):
    p = power * (1 + peak) / 2
    q = power * (1 - peak) / 2
    f = (1 + u) ** p * (1 - u) ** q
    return f / f.max()


def eye(side: int) -> Polygon:
    u = np.linspace(-1, 1, 500)
    (x0, y0), (x1, y1) = EYE_IN, EYE_OUT
    c = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    d = np.array([x1 - x0, y1 - y0]) / 2
    nrm = np.array([-d[1], d[0]]) / np.linalg.norm(d)
    top = c + np.outer(u, d) + np.outer(EYE_TOP * _bump(u, EYE_TOP_PEAK), nrm)
    bot = c + np.outer(u, d) - np.outer(EYE_BOT * _bump(u, EYE_BOT_PEAK), nrm)
    poly = Polygon(np.r_[bot, top[::-1]]).buffer(0)
    if side < 0:
        poly = shapely.transform(poly, lambda p: p * np.array([-1.0, 1.0]))
    return poly


# ---------- трещины с фото: X вправо (как смотрим на маску), Y вверх ----------
T, M, S = (2.6, 1.8), (2.0, 1.4), (1.5, 1.0)   # (ширина у основания, высота валика)
CRACKS = [
    ([(10, 97), (16, 68), (22, 55), (19, 40), (17, 30), (13, 17)], T, False),
    ([(17, 30), (10, 24), (5, 19)], S, True),
    ([(16, 68), (30, 60), (42, 52), (52, 44), (58, 30), (62, 18), (72, 8)], T, False),
    ([(70, 46), (66, 60), (60, 72)], S, True),
    ([(45, -1), (45, -12), (47, -28), (48, -42), (50, -58), (52, -75)], M, True),
    ([(47, -28), (56, -40), (62, -55)], S, True),
    ([(13, 6), (14, -3), (17, -13), (19, -25)], S, True),
    ([(-55, 88), (-62, 70), (-70, 52), (-76, 36), (-80, 24)], T, False),
    ([(-54, -1), (-56, -13), (-63, -28), (-70, -46), (-73, -60)], T, True),
    ([(-63, -28), (-60, -45), (-58, -62), (-55, -80)], M, True),
    ([(-40, -3), (-43, -12), (-47, -25), (-52, -40)], M, True),
    ([(-80, 8), (-78, -6), (-76, -20)], S, True),
]


def jag(pts, rng, levels=5, amp=0.15):
    for _ in range(levels):
        out = [pts[0]]
        for p, q in zip(pts[:-1], pts[1:]):
            d = q - p
            out += [(p + q) / 2 + np.array([-d[1], d[0]]) * rng.uniform(-amp, amp), q]
        pts = np.array(out)
    return pts


def crack_samples():
    rng = np.random.default_rng(SEED)
    xy, hw, hh, lines = [], [], [], []
    for pts, (w, h), taper in CRACKS:
        p = jag(np.array(pts, float), rng)
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        ss = np.linspace(0, s[-1], max(2, int(s[-1] / 0.1)))
        q = np.c_[np.interp(ss, s, p[:, 0]), np.interp(ss, s, p[:, 1])]
        ph = rng.uniform(0, 2 * math.pi, 2)
        wob = 1 + 0.12 * np.sin(ss / 7 + ph[0]) + 0.08 * np.sin(ss / 2.3 + ph[1])
        k = 0.3 + 0.7 * np.clip((s[-1] - ss) / (0.3 * s[-1]), 0, 1) if taper else np.ones_like(ss)
        xy.append(q)
        hw.append(w / 2 * k * wob)
        hh.append(h * k * wob)
        lines.append(LineString(q))
    return np.vstack(xy), np.concatenate(hw), np.concatenate(hh), lines


# ---------- сетка ----------
def ring_points(geom, step):
    out = []
    for g in getattr(geom, "geoms", [geom]):
        for r in (g.exterior, *g.interiors):
            n = max(8, int(math.ceil(r.length / step)))
            d = np.linspace(0, r.length, n, endpoint=False)
            out.append(shapely.get_coordinates(shapely.line_interpolate_point(r, d)))
    return np.vstack(out)


def grid(bounds, step):
    x0, y0, x1, y1 = bounds
    gx, gy = np.meshgrid(np.arange(x0, x1, step), np.arange(y0, y1, step))
    return np.c_[gx.ravel(), gy.ravel()]


def add_far(acc, cand, min_d):
    if len(cand):
        d, _ = cKDTree(np.vstack(acc)).query(cand)
        acc.append(cand[d >= min_d])


def shell() -> trimesh.Trimesh:
    outer = outline()
    plan = outer.difference(eye(1)).difference(eye(-1))
    shapely.prepare(plan)
    bnd = plan.boundary
    cxy, chw, chh, clines = crack_samples()
    band = shapely.union_all([l.buffer(1.9) for l in clines])
    shapely.prepare(band)

    pts = [ring_points(plan, 0.3)]
    for off in (0.5, 1.0, 1.6, 2.4, 3.3, 4.3, 5.4, 6.6, 8.0):  # частые кольца у края: там стенка круто изгибается
        inner = plan.buffer(-off)
        if not inner.is_empty:
            add_far(pts, ring_points(inner, 0.5), 0.25)
    fine = grid(plan.bounds, 0.25)
    fine = fine[shapely.contains_xy(band, *fine.T) & shapely.contains_xy(plan, *fine.T)]
    fine = fine[shapely.distance(bnd, shapely.points(fine)) >= 0.3]
    add_far(pts, fine, 0.18)
    coarse = grid(plan.bounds, 0.8) + 0.4
    coarse = coarse[shapely.contains_xy(plan, *coarse.T) & ~shapely.contains_xy(band, *coarse.T)]
    coarse = coarse[shapely.distance(bnd, shapely.points(coarse)) >= 8.5]
    add_far(pts, coarse, 0.5)

    P = np.vstack(pts)
    tri = Delaunay(P).simplices
    c = P[tri].mean(axis=1)
    tri = tri[shapely.contains_xy(plan, c[:, 0], c[:, 1])]
    a = P[tri]
    u, v = a[:, 1] - a[:, 0], a[:, 2] - a[:, 0]
    area = (u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) / 2
    keep = np.abs(area) > 1e-8
    tri, area = tri[keep], area[keep]
    tri[area < 0] = tri[area < 0][:, [0, 2, 1]]

    x, y = P[:, 0], P[:, 1]
    on_rim = shapely.distance(outer.exterior, shapely.points(P)) < 1e-6
    zo = z_outer(x, y)
    zi = np.maximum(z_inner(x, y), 0.0)          # у края изнанка выходит на плоскость стола
    dist, idx = cKDTree(cxy).query(P, distance_upper_bound=1.9)
    ok = np.isfinite(dist)
    rid = np.zeros(len(P))
    rid[ok] = chh[idx[ok]] * np.clip(1 - (dist[ok] / chw[idx[ok]]) ** 2, 0, None) ** 0.6
    zo = zo + rid * np.clip(zo / 3.0, 0, 1)      # у самого края валик сходит на нет
    zo[on_rim] = 0.0
    zi[on_rim] = 0.0

    n = len(P)
    bot_idx = np.where(on_rim, np.arange(n), np.arange(n) + n)   # на кромке верх и низ — одна точка
    V = np.vstack([np.c_[x, y, zo], np.c_[x, y, zi]])
    F = [tri, bot_idx[tri][:, ::-1]]
    e = np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    _, inv, cnt = np.unique(np.sort(e, axis=1), axis=0, return_inverse=True, return_counts=True)
    be = e[cnt[inv.ravel()] == 1]
    be = be[~(on_rim[be[:, 0]] & on_rim[be[:, 1]])]           # у наружной кромки стенки нет
    i, j = be[:, 0], be[:, 1]
    F += [np.c_[i, bot_idx[i], bot_idx[j]], np.c_[i, bot_idx[j], j]]
    mesh = trimesh.Trimesh(V, np.vstack(F), process=True)
    print(f"валик до {rid.max():.2f} мм; толщина в середине {float(z_outer(0, 0) - z_inner(0, 0)):.2f} мм")
    return mesh


# ---------- прорези под резинку ----------
def slot_cutter(side: int) -> trimesh.Trimesh:
    """Стадион 26×4, ось — по нормали к лицевой стороне в точке SLOT_FROM_EDGE мм от края."""
    x = side * float(half_width(SLOT_Y))
    walked = 0.0
    while walked < SLOT_FROM_EDGE:
        nx = x - side * 0.02
        walked += math.hypot(0.02, float(z_outer(nx, SLOT_Y) - z_outer(x, SLOT_Y)))
        x = nx
    p = np.array([x, SLOT_Y, float(z_outer(x, SLOT_Y))])
    gx, gy = grad(z_outer, x, SLOT_Y)
    nrm = np.array([-gx, -gy, 1.0])
    nrm /= np.linalg.norm(nrm)
    ty = np.array([0.0, 1.0, gy])
    ty -= nrm * (ty @ nrm)
    ty /= np.linalg.norm(ty)
    tx = np.cross(ty, nrm)
    prof = shapely.geometry.Point(0, 0).buffer(SLOT_W / 2, quad_segs=24)
    prof = shapely.affinity.scale(prof, 1, 1)
    stad = LineString([(0, -(SLOT_L - SLOT_W) / 2), (0, (SLOT_L - SLOT_W) / 2)]).buffer(SLOT_W / 2, quad_segs=24)
    cut = trimesh.creation.extrude_polygon(stad, 30.0)
    cut.apply_translation([0, 0, -20.0])
    M = np.eye(4)
    M[:3, :3] = np.c_[tx, ty, nrm]
    M[:3, 3] = p
    cut.apply_transform(M)
    ang = math.degrees(math.acos(abs(nrm[2])))
    print(f"прорезь x={x:.1f}: стенка там повёрнута от фронта на {ang:.0f}°")
    return cut


def clean(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    mesh = max(mesh.split(only_watertight=False), key=lambda b: len(b.faces))
    mesh = trimesh.Trimesh(np.round(mesh.vertices, 3), mesh.faces, process=True)
    mesh.update_faces(mesh.nondegenerate_faces(height=None))
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    trimesh.repair.fill_holes(mesh)
    trimesh.repair.fix_normals(mesh)
    return mesh


# ---------- посадка на типовое лицо ----------
# (x, y, z, что): начало — переносица, Y вверх, Z вперёд; усреднённое взрослое лицо, мм
FACE = [
    (0, -42, 22, "кончик носа"), (0, -55, 10, "под носом"), (0, -70, 11, "губы"),
    (0, -88, 3, "ямка под губой"), (0, -100, 0, "подбородок спереди"), (22, -98, -12, "подбородок сбоку"),
    (0, -105, -4, "подбородок"), (0, 12, 3, "надпереносье"), (0, 45, -3, "лоб"),
    (0, 70, -15, "верх лба"), (32, 0, -10, "глаз"), (48, 2, -20, "край глазницы"),
    (48, -25, -14, "скула"), (40, -62, -14, "щека"), (45, 50, -18, "лоб сбоку"),
    (60, 25, -40, "висок"), (55, -95, -55, "угол челюсти"),
]
PUPIL = (32, 0, -10)
EYE_Y_TARGET = 10.0     # зрачок напротив середины выреза по высоте


def place(pose, pts):
    phi, ty, tz = pose
    c, s = math.cos(phi), math.sin(phi)
    p = np.asarray(pts, float)
    return np.c_[p[:, 0], p[:, 1] * c - p[:, 2] * s + ty, p[:, 1] * s + p[:, 2] * c + tz]


def gaps(pose):
    q = place(pose, [f[:3] for f in FACE])
    inside = np.abs(q[:, 0]) < half_width(q[:, 1]) - 1
    inside &= np.abs(q[:, 1]) < H2
    g = np.where(inside, np.maximum(z_inner(q[:, 0], q[:, 1]), 0) - q[:, 2], np.inf)
    return g


MIN_GAP = 4.0


def fit_face():
    """Перебор наклона лица: зрачок на высоте выреза, лицо придвинуто до зазора MIN_GAP;
    лучший наклон — где лицо ближе всего к маске (глаза ближе к вырезам)."""
    best = None
    for deg in range(-25, 26):
        phi = math.radians(deg)
        e = place((phi, 0.0, 0.0), [PUPIL])[0]
        ty = EYE_Y_TARGET - e[1]
        g0 = gaps((phi, ty, 0.0))
        if not np.isfinite(g0).any():
            continue
        tz = float(np.min(g0[np.isfinite(g0)])) - MIN_GAP
        if best is None or tz > best[2]:
            best = (phi, ty, tz)
    g = gaps(best)
    print(f"посадка: наклон лица {math.degrees(best[0]):.0f}°, переносица в Z={best[2]:.1f} над краем")
    for (x, y, z, name), v in zip(FACE, g):
        print(f"  {name:16s} {'ниже/вне маски' if not np.isfinite(v) else f'{v:5.1f} мм'}")
    return best


def surface_width(y):
    xs = np.linspace(-float(half_width(y)), float(half_width(y)), 4000)
    zs = z_outer(xs, y)
    return float(np.sum(np.hypot(np.diff(xs), np.diff(zs))))


def main():
    fit_face()
    print(f"ширина по поверхности на уровне глаз: {surface_width(SLOT_Y):.0f} мм, "
          f"в проекции {2 * float(half_width(SLOT_Y)):.0f} мм")
    mesh = shell()
    for side in (1, -1):
        mesh = trimesh.boolean.difference([mesh, slot_cutter(side)], engine="manifold")
    mesh = clean(mesh)
    print("замкнута", mesh.is_watertight, "граней", len(mesh.faces), "габарит", mesh.extents.round(1))
    out = ROOT / "STL"
    mesh.export(out / "Маска_трещины_вид_спереди.stl")
    p = mesh.copy()   # печать лёжа: край на столе, лицо вверх — как в координатах маски
    p.apply_translation(-np.r_[p.bounds.mean(axis=0)[:2], p.bounds[0, 2]])
    p.export(out / "Маска_трещины_печать.stl")


if __name__ == "__main__":
    main()
