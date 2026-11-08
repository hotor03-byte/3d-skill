"""Набор для органики под печать: неявные поверхности (SDF) с плавным слиянием -> STL.

Для фигурок, животных, декора по фото/видео, когда build123d слишком «механический», а нейросеть
image-to-3D не держит размеры (вешалка, ручка, подставка в форме зверя). Проверено на вешалке
«Пудель» (2026-11-08): морда с ртом, глазом и ноздрями, кок прядями, уши-локоны, помпоны-клубки.

Как пользоваться (в своём скрипте модели):

    import sys; sys.path.insert(0, r"<папка навыка>/scripts")
    from sdf_kit import Field, capsule, ellipsoid, sphere, fluted, wool_ball, engrave_line, surface_y

    F = Field(lo=(-60, -20, -20), hi=(60, 20, 40), h=0.25)    # мм; 0,25 — для бороздок от 0,6 мм
    F.add(capsule((0, 0, 0), (40, 0, 10), 6, 4, ry=0.8), k=2)  # k — радиус плавного слияния, мм
    wool_ball(F, (45, 0, 12), axis=(1, 0, 0.3), L=8, W=7, H=6.5, n_tufts=11, seed=1)
    engrave_line(F, [(10, 2), (20, 1.5)], side=+1, r=0.6, depth=0.4)   # рот, волны, складки
    mesh = F.mesh()          # trimesh, замкнутая; несколько кусков -> RuntimeError с их центрами

Правила (по ошибкам пуделя):
  * Поле считается только в рамке примитива: Field.add/sub — быстро даже на 300 мм при шаге 0,25.
  * Гравировка (рот, глаз, волны уха) — по НАРУЖНОЙ поверхности: surface_y ищет снаружи внутрь;
    изнутри первой попадётся щель между деталями (ухо над шеей) и бороздка уйдёт внутрь.
  * Детали, наложенные на поверхность (веко, бровь), ставить ниже найденной поверхности, иначе
    торчат шишками.
  * Бороздка под сопло 0,4: ширина >= 1,2 мм (r >= 0,6), глубина 0,4–0,6 мм.
  * Помпон/шерсть — не шар и не гроздь шаров: овальное ядро + длинные пряди, наполовину утопленные
    (wool_ball). Мало прядей и длинные — «клубок пряжи», много коротких — «цветная капуста».
Зависимости: numpy, scikit-image, trimesh (+ scipy, networkx для trimesh.split).
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np

Prim = tuple[Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray], np.ndarray, np.ndarray]
FAR = 50.0      # значение «далеко от тела» в пустом поле, мм


# ---------------------------------------------------------------- примитивы
def capsule(a, b, r1: float, r2: float, ry: float = 1.0) -> Prim:
    """Капсула a–b с радиусом r1 -> r2; ry < 1 — сплющена по Y (толщина вешалки, ухо-прядь)."""
    a = np.asarray(a, float)
    b = np.asarray(b, float)

    def f(X, Y, Z):
        ba = b - a
        bay = ba[1] / ry
        l2 = max(ba[0] ** 2 + bay ** 2 + ba[2] ** 2, 1e-12)
        px, py, pz = X - a[0], (Y - a[1]) / ry, Z - a[2]
        t = np.clip((px * ba[0] + py * bay + pz * ba[2]) / l2, 0, 1)
        dx, dy, dz = px - ba[0] * t, py - bay * t, pz - ba[2] * t
        return (np.sqrt(dx * dx + dy * dy + dz * dz) - (r1 + (r2 - r1) * t)) * min(1.0, ry)

    m = max(r1, r2)
    return f, np.minimum(a, b) - m, np.maximum(a, b) + m


def sphere(c, r: float) -> Prim:
    c = np.asarray(c, float)

    def f(X, Y, Z):
        return np.sqrt((X - c[0]) ** 2 + (Y - c[1]) ** 2 + (Z - c[2]) ** 2) - r

    return f, c - r, c + r


def frame(axis) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Базис детали: u — вдоль оси, e1 — в плоскости XZ (если можно), e2 = u × e1."""
    u = np.asarray(axis, float)
    u = u / np.linalg.norm(u)
    e1 = np.cross(u, [0, 1, 0])
    if np.linalg.norm(e1) < 1e-6:
        e1 = np.array([1.0, 0, 0])
    e1 = e1 / np.linalg.norm(e1)
    return u, e1, np.cross(u, e1)


