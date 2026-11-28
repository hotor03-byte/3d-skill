"""Тесты head_graft.py: подобие по точкам, ICP находит сдвиг/масштаб, пересадка даёт один цельный кусок."""
import sys

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

import numpy as np  # noqa: E402
import trimesh  # noqa: E402

import head_graft as hg  # noqa: E402

pytestmark = pytest.mark.mesh


def _figure():
    """«Тело»: колонна 20×20×60 + шея-цилиндр + голова-эллипсоид (несимметричный нос)."""
    body = trimesh.creation.box(extents=[20, 20, 60])
    body.apply_translation([0, 0, 30])
    neck = trimesh.creation.cylinder(radius=4, height=12)
    neck.apply_translation([0, 0, 64])
    head = trimesh.creation.icosphere(subdivisions=3, radius=8)
    head.apply_scale([1, 0.8, 1.2])
    head.apply_translation([0, 0, 76])
    nose = trimesh.creation.icosphere(subdivisions=2, radius=2.5)
    nose.apply_translation([0, -7, 76])
    return trimesh.boolean.union([body, neck, head, nose], engine="manifold")


def test_similarity_recovers_known_transform():
    rng = np.random.default_rng(0)
    src = rng.normal(size=(200, 3))
    R = hg.rot_z(25)[:3, :3]
    dst = 1.7 * src @ R.T + [3, -2, 5]
    T = hg.similarity(src, dst)
    assert np.allclose(src @ T[:3, :3].T + T[:3, 3], dst, atol=1e-6)


def test_icp_finds_scaled_shifted_head():
    fig = _figure()
    pts, _ = trimesh.sample.sample_surface_even(fig, 20000, seed=1)
    dst = pts[pts[:, 2] > 66]
    src = (dst - [0, 0, 76]) / 0.6 + [5, 5, 0]             # та же голова, в 1/0,6 раза больше и сдвинута
    T0 = np.eye(4)
    T0[:3, :3] *= np.ptp(dst, 0).max() / np.ptp(src, 0).max()
    T0[:3, 3] = dst.mean(0) - T0[:3, :3] @ src.mean(0)
    T, err = hg.icp(src, dst, T0, keep=0.9)
    assert err < 0.2
    assert abs(np.cbrt(np.linalg.det(T[:3, :3])) - 0.6) < 0.02


def test_graft_cli_one_piece(tmp_path, monkeypatch):
    fig = _figure()
    body = tmp_path / "body.stl"
    fig.export(body)
    new_head = hg.to_t(hg.to_m(fig).trim_by_plane([0, 0, 1], 62))
    new_head.apply_scale(2.0)
    head = tmp_path / "head.stl"
    new_head.export(head)
    out = tmp_path / "out.stl"
    monkeypatch.setattr(sys, "argv", ["head_graft.py", "--body", str(body), "--head", str(head),
                                      "--box=-12,12,-12,12,66,100", "--out", str(out), "--turns=0"])
    hg.main()
    r = trimesh.load(out)
    assert r.is_watertight
    assert len(r.split(only_watertight=False)) == 1
    assert abs(r.bounds[1][2] - fig.bounds[1][2]) < 0.5            # голова встала на своё место по высоте
