"""Лист видов модели для проверки глазами: свет + карта нормалей, весь предмет или крупно область.

Зачем (reference/vision.md): визуальная модель судит о 3D лучше по 4–9 видам на одном листе и по карте
нормалей рядом с обычным снимком (рельеф без влияния света, GPTEval3D); мелкую деталь — по вырезке,
увеличенной на весь кадр (ViCrop). Лист держать ≤ 1568 px по длинной стороне — больше всё равно ужмётся.

  python views_sheet.py модель.stl --out tmp/виды.png [--azims=-90,-45,0,90,180]  (со знаком «=», иначе минус читается как ключ) [--elev 10]
         [--box x0,x1,y0,y1,z0,z1] [--ref картинка.png] [--size 300] [--faces 150000] [--title "…"]

--box — показать только грани внутри коробки (голова, лапа), камера подгоняется под неё.
--ref — картинка-референс первой ячейкой каждого ряда.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_ref import LIGHT, Camera, _outline, _raster_triangle  # noqa: E402

MAX_SIDE = 1568            # длинная сторона, до которой Claude ужимает картинку (стандартный уровень)
LABEL_H = 22


def label_font(size: int = 15):
    """Шрифт с кириллицей: встроенный шрифт PIL рисует русские буквы квадратами."""
    for name in ('arial.ttf', 'DejaVuSans.ttf', 'LiberationSans-Regular.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def crop_box(mesh: trimesh.Trimesh, box: list[float]) -> trimesh.Trimesh:
    """Грани, чей центр внутри коробки x0,x1,y0,y1,z0,z1."""
    c = mesh.triangles_center
    x0, x1, y0, y1, z0, z1 = box
    keep = ((c[:, 0] >= x0) & (c[:, 0] <= x1) & (c[:, 1] >= y0) & (c[:, 1] <= y1)
            & (c[:, 2] >= z0) & (c[:, 2] <= z1))
    if not keep.any():
        raise SystemExit(f'в коробке {box} нет граней')
    return mesh.submesh([np.where(keep)[0]], append=True)


def render_view(mesh: trimesh.Trimesh, elev: float, azim: float, size: int, mode: str,
                span: float | None = None) -> np.ndarray:
    """mode 'light' — серый с освещением; 'normals' — нормали в осях камеры как цвет (RGB = вправо/вверх/к нам)."""
    cam = Camera(mesh.vertices, elev, azim, size, size, 8)
    if span is not None:
        cam.span = span
    zbuf = np.full((size, size), -np.inf)
    img = np.ones((size, size, 3))
    n = mesh.face_normals
    n = np.where((n @ cam.eye < 0)[:, None], -n, n)
    if mode == 'normals':
        cn = np.stack([n @ cam.right, n @ cam.up, n @ cam.eye], axis=1)
        colors = 0.5 + 0.5 * cn
    else:
        colors = np.repeat((0.35 + 0.6 * np.clip(n @ LIGHT, 0, 1))[:, None], 3, axis=1) * [0.95, 0.75, 0.6]
    screen = cam.project(mesh.vertices)
    for f, col in zip(mesh.faces, colors):
        _raster_triangle(screen[f], col, zbuf, img)
    return _outline(img, zbuf) if mode == 'light' else img


def to_pil(a: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))


def build_sheet(mesh, azims, elev, size, ref, title) -> Image.Image:
    rows = []
    span = max((Camera(mesh.vertices, elev, a, size, size, 8).span for a in azims), default=1.0)
    for mode, name in (('light', 'свет'), ('normals', 'нормали')):
        cells = []
        if ref is not None:
            r = ref.copy()
            r.thumbnail((size, size))
            cells.append(('картинка', r))
        cells += [(f'{name} {a:+.0f}°', to_pil(render_view(mesh, elev, a, size, mode, span))) for a in azims]
        rows.append(cells)
    cols = len(rows[0])
    sheet = Image.new('RGB', (cols * size, LABEL_H + 2 * (size + LABEL_H)), 'white')
    d = ImageDraw.Draw(sheet)
    font = label_font()
    d.text((6, 3), title, fill='black', font=font)
    for ri, cells in enumerate(rows):
        y = LABEL_H + ri * (size + LABEL_H)
        for ci, (label, im) in enumerate(cells):
            sheet.paste(im, (ci * size, y + LABEL_H))
            d.text((ci * size + 4, y + 3), label, fill=(170, 0, 0), font=font)
    if max(sheet.size) > MAX_SIDE:
        print(f'внимание: лист {sheet.size[0]}×{sheet.size[1]} больше {MAX_SIDE} px — Claude увидит его ужатым; '
              f'меньше видов или --size')
    return sheet


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('stl')
    ap.add_argument('--out', required=True)
    ap.add_argument('--azims', default='-90,-45,0,90,180')
    ap.add_argument('--elev', type=float, default=10)
    ap.add_argument('--box')
    ap.add_argument('--ref')
    ap.add_argument('--size', type=int, default=300)
    ap.add_argument('--faces', type=int, default=150000, help='упростить до стольких граней (скорость)')
    ap.add_argument('--title', default='')
    a = ap.parse_args(argv)
    mesh = trimesh.load(a.stl, force='mesh')
    if a.box:
        mesh = crop_box(mesh, [float(v) for v in a.box.split(',')])
    if len(mesh.faces) > a.faces:
        try:
            mesh = mesh.simplify_quadric_decimation(face_count=a.faces)
        except Exception as e:  # нет fast_simplification — рисуем как есть, только медленнее
            print(f'упрощение пропущено: {e}')
    ref = Image.open(a.ref).convert('RGB') if a.ref else None
    azims = [float(v) for v in a.azims.split(',')]
    sheet = build_sheet(mesh, azims, a.elev, a.size, ref, a.title or Path(a.stl).name)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(a.out)
    print(f'{a.out}: {sheet.size[0]}×{sheet.size[1]} px, граней {len(mesh.faces)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