def _ellipsoid_local(a, b1, b2, L, W, H):
    k0 = np.sqrt((a / L) ** 2 + (b1 / W) ** 2 + (b2 / H) ** 2)
    k1 = np.sqrt((a / L ** 2) ** 2 + (b1 / W ** 2) ** 2 + (b2 / H ** 2) ** 2)
    return k0 * (k0 - 1.0) / np.maximum(k1, 1e-9)


def ellipsoid(c, radii: Sequence[float], axis=(1, 0, 0)) -> Prim:
    """Эллипсоид: radii = (вдоль axis, поперёк в плоскости XZ, по толщине)."""
    c = np.asarray(c, float)
    u, e1, e2 = frame(axis)
    L, W, H = radii

    def f(X, Y, Z):
        px, py, pz = X - c[0], Y - c[1], Z - c[2]
        return _ellipsoid_local(px * u[0] + py * u[1] + pz * u[2], px * e1[0] + py * e1[1] + pz * e1[2],
                                px * e2[0] + py * e2[1] + pz * e2[2], L, W, H)

    m = max(radii)
    return f, c - m, c + m


def fluted(c, axis, L: float, W: float, H: float, n: int, amp: float, twist: float = 0.0) -> Prim:
    """Эллипсоид с n рёбрами вдоль оси высотой amp (ступня-«варежка» с пальцами, тыква, бутон).
    К концам по оси рёбра сходятся; twist — закрутка рёбер, рад на полуось."""
    c = np.asarray(c, float)
    u, e1, e2 = frame(axis)

    def f(X, Y, Z):
        px, py, pz = X - c[0], Y - c[1], Z - c[2]
        a = px * u[0] + py * u[1] + pz * u[2]
        b1 = px * e1[0] + py * e1[1] + pz * e1[2]
        b2 = px * e2[0] + py * e2[1] + pz * e2[2]
        fade = np.clip(np.sqrt(b1 ** 2 + b2 ** 2) / (0.6 * min(W, H)), 0, 1)
        return _ellipsoid_local(a, b1, b2, L, W, H) - amp * fade * np.cos(n * np.arctan2(b2, b1) + twist * a / L)

    m = max(L, W, H) + amp
    return f, c - m, c + m


