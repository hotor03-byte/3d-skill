"""Утолщает тонкие места фигурки (пряди гривы и хвоста, края воротника, носки) и пересобирает сетку цельной.

Тонкое — то, что исчезает при морфологическом открытии шаром r_open (тоньше 2·r_open·pitch). Его раздуваем на
r_grow вокселей, объединяем с исходным объёмом, сглаживаем гауссом и строим поверхность marching cubes.
Шаг 0,15 мм мельче слоя печати 0,2 мм — лицо и складки сохраняются (проверено на «Трёх богатырях»);
поверхность уходит наружу примерно на полвокселя (+0,07 мм).

  python thicken_thin.py вход.stl выход.stl [--pitch 0.15] [--min-mm 1.2] [--sigma 0.8]

Не сглаживать итог Taubin/Laplace целиком: съедает плоское дно подставки (опора 3176 → 2,4 мм²).
После — image_to_mesh.py --mesh … --faces 300000 (упростить) и проверка check_fit.py.
"""
from __future__ import annotations

import argparse

import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure

PITCH_MM = 0.15        # воксель: мельче слоя 0,2 мм
MIN_MM = 1.2           # всё тоньше — утолщается до примерно этой толщины
SIGMA_VOX = 0.8        # сглаживание ступенек вокселей
MIN_THIN_VOX = 30      # меньшие кусочки «тонкого» — шум по рёбрам, не трогаем


def ball(r: int) -> np.ndarray:
    g = np.mgrid[-r:r + 1, -r:r + 1, -r:r + 1]
    return (g ** 2).sum(0) <= r * r


def thin_mask(vol: np.ndarray, r_open: int) -> np.ndarray:
    """Воксели, которые пропадают при открытии шаром r_open (тонкие места), без шума."""
    opened = ndimage.binary_dilation(ndimage.binary_erosion(vol, ball(r_open)), ball(r_open))
    thin = ndimage.binary_opening(vol & ~opened, ball(1))
    lab, n = ndimage.label(thin)
    if n == 0:
        return thin
    sizes = ndimage.sum(thin, lab, range(1, n + 1))
    return np.isin(lab, 1 + np.where(sizes >= MIN_THIN_VOX)[0])


def thicken(mesh: trimesh.Trimesh, pitch: float = PITCH_MM, min_mm: float = MIN_MM,
            sigma: float = SIGMA_VOX) -> tuple[trimesh.Trimesh, int]:
    """Сетка с утолщёнными тонкими местами (самый большой кусок) и число тонких вокселей."""
    r = max(1, int(round(min_mm / 2 / pitch)))
    vox = mesh.voxelized(pitch).fill()
    pad = 2 * r + 3
    vol = np.pad(vox.matrix, pad)
    thin = thin_mask(vol, r)
    field = ndimage.gaussian_filter((vol | ndimage.binary_dilation(thin, ball(r))).astype(np.float32), sigma)
    verts, faces, *_ = measure.marching_cubes(field, 0.5)
    verts = (verts - pad) @ vox.transform[:3, :3].T + vox.transform[:3, 3]
    out = trimesh.Trimesh(verts, faces)
    if out.volume < 0:
        out.invert()
    out = max(out.split(only_watertight=False), key=lambda p: len(p.faces))
    return out, int(thin.sum())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('src')
    ap.add_argument('out')
    ap.add_argument('--pitch', type=float, default=PITCH_MM)
    ap.add_argument('--min-mm', type=float, default=MIN_MM)
    ap.add_argument('--sigma', type=float, default=SIGMA_VOX)
    a = ap.parse_args(argv)
    m = trimesh.load(a.src, force='mesh')
    out, n_thin = thicken(m, a.pitch, a.min_mm, a.sigma)
    out.export(a.out)
    print(f'тонких вокселей {n_thin} | объём {m.volume / 1000:.2f} → {out.volume / 1000:.2f} см³ | '
          f'замкнута {out.is_watertight} | граней {len(out.faces)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
