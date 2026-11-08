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

    def sub(self, prim: Prim) -> None:
        f, bmin, bmax = prim
        sl, X, Y, Z = self._region(bmin - 1, bmax + 1)
        if X.size:
            self.d[sl] = np.maximum(self.d[sl], -np.nan_to_num(f(X, Y, Z), nan=FAR).astype(np.float32))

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
        parts = [c for c in m.split(only_watertight=False) if abs(c.volume) > min_volume]
        if len(parts) != 1:
            raise RuntimeError(f"сетка из {len(parts)} кусков, центры: "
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
                 depth: float = 0.45, samples: int = 4) -> None:
    """Бороздка по наружной поверхности вдоль ломаной xz (мм): рот, волны уха, складки, пальцы.

    Поверхность берётся в каждой точке (samples точек на отрезок); центр трубки радиуса r — на r - depth
    НАД поверхностью, так что вырез ровно depth в глубину и ~2·sqrt(2·r·depth - depth²) в ширину;
    при r >= 0,6 и depth >= 0,4 бороздка печатается соплом 0,4.
    """
    dense = []
    for (x0, z0), (x1, z1) in zip(xz[:-1], xz[1:]):
        for t in np.linspace(0, 1, samples, endpoint=False):
            dense.append((x0 + (x1 - x0) * t, z0 + (z1 - z0) * t))
    dense.append(tuple(xz[-1]))
    pts = [np.array([x, side * (abs(surface_y(F, x, z, side)) + (r - depth)), z]) for x, z in dense]
    for p0, p1 in zip(pts[:-1], pts[1:]):
        F.sub(capsule(p0, p1, r, r))