# ---------------------------------------------------------------- поле
class Field:
    """Решётка значений SDF; add — плавное объединение, sub — вычитание, mesh — marching cubes."""

    def __init__(self, lo, hi, h: float):
        self.lo = np.asarray(lo, float)
        self.h = float(h)
        self.n = np.ceil((np.asarray(hi, float) - self.lo) / h).astype(int) + 1
        self.d = np.full(tuple(self.n), FAR, np.float32)

    def _region(self, bmin, bmax):
        i0 = np.clip(np.floor((bmin - self.lo) / self.h).astype(int), 0, self.n)
        i1 = np.clip(np.ceil((bmax - self.lo) / self.h).astype(int) + 1, 0, self.n)
        sl = tuple(slice(int(a), int(b)) for a, b in zip(i0, i1))
        ax = [self.lo[k] + self.h * np.arange(i0[k], i1[k]) for k in range(3)]
        return (sl, *np.meshgrid(*ax, indexing="ij"))

    def add(self, prim: Prim, k: float = 0.0) -> None:
        """Объединить; k > 0 — плавный переход радиусом ~k мм (полиномиальный smin)."""
        f, bmin, bmax = prim
        pad = k + 2 * self.h + 0.5
        sl, X, Y, Z = self._region(bmin - pad, bmax + pad)
        if X.size == 0:
            return
        b = np.nan_to_num(f(X, Y, Z), nan=FAR).astype(np.float32)
        a = self.d[sl]
        if k <= 0:
            self.d[sl] = np.minimum(a, b)
        else:
            hh = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
            self.d[sl] = b * (1 - hh) + a * hh - k * hh * (1 - hh)

    def sub(self, prim: Prim, k: float = 0.0) -> None:
        """Вычесть; k > 0 — края выреза скруглены (бороздка без рваной кромки)."""
        f, bmin, bmax = prim
        sl, X, Y, Z = self._region(bmin - 1 - k, bmax + 1 + k)
        if not X.size:
            return
        a = self.d[sl]
        b = -np.nan_to_num(f(X, Y, Z), nan=FAR).astype(np.float32)
        if k <= 0:
            self.d[sl] = np.maximum(a, b)
        else:   # гладкий максимум
            hh = np.clip(0.5 - 0.5 * (b - a) / k, 0, 1)
            self.d[sl] = b * (1 - hh) + a * hh + k * hh * (1 - hh)

    def mesh(self, min_volume: float = 1.0):
        """Замкнутая сетка одним куском; несколько кусков -> RuntimeError (деталь «висит» отдельно)."""
        import trimesh
        from skimage import measure

        if (self.d[[0, -1]] <= 0).any() or (self.d[:, [0, -1]] <= 0).any() or (self.d[:, :, [0, -1]] <= 0).any():
            raise RuntimeError("тело касается края поля — расширь lo/hi")
        v, fcs, _, _ = measure.marching_cubes(self.d, level=0.0, spacing=(self.h,) * 3)
        m = trimesh.Trimesh(v + self.lo, fcs[:, ::-1], process=True)
        m.update_faces(m.nondegenerate_faces())
        m.remove_unreferenced_vertices()
        m.merge_vertices()
        parts = sorted((c for c in m.split(only_watertight=False) if abs(c.volume) > min_volume),
                       key=lambda c: -abs(c.volume))
        if len(parts) != 1:
            main = parts[0]
            # пустота: внутренняя оболочка — внутри рамки тела, обход граней обратный (знак объёма другой)
            voids = [c for c in parts[1:] if (c.bounds[0] > main.bounds[0]).all()
                     and (c.bounds[1] < main.bounds[1]).all() and c.volume * main.volume < 0]
            if voids:
                raise RuntimeError("пустота внутри тела (вырез не дошёл до поверхности — ноздря, глаз?), центры: "
                                   + ", ".join(str(c.bounds.mean(0).round(1)) for c in voids))
            raise RuntimeError(f"сетка из {len(parts)} кусков (деталь висит отдельно), центры: "
                               + ", ".join(str(c.bounds.mean(0).round(1)) for c in parts))
        out = parts[0]
        out.fix_normals()
        return out


# ---------------------------------------------------------------- составные
def catmull(pts, n: int = 8) -> np.ndarray:
    """Сплайн Катмулла — Рома через точки (любой размерности), n отрезков на интервал."""
    pts = np.asarray(pts, float)
    ext = np.vstack([2 * pts[0] - pts[1], pts, 2 * pts[-1] - pts[-2]])
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for t in np.linspace(0, 1, n, endpoint=False):
            out.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(pts[-1])
    return np.array(out)


def tube(F: Field, pts_r: Sequence[Sequence[float]], k: float = 0.0, ry: float = 1.0) -> None:
    """Плавная «трубка» по точкам (x, y, z, r): туловище, хвост, шея, прядь кока."""
    dense = catmull(pts_r)
    for p0, p1 in zip(dense[:-1], dense[1:]):
        F.add(capsule(p0[:3], p1[:3], p0[3], p1[3], ry=ry), k)


