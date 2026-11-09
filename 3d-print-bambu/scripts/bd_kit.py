"""Гладкие тела для build123d: сечения-суперэллипсы и тело по трём видам (приём из sand3d: station, loft, body).

Сечение — суперэллипс: n = 2 — эллипс, 4 — «квадрат со скруглением», 10 — почти прямоугольник; taper сужает
сторону +Y (яйцо). Три-четыре сечения в loft дают сужение, выпуклость, наклон без таблицы точек.

    import sys; sys.path.insert(0, r"<папка навыка>/scripts")
    from bd_kit import station, loft_stations, loft_body

    bottle = loft_stations(station(0, 60, 40, n=4), station(80, 66, 44, n=4), station(110, 30, 30), station(125, 24, 24))
    handle = loft_body(plan=[(0, 18), (60, 26), (120, 20)],           # вид сверху: (y, ширина)
                       top=[(0, 12), (60, 16), (120, 13)],            # вид сбоку: (y, z верха)
                       bottom=[(0, 0), (60, -2), (120, 0)], n=3)      # (y, z низа)

Тело — build123d.Solid (валидное, объём > 0); дальше обычные операции build123d (shell, fillet, вырезы).
Гладкий loft выгибается за сечения при резкой смене ширины: ваза с «пузом» 80 мм вышла 87,4 мм (ruled=True — 80,0).
Габарит после loft мерить (`bounding_box()`); нужен точный — добавить сечение рядом или ruled=True.
Зависимости: numpy, build123d.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np

COUNT = 64          # точек на сечение: меньше — грани видны на печати, больше — дольше loft


def superellipse_pts(w: float, d: float, n: float = 2.0, taper: float = 0.0, count: int = COUNT) -> np.ndarray:
    """Замкнутый контур (count, 2) против часовой стрелки, центр (0, 0), ширина w по X, глубина d по Y."""
    if w <= 0 or d <= 0:
        raise ValueError(f"ширина и глубина сечения > 0, а не w={w}, d={d}")
    if n <= 0:
        raise ValueError(f"показатель n > 0 (2 — эллипс, 4 — скруглённый квадрат), а не {n}")
    if count < 8:
        raise ValueError(f"точек на сечение не меньше 8, а не {count}")
    if not 0 <= taper < 1:
        raise ValueError(f"taper в [0, 1), а не {taper}")
    a, b = w / 2, d / 2
    t = np.linspace(0, 2 * np.pi, count, endpoint=False)
    c, s = np.cos(t), np.sin(t)
    x = a * np.sign(c) * np.abs(c) ** (2 / n)
    y = b * np.sign(s) * np.abs(s) ** (2 / n)
    if taper:
        x = x * (1 - taper * (y / b + 1) / 2)
    return np.column_stack((x, y))


def station(z: float, w: float, d: float, x: float = 0.0, y: float = 0.0, n: float = 2.0,
            taper: float = 0.0, count: int = COUNT) -> np.ndarray:
    """Сечение (count, 3) на высоте z, центр сдвинут на (x, y)."""
    p = superellipse_pts(w, d, n, taper, count)
    return np.column_stack((p[:, 0] + x, p[:, 1] + y, np.full(len(p), float(z))))


def _wire(pts: np.ndarray, ruled: bool):
    from build123d import Polyline, Spline, Wire

    pts3 = [tuple(map(float, p)) for p in pts]
    edge = Polyline(*pts3, close=True) if ruled else Spline(*pts3, periodic=True)
    return Wire(edge.edges()) if not isinstance(edge, Wire) else edge


def _loft(sections: Sequence[np.ndarray], ruled: bool):
    from build123d import Solid

    if len(sections) < 2:
        raise ValueError(f"нужно не меньше 2 сечений, а не {len(sections)}")
    solid = Solid.make_loft([_wire(s, ruled) for s in sections], ruled=ruled)
    if solid.volume < 0:        # сечения в обратном порядке к нормали — тело вывернуто
        solid = Solid.make_loft([_wire(s, ruled) for s in reversed(sections)], ruled=ruled)
    if not solid.is_valid or solid.volume <= 0:
        raise RuntimeError("loft дал неверное тело: сечения пересекаются или перекручены (одинаковое число точек?)")
    return solid


def loft_stations(*stations: np.ndarray, ruled: bool = False):
    """Тело через сечения по высоте; z строго возрастают. ruled=True — прямые грани между сечениями."""
    if len(stations) < 2:
        raise ValueError(f"нужно не меньше 2 сечений, а не {len(stations)}")
    zs = [float(s[0, 2]) for s in stations]
    if any(b <= a for a, b in zip(zs, zs[1:])):
        raise ValueError(f"высоты сечений должны строго расти: {zs}")
    return _loft(stations, ruled)


def _interp(view: Sequence[tuple[float, float]], y: np.ndarray) -> np.ndarray:
    v = np.asarray(sorted(view), float)
    return np.interp(y, v[:, 0], v[:, 1])


def body_stations(plan: Sequence[tuple[float, float]], top: Sequence[tuple[float, float]],
                  bottom: Sequence[tuple[float, float]], n: float = 2.0, step: float = 5.0,
                  count: int = COUNT) -> list[np.ndarray]:
    """Сечения тела вдоль Y по трём видам: plan (y, ширина), top и bottom (y, z) — верх и низ сбоку."""
    if step <= 0:
        raise ValueError(f"шаг > 0, а не {step}")
    views = [np.asarray(v, float) for v in (plan, top, bottom)]
    if any(v.ndim != 2 or len(v) < 2 for v in views):
        raise ValueError("каждый вид — не меньше 2 точек (y, значение)")
    y0 = max(v[:, 0].min() for v in views)
    y1 = min(v[:, 0].max() for v in views)
    ys = np.arange(y0, y1 + step / 2, step) if y1 > y0 else np.array([y0])
    if len(ys) < 2:
        raise ValueError(f"виды перекрываются по Y меньше чем на 2 сечения: {y0}…{y1}")
    ys[-1] = min(ys[-1], y1)
    w, zt, zb = _interp(plan, ys), _interp(top, ys), _interp(bottom, ys)
    sections = []
    for y, wi, ti, bi in zip(ys, w, zt, zb):
        if wi <= 0 or ti - bi <= 0:
            raise ValueError(f"при y={y:g} ширина {wi:g} и высота {ti - bi:g} должны быть > 0")
        p = superellipse_pts(wi, ti - bi, n, count=count)
        sections.append(np.column_stack((p[:, 0], np.full(len(p), y), p[:, 1] + (ti + bi) / 2)))
    return sections


def loft_body(plan: Sequence[tuple[float, float]], top: Sequence[tuple[float, float]],
              bottom: Sequence[tuple[float, float]], n: float = 2.0, step: float = 5.0):
    """Тело вдоль Y по трём видам (ручка, рукоять, корпус зверя)."""
    return _loft(body_stations(plan, top, bottom, n, step), ruled=False)
