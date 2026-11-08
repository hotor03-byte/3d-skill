"""Вклейка куска нейросетевой сетки в SDF-модель: гибрид «размеры процедурные, фактура из нейросети».

Зачем: процедурная шерсть (капсулы со сглаживанием) выходит «сосисками» без фактуры, а image-to-3D по одному
мутному кадру даёт живые пряди, но мягкий рельеф, другие пропорции и выдуманную обратную сторону. Проверено на
вешалке «Пудель» v7 (08.11.2026, оценка 9,5/10): кок и уши из Hunyuan3D-2, остальное — sdf_kit.
Образец использования — Documents/3D/Вешалка/src/nn_hair.py.

Порядок:
    mesh = place_xz(trimesh.load(path), src_pts, dst_pts, grow=1.0)   # по 2 точкам САМОЙ детали, не морды
    d, lo = sdf_grid(mesh, pitch=0.2)                                  # знак по вокселям, величина — KD-дерево
    d = sharpen(d, 0.2, sigma_mm=0.9, amount=3.0) + 1.0                # рельеф ×(1+amount), ужатие на grow
    sample = grid_sampler(d, lo, 0.2)                                  # f(X, Y, Z) для Field.add
    F.add((lambda X, Y, Z: smooth_max(sample(X, Y, Z), mask(X, Z), 1.2), lo, hi), k=0.8)

Уроки (пудель v7): совмещать по точкам самой вклеиваемой детали (у сети морда короче — кок уезжал вперёд и
срезался маской); сеть «раздувает» контур на 1–1,5 мм — ужимать (grow) и проверять наложением контура на кадр;
одни воксели дают «ступеньки», а простая нерезкая маска раздувает шум (рваные края) — точное расстояние у
поверхности и усиление полосой частот; край маски скруглять (smooth_max), иначе полка со стенкой.
Зависимости: numpy, scipy, trimesh, scikit-image (маска).
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np
import trimesh
from scipy import ndimage


def similarity_2d(src: Sequence[Sequence[float]], dst: Sequence[Sequence[float]]):
    """Подобие плоскости (масштаб, поворот, сдвиг) по двум парам точек: src[i] -> dst[i].
    Возвращает (масштаб, угол в радианах, функция (x, z) -> (x', z') для массивов)."""
    (a0, a1), (b0, b1) = np.asarray(src, float), np.asarray(dst, float)
    q = complex(*(b1 - b0)) / complex(*(a1 - a0))
    s, ang = abs(q), math.atan2(q.imag, q.real)
    ca, sa = math.cos(ang), math.sin(ang)

    def apply(x, z):
        dx, dz = np.asarray(x) - a0[0], np.asarray(z) - a0[1]
        return b0[0] + s * (ca * dx - sa * dz), b0[1] + s * (sa * dx + ca * dz)

    return s, ang, apply


def place_xz(mesh: trimesh.Trimesh, src: Sequence[Sequence[float]], dst: Sequence[Sequence[float]],
             grow: float = 0.0, outward: Sequence[Sequence[float]] | None = None) -> trimesh.Trimesh:
    """Сетка -> модель: подобие в плоскости XZ по двум парам точек, Y тем же масштабом, середина Y на 0.

    grow — на сколько мм сетку потом ужмут (sharpen(...) + grow): целевые точки сдвигаются наружу на grow
    по направлениям outward (единичные векторы XZ для каждой точки), чтобы после ужатия крайние точки легли
    на место."""
    dst = np.asarray(dst, float).copy()
    if grow and outward is not None:
        dst += grow * np.asarray(outward, float)
    s, _, apply = similarity_2d(src, dst)
    v = mesh.vertices
    x, z = apply(v[:, 0], v[:, 2])
    y = s * (v[:, 1] - (v[:, 1].min() + v[:, 1].max()) / 2)
    return trimesh.Trimesh(np.column_stack([x, y, z]), mesh.faces.copy(), process=False)


def sdf_grid(mesh: trimesh.Trimesh, pitch: float, pad: float = 3.0, band: float = 2.5,
             samples: int = 1_500_000) -> tuple[np.ndarray, np.ndarray]:
    """Поле расстояний замкнутой сетки на решётке (мм) и её угол lo.

    Знак — из заполненной вокселизации, величина у поверхности (|d| < band) — точная, до плотных точек
    поверхности (KD-дерево); дальше — EDT. Одни воксели дают «ступеньки» (пудель v7, первая проба)."""
    from scipy.spatial import cKDTree

    lo = mesh.bounds[0] - pad
    n = np.ceil((mesh.bounds[1] + pad - lo) / pitch).astype(int) + 1
    vox = mesh.voxelized(pitch).fill()
    occ = np.zeros(n, bool)
    idx = np.round((vox.points - lo) / pitch).astype(int)
    ok = np.all((idx >= 0) & (idx < n), axis=1)
    occ[tuple(idx[ok].T)] = True
    occ = ndimage.binary_closing(occ, iterations=1)
    d = (ndimage.distance_transform_edt(~occ) - ndimage.distance_transform_edt(occ)) * pitch
    near = np.abs(d) < band
    pts = lo + np.argwhere(near) * pitch
    surf, _ = trimesh.sample.sample_surface_even(mesh, samples)
    dist, _ = cKDTree(surf).query(pts, workers=-1)
    d[near] = np.where(d[near] < 0, -1.0, 1.0) * dist
    return ndimage.gaussian_filter(d, 0.6), lo


def sharpen(d: np.ndarray, pitch: float, sigma_mm: float = 0.9, amount: float = 3.0,
            fine_mm: float = 0.3) -> np.ndarray:
    """Усиление рельефа полосой частот: борозды глубже, гребни выше, шум мельче fine_mm не раздувается.
    Простая нерезкая маска d + a·(d − blur) усиливала и шум — края прядей выходили рваными (пудель v7)."""
    fine = ndimage.gaussian_filter(d, fine_mm / pitch)
    return fine + amount * (fine - ndimage.gaussian_filter(d, sigma_mm / pitch))


def smooth_max(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Плавное пересечение (polynomial smooth max, Inigo Quilez): кромка скруглена радиусом ~k."""
    h = np.clip(0.5 - 0.5 * (b - a) / k, 0.0, 1.0)
    return b + (a - b) * h + k * h * (1.0 - h)


def grid_sampler(d: np.ndarray, lo: np.ndarray, pitch: float) -> Callable:
    """f(X, Y, Z) -> значение решётки d (трилинейно), за краем — ближайшее."""
    def f(X, Y, Z):
        c = np.stack([(np.asarray(X) - lo[0]) / pitch, (np.asarray(Y) - lo[1]) / pitch,
                      (np.asarray(Z) - lo[2]) / pitch])
        shape = np.shape(X)
        return ndimage.map_coordinates(d, c.reshape(3, -1), order=1, mode="nearest").reshape(shape)

    return f


def polygon_mask_px(poly_px: Sequence[Sequence[float]], size: tuple[int, int]) -> np.ndarray:
    """Знаковое расстояние до многоугольника в пикселях кадра (растр size = (высота, ширина)), < 0 внутри.
    Читать: ndimage.map_coordinates(mask, [py, px])."""
    from skimage.draw import polygon as fill_polygon

    img = np.zeros(size, bool)
    poly = np.asarray(poly_px, float)
    rr, cc = fill_polygon(poly[:, 1], poly[:, 0], img.shape)
    img[rr, cc] = True
    return ndimage.distance_transform_edt(~img) - ndimage.distance_transform_edt(img)