def wool_ball(F: Field, c, axis, L: float, W: float, H: float, n_tufts: int, seed: int,
              k: float = 0.45, rt_share: float = 0.36, span=(2.0, 2.6), curl=(0.2, 0.5)) -> None:
    """Помпон-клубок: овальное ядро + закрученные пряди, наполовину утопленные в ядро.

    L — полуось вдоль axis, W и H — поперёк. Вершины прядей ложатся на эллипсоид L×W×H.
    Пряди: дуги длиной span (рад) с подкруткой curl, по сфере Фибоначчи, seed — повторяемо.
    7–11 длинных прядей — «намотанная пряжа» (хвост, браслет пуделя); 20 коротких — кудряшки.
    """
    rng = np.random.default_rng(seed)
    c = np.asarray(c, float)
    u, e1, e2 = frame(axis)
    basis = np.stack([u * L, e1 * W, e2 * H])
    rt = rt_share * min(L, W, H)
    core = 1 - 0.55 * rt_share
    F.add(ellipsoid(c, (L * core, W * core, H * core), axis), 0.6)
    golden = math.pi * (3 - math.sqrt(5))
    for i in range(n_tufts):
        zc = 1 - 2 * (i + 0.5) / n_tufts
        th = golden * i + rng.uniform(-0.3, 0.3)
        rr = math.sqrt(1 - zc * zc)
        n0 = np.array([zc, rr * math.cos(th), rr * math.sin(th)])
        t0 = np.cross(n0, rng.normal(size=3))
        t0 /= np.linalg.norm(t0)
        b0 = np.cross(n0, t0)
        arc = rng.uniform(*span)
        tw = rng.uniform(*curl) * rng.choice([-1, 1])
        pts = []
        for s in np.linspace(-arc / 2, arc / 2, 9):
            d = math.cos(tw * s) * t0 + math.sin(tw * s) * b0
            pts.append(c + ((math.cos(s) * n0 + math.sin(s) * d) * (1 - rt_share)) @ basis)
        rad = [rt * (0.55 + 0.45 * math.sin(math.pi * j / 8)) for j in range(9)]
        for j in range(8):
            F.add(capsule(pts[j], pts[j + 1], rad[j], rad[j + 1]), k)


def surface_y(F: Field, x: float, z: float, side: int) -> float:
    """Наружная поверхность по толщине (Y) в точке (x, z) со стороны side (+1 / -1).

    Снаружи внутрь: изнутри первой попалась бы щель между деталями (ухо над шеей)."""
    ix = int(round((x - F.lo[0]) / F.h))
    iz = int(round((z - F.lo[2]) / F.h))
    if not (0 <= ix < F.n[0] and 0 <= iz < F.n[2]):
        raise ValueError(f"точка x={x:.1f}, z={z:.1f} вне поля")
    col = F.d[ix, :, iz]
    steps = range(int(F.n[1]) - 1, -1, -1) if side > 0 else range(int(F.n[1]))
    for iy in steps:
        if col[iy] <= 0:
            return float(F.lo[1] + iy * F.h)
    raise RuntimeError(f"поверхность не найдена в x={x:.1f}, z={z:.1f}")


