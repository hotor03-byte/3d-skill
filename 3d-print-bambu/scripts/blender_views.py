"""Лист видов модели, отрисованный Blender (без окна): глина-matcap + затенение впадин — мелкие детали
(зубы, веки, пряди) видны лучше, чем на снимке render_ref/views_sheet.

  python blender_run.py blender_views.py модель.stl лист.png [--azims=-90,-45,0,90,180] [--elev 10] [--size 512]
      [--box x0,x1,y0,y1,z0,z1]

--box — камера на эту область (голова, лапа) крупно; грани вне коробки остаются, но вне кадра.
Камера ортогональная; азимут как у render_ref (−90 — спереди, со стороны −Y). Лист ≤ 1568 px по длинной
стороне — больше Claude ужмёт (reference/vision.md). Отрисовка — blender_kit.snap.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # запуск и без blender_run.py
import blender_kit as bk  # noqa: E402


def parse():
    ap = argparse.ArgumentParser()
    ap.add_argument('stl')
    ap.add_argument('out')
    ap.add_argument('--azims', default='-90,-45,0,90,180')
    ap.add_argument('--elev', type=float, default=10)
    ap.add_argument('--size', type=int, default=512)
    ap.add_argument('--box')
    return ap.parse_args(bk.args())


def main():
    a = parse()
    body = bk.load(a.stl)
    box = tuple(map(float, a.box.split(','))) if a.box else None
    path = bk.snap(a.out, [body], azims=[float(v) for v in a.azims.split(',')], elev=a.elev, size=a.size, box=box)
    print(f'BV {path}')


main()
