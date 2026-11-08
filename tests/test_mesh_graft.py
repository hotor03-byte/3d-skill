import math

import numpy as np
import pytest

pytest.importorskip("trimesh")
pytest.importorskip("skimage")
pytest.importorskip("scipy")

import trimesh  # noqa: E402

import mesh_graft as mg  # noqa: E402

pytestmark = pytest.mark.mesh


def test_similarity_maps_two_points_exactly():
    s, ang, apply = mg.similarity_2d([(0, 0), (10, 0)], [(5, 5), (5, 25)])
    assert s == pytest.approx(2.0)
    assert math.degrees(ang) == pytest.approx(90.0)
    x, z = apply(np.array([0.0, 10.0]), np.array([0.0, 0.0]))
    assert np.allclose(x, [5, 5]) and np.allclose(z, [5, 25])


def test_place_xz_scales_y_and_centers_it():
    box = trimesh.creation.box((10, 4, 10))
    box.apply_translation((5, 7, 5))
    m = mg.place_xz(box, [(0, 0), (10, 0)], [(0, 0), (20, 0)])
    assert m.extents[1] == pytest.approx(8.0)
    assert m.bounds[:, 1].mean() == pytest.approx(0.0)


def test_place_xz_grow_pushes_targets_outward():
    box = trimesh.creation.box((10, 4, 10))
    m = mg.place_xz(box, [(-5, 0), (5, 0)], [(-5, 0), (5, 0)], grow=1.0, outward=[(-1, 0), (1, 0)])
    assert m.extents[0] == pytest.approx(12.0)


def test_sdf_grid_of_sphere_is_accurate_near_surface():
    sph = trimesh.creation.icosphere(subdivisions=5, radius=5.0)
    d, lo = mg.sdf_grid(sph, 0.25, samples=300_000)
    f = mg.grid_sampler(d, lo, 0.25)
    for r in (4.0, 5.0, 6.0):
        v = float(f(np.array([r]), np.array([0.0]), np.array([0.0]))[0])
        assert v == pytest.approx(r - 5.0, abs=0.2)


def test_sharpen_deepens_groove_and_keeps_flat_surface():
    pitch = 0.2
    z = np.arange(-4, 4, pitch)
    x = np.arange(-6, 6, pitch)
    X, Z = np.meshgrid(x, z, indexing="ij")
    groove = 0.5 * np.exp(-(X / 0.8) ** 2)                 # ложбинка глубиной 0,5 мм по линии x = 0
    d = (Z + groove)[:, None, :].repeat(5, axis=1)         # поле плоскости z = −groove
    s = mg.sharpen(d, pitch, sigma_mm=0.9, amount=3.0)
    zi = np.argmin(np.abs(z))
    assert s[x.size // 2, 2, zi] > d[x.size // 2, 2, zi] + 0.3       # в ложбине поле выросло: глубже
    assert abs(s[2, 2, zi] - d[2, 2, zi]) < 0.05                       # ровное место не тронуто


def test_smooth_max_rounds_only_near_the_edge():
    a = np.array([-1.0, 0.0, -5.0])
    b = np.array([-5.0, 0.0, -1.0])
    out = mg.smooth_max(a, b, 1.0)
    assert out[0] == pytest.approx(-1.0) and out[2] == pytest.approx(-1.0)
    assert out[1] > 0.0                                      # на стыке — скругление


def test_polygon_mask_sign():
    m = mg.polygon_mask_px([(10, 10), (40, 10), (40, 40), (10, 40)], (60, 60))
    assert m[25, 25] < 0 and m[5, 5] > 0