def engrave_line(F: Field, xz: Sequence[Sequence[float]], side: int, r: float = 0.6,
                 depth: float = 0.45, samples: int = 4, k: float = 0.3, smooth: int = 2) -> None:
    """Бороздка по наружной поверхности вдоль ломаной xz (мм): рот, волны уха, складки, пальцы.

    Поверхность берётся в каждой точке (samples точек на отрезок); центр трубки радиуса r — на r - depth
    НАД поверхностью, так что вырез ровно depth в глубину и ~2·sqrt(2·r·depth - depth²) в ширину;
    при r >= 0,6 и depth >= 0,4 бороздка печатается соплом 0,4.
    smooth — полуширина скользящего среднего по найденной поверхности (шаг сетки даёт «лесенку» — рваную
    бороздку, пудель v2); k — скругление кромки (Field.sub).
    """
    dense = []
    for (x0, z0), (x1, z1) in zip(xz[:-1], xz[1:]):
        for t in np.linspace(0, 1, samples, endpoint=False):
            dense.append((x0 + (x1 - x0) * t, z0 + (z1 - z0) * t))
    dense.append(tuple(xz[-1]))
    ys = np.array([abs(surface_y(F, x, z, side)) for x, z in dense])
    if smooth > 0 and len(ys) > 2:
        pad = np.pad(ys, smooth, mode="edge")
        ys = np.convolve(pad, np.ones(2 * smooth + 1) / (2 * smooth + 1), mode="valid")
    pts = [np.array([x, side * (y + (r - depth)), z]) for (x, z), y in zip(dense, ys)]
    for p0, p1 in zip(pts[:-1], pts[1:]):
        F.sub(capsule(p0, p1, r, r), k)


def halfspace(c, normal, box: float) -> Prim:
    """Полупространство «за плоскостью» (со стороны -normal), ограниченное рамкой ±box вокруг c — для среза."""
    c = np.asarray(c, float)
    n = np.asarray(normal, float) / np.linalg.norm(normal)

    def f(X, Y, Z):
        return (X - c[0]) * n[0] + (Y - c[1]) * n[1] + (Z - c[2]) * n[2]

    return f, c - box, c + box


def paw(F: Field, heel, forward, up, L: float, W: float, H: float, n_toes: int = 4,
        k: float = 1.6, toe_k: float = 0.2) -> None:
    """Лапа-«тапочка» собаки/кошки: высокая пятка, к носку ниже, ровная подошва, на носке n_toes пальцев.

    heel — центр пятки: над осью лапы на H/2 − радиус лапы (подошва продолжает низ лапы, пятка торчит
    вверх клином — так на видео); forward — куда смотрит носок (≈ вдоль лапы), up — от подошвы вверх;
    L — длина, W — ширина, H — высота у пятки (у пальцев ~0,55 H). Пальцы — валики веером на передней
    половине, их кончики — бугорки у подошвы. Замер пуделя (кадр 10,8 с): L 17, H 10 → 5, W 7 мм.
    Стандарт пуделя: «лапы небольшие, овальные, пальцы выгнуты, подушечки толстые».
    Урок v2: рёбра по кругу (fluted) дают бутон-чеснок без подошвы — для лапы не годится.
    """
    f = np.asarray(forward, float); f = f / np.linalg.norm(f)
    u = np.asarray(up, float); u = u - f * (u @ f); u = u / np.linalg.norm(u)
    s = np.cross(f, u)
    heel = np.asarray(heel, float)
    # подошва — из нижних краёв пятки, плюсны и пальцев (без среза: срез плоскостью задевает соседей)
    F.add(ellipsoid(heel + f * 0.25 * L - u * 0.05 * H, (0.34 * L, 0.47 * W, 0.45 * H), f), k)  # пятка
    F.add(ellipsoid(heel + f * 0.5 * L - u * 0.24 * H, (0.28 * L, 0.48 * W, 0.26 * H), f), k)  # плюсна
    # передняя половина сверху — пальцы (на видео бороздки видны сверху от носка до середины)
    rt = min(W / (2 * n_toes) * 1.7, 0.34 * H)
    for i in range(n_toes):
        t = (i - (n_toes - 1) / 2) / max(1.0, (n_toes - 1) / 2)          # -1 … 1
        side = s * t * (W / 2 - rt * 0.85)
        root = heel + f * 0.58 * L + side * 0.75 - u * (0.5 * H - 1.15 * rt)  # короткие пальцы на носке
        tip = heel + f * (L - rt - 0.06 * L * abs(t)) + side - u * (0.5 * H - rt)
        knuckle = (root + tip) / 2 + u * 0.25 * H                           # выгнутый палец («костяшка»)
        F.add(capsule(root, knuckle, rt * 0.85, rt), toe_k)
        F.add(capsule(knuckle, tip, rt, rt * 0.95), toe_k)
    # бороздки между пальцами сверху: от носка назад до середины ступни
    for i in range(n_toes - 1):
        t = (i + 0.5 - (n_toes - 1) / 2) / max(1.0, (n_toes - 1) / 2)
        gap = s * t * (W / 2 - rt * 0.85)
        front = heel + f * (L - 0.6 * rt) + gap - u * (0.5 * H - 2.1 * rt)
        back = heel + f * 0.6 * L + gap * 0.75 - u * (0.5 * H - 2.6 * rt)
        F.sub(capsule(back, front, 0.3 * rt, 0.5 * rt), 0.2)


