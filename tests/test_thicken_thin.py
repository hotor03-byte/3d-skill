"""Тесты thicken_thin.py: тонкая пластина утолщается, толстое тело почти не меняется."""
import pytest

pytest.importorskip("trimesh")
pytest.importorskip("skimage")

import numpy as np  # noqa: E402
import trimesh  # noqa: E402

import thicken_thin as tt  # noqa: E402

pytestmark = pytest.mark.mesh


def _min_thickness_x(mesh, x, z):
    """Толщина по Y в точке (x, z): длина пересечения вертикального луча по Y с телом."""
    loc, _, _ = mesh.ray.intersects_location([[x, -50, z]], [[0, 1, 0]])
    ys = np.sort(loc[:, 1])
    return ys[-1] - ys[0] if len(ys) >= 2 else 0.0


def test_thin_fin_gets_thicker_body_stays():
    body = trimesh.creation.box(extents=[10, 10, 10])
    fin = trimesh.creation.box(extents=[10, 0.5, 8])          # пластина 0,5 мм торчит вверх
    fin.apply_translation([0, 0, 9])
    m = trimesh.boolean.union([body, fin], engine="manifold") if hasattr(trimesh.boolean, "union") else None
    if m is None or not m.is_watertight:
        pytest.skip("нет булевых операций manifold")
    out, n_thin = tt.thicken(m, pitch=0.2, min_mm=1.2)
    assert n_thin > 0
    assert out.is_watertight
    assert _min_thickness_x(out, 0, 11) >= 1.0                 # пластина стала ≥ 1 мм
    assert abs(_min_thickness_x(out, 0, 0) - 10) < 0.6          # тело осталось ~10 мм


def test_thick_object_has_no_thin_voxels():
    out, n_thin = tt.thicken(trimesh.creation.icosphere(subdivisions=3, radius=6), pitch=0.25)
    assert n_thin == 0
    # поверхность уходит наружу на ~полвокселя (0,125 мм при шаге 0,25): объём шара r=6 мм больше на ~6 %
    assert abs(out.volume - 4 / 3 * np.pi * 6 ** 3) / out.volume < 0.08


def test_cli(tmp_path):
    src, dst = tmp_path / "a.stl", tmp_path / "b.stl"
    trimesh.creation.box(extents=[6, 6, 6]).export(src)
    assert tt.main([str(src), str(dst), "--pitch", "0.3"]) == 0
    assert trimesh.load(dst).is_watertight
