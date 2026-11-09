"""bd_kit.py: сечения-суперэллипсы, loft по сечениям, тело по трём видам (build123d)."""
import numpy as np
import pytest

pytest.importorskip("build123d")

import bd_kit  # noqa: E402


def test_superellipse_n2():
    pts = bd_kit.superellipse_pts(4, 6, n=2, count=64)
    a, b = 2, 3
    x, y = pts[:, 0], pts[:, 1]
    lhs = (x / a) ** 2 + (y / b) ** 2
    assert np.allclose(lhs, 1, atol=1e-6)


def test_superellipse_n10():
    w, d = 4, 6
    pts = bd_kit.superellipse_pts(w, d, n=10, count=64)
    x_range = np.max(pts[:, 0]) - np.min(pts[:, 0])
    y_range = np.max(pts[:, 1]) - np.min(pts[:, 1])
    assert abs(x_range - w) < 0.01
    assert abs(y_range - d) < 0.01
    area = 0.5 * np.abs(np.dot(pts[:, 0], np.roll(pts[:, 1], 1)) - np.dot(pts[:, 1], np.roll(pts[:, 0], 1)))
    expected_area = 0.95 * w * d
    assert area > expected_area


def test_superellipse_area_n2():
    w, d = 4, 6
    pts = bd_kit.superellipse_pts(w, d, n=2, count=128)
    area = 0.5 * np.abs(np.dot(pts[:, 0], np.roll(pts[:, 1], 1)) - np.dot(pts[:, 1], np.roll(pts[:, 0], 1)))
    expected = np.pi * (w / 2) * (d / 2)
    assert abs(area - expected) / expected < 0.02


def test_superellipse_taper():
    pts = bd_kit.superellipse_pts(4, 6, taper=0.5, count=64)
    # Для проверки найдем точки в верхней и нижней частях
    top_y_indices = np.argsort(pts[:, 1])[-5:]  # 5 самых верхних точек
    bot_y_indices = np.argsort(pts[:, 1])[:5]   # 5 самых нижних точек
    
    top_x_points = pts[top_y_indices, 0]
    bot_x_points = pts[bot_y_indices, 0]
    
    top_x_width = np.max(top_x_points) - np.min(top_x_points)
    bot_x_width = np.max(bot_x_points) - np.min(bot_x_points)
    
    # При taper=0.5 ширина вверху должна быть меньше ширины внизу
    assert top_x_width < bot_x_width


def test_superellipse_errors():
    with pytest.raises(ValueError):
        bd_kit.superellipse_pts(0, 1)
    with pytest.raises(ValueError):
        bd_kit.superellipse_pts(1, 0)
    with pytest.raises(ValueError):
        bd_kit.superellipse_pts(1, 1, n=0)
    with pytest.raises(ValueError):
        bd_kit.superellipse_pts(1, 1, count=4)
    with pytest.raises(ValueError):
        bd_kit.superellipse_pts(1, 1, taper=1)


def test_station():
    pts = bd_kit.station(5, 4, 6, x=1, y=2, count=16)
    assert all(p[2] == 5 for p in pts)
    center_x = np.mean(pts[:, 0])
    center_y = np.mean(pts[:, 1])
    assert abs(center_x - 1) < 1e-6
    assert abs(center_y - 2) < 1e-6


def test_loft_stations_cylinder():
    s1 = bd_kit.station(0, 20, 20, count=32)
    s2 = bd_kit.station(10, 20, 20, count=32)
    solid = bd_kit.loft_stations(s1, s2)
    expected_vol = np.pi * 10**2 * 10
    assert solid.is_valid
    assert abs(solid.volume - expected_vol) / expected_vol < 0.03


def test_loft_stations_cone():
    s1 = bd_kit.station(0, 20, 20, count=32)
    s2 = bd_kit.station(10, 10, 10, count=32)
    solid = bd_kit.loft_stations(s1, s2)
    vol_small = np.pi * 5**2 * 10
    vol_large = np.pi * 10**2 * 10
    assert solid.is_valid
    assert vol_small < solid.volume < vol_large


def test_loft_stations_errors():
    s1 = bd_kit.station(0, 10, 10)
    s2 = bd_kit.station(0, 10, 10)
    s3 = bd_kit.station(10, 10, 10)
    with pytest.raises(ValueError):
        bd_kit.loft_stations(s1)
    with pytest.raises(ValueError):
        bd_kit.loft_stations(s2, s1)  # Одинаковые z
    with pytest.raises(ValueError):
        bd_kit.loft_stations(s3, s1)  # Убывающие z


def test_body_stations_basic():
    plan = [(0, 10), (40, 20)]
    top = [(0, 10), (40, 10)]
    bottom = [(0, 0), (40, 0)]
    sections = bd_kit.body_stations(plan, top, bottom, step=10)
    assert len(sections) == 5
    ys = [s[0, 1] for s in sections]
    expected_ys = [0, 10, 20, 30, 40]
    assert np.allclose(ys, expected_ys)
    
    # Проверяем ширину на y=20 (середина)
    mid_section = sections[2]  # y=20
    w_mid = np.max(mid_section[:, 0]) - np.min(mid_section[:, 0])
    # Линейная интерполяция: (10 + 20) / 2 = 15
    assert abs(w_mid - 15) < 0.1


def test_loft_body_basic():
    plan = [(0, 10), (40, 20)]
    top = [(0, 10), (40, 10)]
    bottom = [(0, 0), (40, 0)]
    solid = bd_kit.loft_body(plan, top, bottom)
    assert solid.is_valid
    bbox = solid.bounding_box()
    assert abs(bbox.size.Y - 40) < 1
    assert abs(bbox.size.Z - 10) < 1


def test_body_stations_zero_dim_error():
    plan = [(0, 0), (10, 10)]
    top = [(0, 10), (10, 10)]
    bottom = [(0, 0), (10, 0)]
    with pytest.raises(ValueError, match=r".*y=0.*"):
        bd_kit.body_stations(plan, top, bottom)


def test_loft_body_volume_positive_and_bulge():
    # выпуклость посередине: объём больше, чем у тела по крайним сечениям
    solid = bd_kit.loft_body([(0, 10), (30, 20), (60, 10)], [(0, 5), (30, 10), (60, 5)], [(0, -5), (60, -5)], n=3)
    assert solid.is_valid and solid.volume > 0
    flat = bd_kit.loft_body([(0, 10), (60, 10)], [(0, 5), (60, 5)], [(0, -5), (60, -5)], n=3)
    assert solid.volume > flat.volume


def test_three_stations_and_ruled():
    s = [bd_kit.station(0, 30, 20, n=4), bd_kit.station(20, 40, 25, n=4), bd_kit.station(40, 10, 10)]
    smooth = bd_kit.loft_stations(*s)
    ruled = bd_kit.loft_stations(*s, ruled=True)
    assert smooth.is_valid and ruled.is_valid
    assert smooth.bounding_box().size.Z == pytest.approx(40, abs=0.01)


def test_body_views_without_overlap():
    with pytest.raises(ValueError):
        bd_kit.body_stations([(0, 10), (10, 10)], [(20, 5), (30, 5)], [(0, 0), (30, 0)])