# ---------------------------------------------------------------- вырезание силуэтов
def polygon_sdf_2d(px: np.ndarray, pz: np.ndarray, poly: Sequence[Sequence[float]]) -> np.ndarray:
    """Знаковое расстояние до замкнутого многоугольника на плоскости (x, z): < 0 внутри."""
    poly = np.asarray(poly, float)
    d2 = np.full(px.shape, np.inf)
    inside = np.zeros(px.shape, bool)
    for (ax, az), (bx, bz) in zip(poly, np.roll(poly, -1, axis=0)):
        ex, ez = bx - ax, bz - az
        wx, wz = px - ax, pz - az
        t = np.clip((wx * ex + wz * ez) / max(ex * ex + ez * ez, 1e-12), 0, 1)
        d2 = np.minimum(d2, (wx - ex * t) ** 2 + (wz - ez * t) ** 2)
        cond = (az <= pz) != (bz <= pz)                     # чётность пересечений луча вправо
        xcross = ax + (pz - az) * ex / np.where(np.abs(ez) < 1e-12, 1e-12, ez)
        inside ^= cond & (px < xcross)
    d = np.sqrt(d2)
    return np.where(inside, -d, d)


def carved(profile_xz: Sequence[Sequence[float]], width_x: Sequence[float], width_half: Sequence[float],
           r: float = 1.5, y0: float = 0.0) -> Prim:
    """Тело «вырезанием силуэтов», как скульптор по чертежу: профиль сбоку (многоугольник в x, z) ∩ ширина
    сверху (полуширина по Y как функция x), рёбра скруглены радиусом r.

    Для морды, головы, лап с плоскими гранями — где капсулы и эллипсоиды дают «дельфина»
    (пудель v3: морда «как будто не поменялась»). Профиль обводить по самому резкому кадру сбоку
    (sharp_frames --crop), ширину — по кадру сверху/спереди.
    """
    poly = np.asarray(profile_xz, float)
    wx = np.asarray(width_x, float)
    ww = np.asarray(width_half, float)

    def f(X, Y, Z):
        dp = polygon_sdf_2d(X, Z, poly) + r
        dw = np.abs(Y - y0) - np.interp(X, wx, ww) + r
        out = np.sqrt(np.maximum(dp, 0) ** 2 + np.maximum(dw, 0) ** 2) + np.minimum(np.maximum(dp, dw), 0)
        return out - r

    wmax = float(ww.max())
    lo = np.array([poly[:, 0].min(), y0 - wmax, poly[:, 1].min()])
    hi = np.array([poly[:, 0].max(), y0 + wmax, poly[:, 1].max()])
    return f, lo, hi


