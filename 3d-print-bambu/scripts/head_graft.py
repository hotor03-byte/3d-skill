"""Пересадка головы: детальная голова (сгенерирована по крупному кадру) ставится на тело фигурки.

Зачем: image-to-3D видит всю фигурку в ~512 px, лицо получает ~60 px и выходит размытым. Голова,
сгенерированная по кадру, где лицо занимает весь вход, детальнее; её совмещаем с головой тела.

Шаги:
  1. Область головы тела — коробка BOX (x0,x1,y0,y1,z0,z1); точки поверхности тела в ней — цель.
  2. Начальное совмещение: масштаб по размаху, центры масс, перебор поворотов вокруг Z (--turns).
  3. ICP с масштабом и обрезкой выбросов (KEEP ближайших пар), лучший поворот — по средней ошибке.
  4. Тело минус коробка + новая голова в коробке, расширенной вниз на OVERLAP мм (manifold3d).

Запуск:
  python head_graft.py --body тело.stl --head голова.stl --box x0,x1,y0,y1,z0,z1 --out итог.stl
         [--overlap 3] [--turns -40,-20,0,20,40] [--keep 0.8] [--report tmp/graft.json]
"""
import argparse, json
import numpy as np
import trimesh
import manifold3d as mf
from scipy.spatial import cKDTree


def to_m(t):
    return mf.Manifold(mf.Mesh(vert_properties=np.asarray(t.vertices, np.float32),
                               tri_verts=np.asarray(t.faces, np.uint32)))


def to_t(m):
    g = m.to_mesh()
    r = trimesh.Trimesh(g.vert_properties[:, :3], g.tri_verts)
    r.merge_vertices()
    return r


def in_box(p, b):
    return ((p[:, 0] >= b[0]) & (p[:, 0] <= b[1]) & (p[:, 1] >= b[2]) & (p[:, 1] <= b[3])
            & (p[:, 2] >= b[4]) & (p[:, 2] <= b[5]))


def rot_z(deg):
    a = np.radians(deg)
    R = np.eye(4)
    R[:2, :2] = [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
    return R


def similarity(src, dst):
    """Подобие (масштаб, поворот, сдвиг) src→dst по Умеяме."""
    ms, md = src.mean(0), dst.mean(0)
    a, b = src - ms, dst - md
    U, S, Vt = np.linalg.svd(b.T @ a / len(a))
    D = np.eye(3)
    if np.linalg.det(U @ Vt) < 0:
        D[2, 2] = -1
    R = U @ D @ Vt
    s = np.trace(np.diag(S) @ D) / (a ** 2).sum(1).mean()
    T = np.eye(4)
    T[:3, :3] = s * R
    T[:3, 3] = md - s * R @ ms
    return T


def icp(src, dst, T0, keep, iters=60):
    tree = cKDTree(dst)
    T = T0.copy()
    err = np.inf
    for _ in range(iters):
        p = src @ T[:3, :3].T + T[:3, 3]
        d, i = tree.query(p)
        k = d <= np.quantile(d, keep)
        dT = similarity(p[k], dst[i[k]])
        T = dT @ T
        e = d[k].mean()
        if abs(err - e) < 1e-4:
            break
        err = e
    p = src @ T[:3, :3].T + T[:3, 3]
    d, _ = tree.query(p)
    return T, float(d[d <= np.quantile(d, keep)].mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--body', required=True)
    ap.add_argument('--head', required=True)
    ap.add_argument('--box', required=True, help='x0,x1,y0,y1,z0,z1 — область головы на теле, мм')
    ap.add_argument('--out', required=True)
    ap.add_argument('--overlap', type=float, default=3.0)
    ap.add_argument('--turns', default='-60,-40,-20,0,20,40,60')
    ap.add_argument('--keep', type=float, default=0.8)
    ap.add_argument('--head-zmin', type=float, help='отрезать у головы всё ниже этой высоты (плечи), мм в её осях')
    ap.add_argument('--shift', default='0,0,0',
                    help='поправка после совмещения x,y,z мм: ICP тянется к волосам, подбородок ставить по сечению')
    ap.add_argument('--report')
    a = ap.parse_args()
    box = np.array([float(v) for v in a.box.split(',')])

    body, head = trimesh.load(a.body), trimesh.load(a.head)
    if a.head_zmin is not None:
        head = to_t(to_m(head).trim_by_plane([0, 0, 1], a.head_zmin))
        print(f'голова без плеч: {head.bounds.round(1).tolist()}')
    bp, _ = trimesh.sample.sample_surface_even(body, 60000, seed=1)
    dst = bp[in_box(bp, box)]
    src, _ = trimesh.sample.sample_surface_even(head, 30000, seed=2)
    print(f'точек цели {len(dst)}, головы {len(src)}')

    # масштаб: высота области головы на теле / высота сгенерированной головы над шеей — грубо по размаху
    s0 = np.ptp(dst, 0).max() / np.ptp(src, 0).max()
    best = None
    for t in [float(v) for v in a.turns.split(',')]:
        T0 = np.eye(4)
        T0[:3, :3] = s0 * rot_z(t)[:3, :3]
        T0[:3, 3] = dst.mean(0) - T0[:3, :3] @ src.mean(0)
        T, e = icp(src, dst, T0, a.keep)
        print(f'  поворот {t:+5.0f}°: ошибка {e:.3f} мм, масштаб {np.cbrt(abs(np.linalg.det(T[:3, :3]))):.3f}')
        if best is None or e < best[1]:
            best = (T, e, t)
    T, e, t = best
    print(f'лучший поворот {t:+.0f}°, средняя ошибка {e:.3f} мм')

    T[:3, 3] += [float(v) for v in a.shift.split(',')]
    h = head.copy()
    h.apply_transform(T)
    if h.volume < 0:
        h.invert()
    x0, x1, y0, y1, z0, z1 = box
    cut = mf.Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])
    grow = mf.Manifold.cube([x1 - x0, y1 - y0, z1 - z0 + a.overlap]).translate([x0, y0, z0 - a.overlap])
    B = to_m(body) - cut
    H = to_m(h) ^ grow
    U = B + H
    r = to_t(U)
    print(f'итог: замкнута {r.is_watertight}, объём {body.volume/1000:.2f} → {r.volume/1000:.2f} см³, '
          f'кусков {len(r.split(only_watertight=False))}')
    r.export(a.out)
    if a.report:
        json.dump({'turn': t, 'err_mm': e, 'T': T.tolist()}, open(a.report, 'w'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
