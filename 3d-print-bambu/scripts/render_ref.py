"""Референс сборки PNG: слева «В сборе» с габаритами, справа «Разнесено» с подписями деталей.

Запуск (нужны numpy, trimesh, matplotlib — через uv, см. SKILL.md):
    python -I render_ref.py a.stl b.stl --out tmp/ref.png [--title "Ящик"] [--explode 1.0]
    python -I render_ref.py --spec ref.json

STL берутся в координатах сборки (общее начало координат). «Разнесено» без указаний — каждая деталь
отодвигается от центра сборки по направлению на свой центр (--explode — во сколько раз дальше; 0 — без).
Точно — файлом --spec:
    {"title": "ПОЧТА", "out": "tmp/ref.png", "elev": 24, "azim": -58,
     "parts": [{"stl": "STL/корпус.stl", "label": "корпус", "color": "#f08a5d", "explode": [0, 0, 0]},
               {"stl": "STL/крышка.stl", "label": "крышка", "rotate": [180, 0, 0], "move": [0, 0, 32],
                "explode": [0, 0, 60]}]}
Пути в --spec — относительно самого файла spec. explode — сдвиг в мм.
STL обычно лежат так, как печатать (крышка бортиком вверх), а не как в сборке. rotate — повороты в градусах
вокруг X, Y, Z (по очереди) относительно центра габарита детали, затем move — сдвиг в мм: так деталь ставится
на место в сборке. Проверить «В сборе»: детали не проваливаются друг в друга, габарит сборки верный.

Рендер — свой z-buffer (каждый пиксель берёт ближайшую грань): matplotlib-3D сортирует треугольники
целиком, и детали просвечивают друг через друга.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import trimesh  # noqa: E402
from matplotlib.colors import to_rgb  # noqa: E402

BG = np.array([1.0, 1.0, 1.0])
LIGHT = np.array([0.35, -0.55, 0.76]) / np.linalg.norm([0.35, -0.55, 0.76])
PALETTE = ["#f08a5d", "#5aa9e6", "#7bc67b", "#c39bd3", "#f6c85f", "#6fc2c0", "#e57a8f", "#a0a0a0"]
OUTLINE_PX = 2.5           # скачок глубины между соседними пикселями (в пикселях глубины), считаем краем
OUTLINE_DARKEN = 0.45
EXPLODE_SHARE = 0.35       # базовый разнос: доля наибольшего габарита сборки на единицу --explode


@dataclass
class PartView:
    mesh: trimesh.Trimesh
    label: str
    color: tuple[float, float, float]
    explode: np.ndarray


def camera_axes(elev_deg: float, azim_deg: float):
    """Оси экрана (вправо, вверх) и направление на камеру — как view_init у matplotlib."""
    el, az = np.radians(elev_deg), np.radians(azim_deg)
    eye = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    right = np.array([-np.sin(az), np.cos(az), 0.0])
    return right, np.cross(eye, right), eye


class Camera:
    """Ортогональная проекция всех вершин в картинку width×height с полями margin."""

    def __init__(self, verts: np.ndarray, elev: float, azim: float, width: int, height: int, margin: int):
        self.right, self.up, self.eye = camera_axes(elev, azim)
        xs, ys = verts @ self.right, verts @ self.up
        self.span = max((xs.max() - xs.min()) / (width - 2 * margin),
                        (ys.max() - ys.min()) / (height - 2 * margin)) or 1.0
        self.cx, self.cy = (xs.max() + xs.min()) / 2, (ys.max() + ys.min()) / 2
        self.w, self.h = width, height

    def project(self, pts: np.ndarray) -> np.ndarray:
        """Точки → (px, py, глубина в пикселях); больше глубина — ближе к камере."""
        px = (pts @ self.right - self.cx) / self.span + self.w / 2
        py = self.h / 2 - (pts @ self.up - self.cy) / self.span
        return np.stack([px, py, (pts @ self.eye) / self.span], axis=1)


def _raster_triangle(tri: np.ndarray, color: np.ndarray, zbuf: np.ndarray, img: np.ndarray) -> None:
    (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = tri
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if abs(area) < 1e-9:
        return
    h, w = zbuf.shape
    xmin, xmax = max(int(np.floor(min(x0, x1, x2))), 0), min(int(np.ceil(max(x0, x1, x2))), w - 1)
    ymin, ymax = max(int(np.floor(min(y0, y1, y2))), 0), min(int(np.ceil(max(y0, y1, y2))), h - 1)
    if xmin > xmax or ymin > ymax:
        return
    gx, gy = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
    w0 = ((x1 - gx) * (y2 - gy) - (x2 - gx) * (y1 - gy)) / area
    w1 = ((x2 - gx) * (y0 - gy) - (x0 - gx) * (y2 - gy)) / area
    w2 = 1.0 - w0 - w1
    inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
    if not inside.any():
        return
    z = w0 * z0 + w1 * z1 + w2 * z2
    sub = zbuf[ymin:ymax + 1, xmin:xmax + 1]
    closer = inside & (z > sub)
    sub[closer] = z[closer]
    img[ymin:ymax + 1, xmin:xmax + 1][closer] = color


def render(meshes: list[trimesh.Trimesh], colors, cam: Camera) -> np.ndarray:
    """Картинка H×W×3 (0..1) с плоским освещением и тёмным контуром."""
    zbuf = np.full((cam.h, cam.w), -np.inf)
    img = np.tile(BG, (cam.h, cam.w, 1))
    for mesh, color in zip(meshes, colors):
        normals = mesh.face_normals
        facing = normals @ cam.eye
        normals = np.where((facing < 0)[:, None], -normals, normals)
        shade = 0.42 + 0.58 * np.clip(normals @ LIGHT, 0, 1)
        screen = cam.project(mesh.vertices)
        base = np.asarray(color)
        for f, s in zip(mesh.faces, shade):
            _raster_triangle(screen[f], base * s, zbuf, img)
    return _outline(img, zbuf)


def _outline(img: np.ndarray, zbuf: np.ndarray) -> np.ndarray:
    """Затемнить края: граница деталь/фон или скачок глубины больше порога."""
    filled = np.isfinite(zbuf)
    z = np.where(filled, zbuf, -1e9)
    edge = np.zeros_like(filled)
    for dy, dx in ((0, 1), (1, 0)):
        a, b = z[: z.shape[0] - dy, : z.shape[1] - dx], z[dy:, dx:]
        jump = np.abs(a - b) > OUTLINE_PX
        edge[: z.shape[0] - dy, : z.shape[1] - dx] |= jump & (a > b)
        edge[dy:, dx:] |= jump & (b > a)
    out = img.copy()
    out[edge & filled] *= OUTLINE_DARKEN
    return out


def auto_explode(meshes: list[trimesh.Trimesh], factor: float) -> list[np.ndarray]:
    """Сдвиги для «Разнесено»: ступени вверх по порядку высоты + разнос в стороны от центра.

    Нижняя (при равной высоте — самая крупная) деталь стоит; каждая следующая по высоте центра поднимается
    на ступень. Деталь, смещённая вбок от центра сборки, дополнительно уходит в свою сторону.
    """
    if factor == 0 or len(meshes) < 2:
        return [np.zeros(3) for _ in meshes]
    allv = np.vstack([m.vertices for m in meshes])
    center = (allv.min(0) + allv.max(0)) / 2
    size = allv.max(0) - allv.min(0)
    step = factor * EXPLODE_SHARE * float(size.max())
    order = sorted(range(len(meshes)), key=lambda i: (round(float(meshes[i].bounds.mean(0)[2]), 1),
                                                      -float(np.prod(meshes[i].extents))))
    out = [np.zeros(3) for _ in meshes]
    for rank, i in enumerate(order):
        d = meshes[i].bounds.mean(axis=0) - center
        d[2] = 0.0
        side = d / np.linalg.norm(d) * step * 0.5 if np.linalg.norm(d) > 0.05 * float(size.max()) else 0.0
        out[i] = np.array([0.0, 0.0, rank * step]) + side
    return out


def pose(mesh: trimesh.Trimesh, rotate=None, move=None) -> trimesh.Trimesh:
    """Повернуть вокруг центра габарита (градусы X, Y, Z по очереди) и сдвинуть — положение в сборке."""
    m = mesh.copy()
    if rotate:
        c = m.bounds.mean(axis=0)
        for axis, deg in zip(np.eye(3), rotate):
            if deg:
                m.apply_transform(trimesh.transformations.rotation_matrix(np.radians(deg), axis, c))
    if move:
        m.apply_translation(np.asarray(move, float))
    return m


def load_views(stls: list[Path], labels: list[str] | None, colors: list[str] | None,
               explode: list | None, factor: float, poses: list | None = None) -> list[PartView]:
    meshes = [trimesh.load_mesh(p, force="mesh") for p in stls]
    if poses:
        meshes = [pose(m, *ps) for m, ps in zip(meshes, poses)]
    shifts = [np.asarray(e, float) for e in explode] if explode else auto_explode(meshes, factor)
    return [PartView(m, (labels or [p.stem for p in stls])[i],
                     to_rgb((colors or [])[i] if colors and i < len(colors) and colors[i]
                            else PALETTE[i % len(PALETTE)]), shifts[i])
            for i, (m, p) in enumerate(zip(meshes, stls))]


def sheet(parts: list[PartView], title: str, out: Path, elev: float = 24, azim: float = -58,
          width: int = 900, height: int = 700) -> dict:
    """Лист из двух видов; возвращает габарит сборки и путь к PNG."""
    assembled = [p.mesh for p in parts]
    exploded = []
    for p in parts:
        m = p.mesh.copy()
        m.apply_translation(p.explode)
        exploded.append(m)
    colors = [p.color for p in parts]
    allv = np.vstack([m.vertices for m in assembled])
    ext = allv.max(0) - allv.min(0)
    panels = ((assembled, f"В сборе — {ext[0]:.0f} × {ext[1]:.0f} × {ext[2]:.0f} мм"),
              (exploded, "Разнесено"))
    cams = [Camera(np.vstack([m.vertices for m in meshes]), elev, azim, width, height, 24)
            for meshes, _ in panels]
    span = max(cam.span for cam in cams)
    for cam in cams:
        cam.span = span
    fig = plt.figure(figsize=(14, 6.5))
    for k, ((meshes, name), cam) in enumerate(zip(panels, cams)):
        ax = fig.add_subplot(1, 2, k + 1)
        ax.imshow(render(meshes, colors, cam))
        ax.set_axis_off()
        ax.set_title(name, fontsize=13)
        if k == 1 and len(parts) > 1:
            for m, p in zip(meshes, parts):
                top = m.bounds.mean(axis=0)
                top[2] = m.bounds[1][2]
                x, y, _ = cam.project(top[None, :])[0]
                ax.text(x, y - 8, p.label, ha="center", va="bottom", fontsize=10,
                        bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "0.6", "alpha": 0.85})
    if title:
        fig.suptitle(title, fontsize=16, fontweight="bold")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=100)
    plt.close(fig)
    return {"out": str(out), "size_mm": [round(float(x), 1) for x in ext], "parts": len(parts)}


def from_spec(spec_path: Path) -> dict:
    """Лист по файлу JSON (пути — относительно него)."""
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    base = spec_path.parent
    items = spec.get("parts") or []
    if not items:
        raise SystemExit("в spec нет parts")
    stls = [base / it["stl"] for it in items]
    explode = [it.get("explode", [0, 0, 0]) for it in items] if any("explode" in it for it in items) else None
    poses = [(it.get("rotate"), it.get("move")) for it in items]
    for it, (rot, mv) in zip(items, poses):
        for key, val in (("rotate", rot), ("move", mv)):
            if val is not None and not (isinstance(val, list) and len(val) == 3):
                raise SystemExit(f"spec: у детали {it['stl']} «{key}» — список из 3 чисел, например [180, 0, 0]")
    parts = load_views(stls, [it.get("label", Path(it["stl"]).stem) for it in items],
                       [it.get("color") for it in items], explode, float(spec.get("explode_factor", 1.0)),
                       poses)
    return sheet(parts, spec.get("title", ""), base / spec.get("out", "ref.png"),
                 spec.get("elev", 24), spec.get("azim", -58))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stl", nargs="*", type=Path)
    ap.add_argument("--spec", type=Path, help="JSON с деталями, подписями и сдвигами")
    ap.add_argument("--out", type=Path, default=Path("ref.png"))
    ap.add_argument("--title", default="")
    ap.add_argument("--explode", type=float, default=1.0, help="сила авто-разноса (0 — без)")
    ap.add_argument("--elev", type=float, default=24)
    ap.add_argument("--azim", type=float, default=-58)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.spec:
        res = from_spec(args.spec)
    elif args.stl:
        missing = [str(p) for p in args.stl if not p.is_file()]
        if missing:
            print(f"ошибка: нет файлов {', '.join(missing)}", file=sys.stderr)
            return 2
        res = sheet(load_views(args.stl, None, None, None, args.explode), args.title, args.out,
                    args.elev, args.azim)
    else:
        ap.error("нужны STL или --spec")
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