# ---------------------------------------------------------------- шерсть: ленты, клубок, узел (пудель v6–v7)
def band(a, b, r1: float, r2: float, nrm, flat: float) -> Prim:
    """Лента-прядь: капсула a–b, сплющенная вдоль нормали поверхности nrm (толщина = flat · ширина).

    Шерсть скульптуры — широкие плоские пряди с глубокими бороздами, а не круглые трубки (трубки дают
    «верёвки» и «радугу», пудель v5). capsule(ry) сплющивает только по Y — для лент на любой стороне не годится.
    """
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    n = np.asarray(nrm, float)
    n = n / np.linalg.norm(n)
    s = 1.0 / flat - 1.0
    ba = b - a
    ba = ba + s * float(ba @ n) * n
    l2 = max(float(ba @ ba), 1e-12)

    def f(X, Y, Z):
        px, py, pz = X - a[0], Y - a[1], Z - a[2]
        pn = (px * n[0] + py * n[1] + pz * n[2]) * s
        px, py, pz = px + pn * n[0], py + pn * n[1], pz + pn * n[2]
        t = np.clip((px * ba[0] + py * ba[1] + pz * ba[2]) / l2, 0, 1)
        dx, dy, dz = px - ba[0] * t, py - ba[1] * t, pz - ba[2] * t
        return (np.sqrt(dx * dx + dy * dy + dz * dz) - (r1 + (r2 - r1) * t)) * flat

    m = max(r1, r2)
    return f, np.minimum(a, b) - m, np.maximum(a, b) + m


def band_path(F: Field, pts, nrms, widths, flat: float, k: float = 0.2) -> None:
    """Лента по точкам: в каждой точке своя нормаль поверхности и полуширина."""
    for j in range(len(pts) - 1):
        F.add(band(pts[j], pts[j + 1], widths[j], widths[j + 1], np.asarray(nrms[j]) + nrms[j + 1], flat), k)


def cut_groove(F: Field, pts, nrms, r: float = 0.6, below: float = 0.35, k: float = 0.15) -> None:
    """Борозда между прядями: трубка радиуса r, дно на below мм ниже точек pts (они лежат на основе).
    Три ступени наружу — борозда всегда выходит на поверхность: иначе под широкой лентой остаётся пустота."""
    for j in range(len(pts) - 1):
        for lift in (0.0, 1.1, 2.2):
            a = np.asarray(pts[j]) + np.asarray(nrms[j]) * (r - below + lift)
            b = np.asarray(pts[j + 1]) + np.asarray(nrms[j + 1]) * (r - below + lift)
            F.sub(capsule(a, b, r, r), k)


def yarn_ball(F: Field, c, axis, L: float, W: float, H: float, n_bands: int, seed: int, pole_tilt: float = 55.0,
              twist: float = 0.7, prot: float = 1.5, flat: float = 0.6, gap: float = 0.8) -> None:
    """Помпон-«клубок пряжи» (хвост пуделя): ядро + n_bands широких плоских лент-меридианов с подкруткой.

    Между лентами щель (gap — доля шага, занятая лентой) и борозда до ядра глубиной prot (≥ 1,5 мм — фактура
    видна на чёрном пластике). Ось полюсов наклонена к оси помпона на pole_tilt°, полюса прикрыты «узлом» из
    двух коротких поперечных лент. Ленты шириной с шаг сливаются в гладкую «тыкву» (пудель v6, первые пробы).
    """
    rng = np.random.default_rng(seed)
    c = np.asarray(c, float)
    u, e1, e2 = frame(axis)
    radii = np.array([L, W, H])
    R = np.stack([u, e1, e2])

    def surf(s):
        p = c + (s * radii) @ R
        nl = (s / radii) @ R
        return p, nl / np.linalg.norm(nl)

    F.add(ellipsoid(c, (L - prot, W - prot, H - prot), axis), 0.5)
    phi = rng.uniform(0, 2 * math.pi)
    tl = math.radians(pole_tilt)
    q = np.array([math.cos(tl), math.sin(tl) * math.cos(phi), math.sin(tl) * math.sin(phi)])
    a0 = np.cross(q, [0.3, 0.5, 0.8])
    a0 /= np.linalg.norm(a0)
    b0 = np.cross(q, a0)
    w0 = gap * math.pi * float(np.mean(radii)) / n_bands
    lat = np.linspace(-1.35, 1.35, 15)

    def meridian(ph, shrink=1.0):
        pts, nrms = [], []
        for th in lat * shrink:
            ang = ph + twist * th
            p, nl = surf(math.sin(th) * q + math.cos(th) * (math.cos(ang) * a0 + math.sin(ang) * b0))
            pts.append(p)
            nrms.append(nl)
        return pts, nrms

    for i in range(n_bands):
        pts, nrms = meridian(2 * math.pi * i / n_bands + rng.uniform(-0.08, 0.08))
        wd = [max(0.9, w0 * math.cos(th) ** 0.8) for th in lat]
        band_path(F, [p - nl * (wd[j] * flat) for j, (p, nl) in enumerate(zip(pts, nrms))], nrms, wd, flat)
    for i in range(n_bands):
        pts, nrms = meridian(2 * math.pi * (i + 0.5) / n_bands, shrink=0.93)
        cut_groove(F, [p - nl * prot for p, nl in zip(pts, nrms)], nrms, r=0.75, below=0.1, k=0.25)
    for sgn in (-1, 1):
        for da in (0.3, 0.3 + math.pi / 2):
            d = a0 * math.cos(da) + b0 * math.sin(da)
            pts, nrms = [], []
            for t in np.linspace(-0.6, 0.6, 7):
                p, nl = surf(math.cos(t) * sgn * q + math.sin(t) * d)
                pts.append(p - nl * (0.75 * w0 * flat - 0.25))
                nrms.append(nl)
            band_path(F, pts, nrms, [0.75 * w0] * len(pts), flat)


def knot_ball(F: Field, c, axis, L: float, W: float, H: float, n_loops: int, seed: int, roll: float = 0.42,
              tilt=(22.0, 38.0), k: float = 0.2) -> None:
    """Помпон-«узел» на лапе (пудель, кадр 324): толстые валики-петли вокруг лапы, каждая наклонена
    по-своему (знак чередуется) и перекрещивается с соседней — контур бугристый, щели между валиками глубокие.

    roll — радиус валика в долях min(W, H). Толще 0,5 или k > 0,3 — валики сливаются и фактура пропадает.
    """
    rng = np.random.default_rng(seed)
    c = np.asarray(c, float)
    u, e1, e2 = frame(axis)
    rr = roll * min(W, H)
    F.add(ellipsoid(c, (L * 0.7, W * 0.62, H * 0.62), axis), 0.6)
    for i, a in enumerate(np.linspace(-0.55, 0.55, n_loops)):
        sh = math.sqrt(max(1 - a * a, 0.2))
        ring_w, ring_h = W * sh - rr, H * sh - rr
        tl = math.radians(rng.uniform(*tilt)) * (1 if i % 2 else -1)
        ph = rng.uniform(0, 2 * math.pi)
        d = math.cos(ph) * e1 + math.sin(ph) * e2
        n = u * math.cos(tl) + np.cross(d, u) * math.sin(tl)
        b2 = np.cross(n, d)
        cen = c + u * a * L * 0.85
        k_ph = rng.uniform(0, 2 * math.pi)
        pts = []
        for t in np.linspace(0, 2 * math.pi, 25):
            v = math.cos(t) * d + math.sin(t) * b2
            sc = 1.0 / math.sqrt(((v @ e1) / ring_w) ** 2 + ((v @ e2) / ring_h) ** 2 + 1e-9)
            pts.append((cen + v * min(sc, max(ring_w, ring_h)), rr * (0.95 + 0.12 * math.sin(2 * t + k_ph))))
        for (p0, r0), (p1, r1) in zip(pts[:-1], pts[1:]):
            F.add(capsule(p0, p1, r0, r1), k)
