"""Тесты render_ref.py (нужны numpy, trimesh, matplotlib — запуск через uv)."""
import json

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("matplotlib")

import numpy as np  # noqa: E402
import trimesh  # noqa: E402

import render_ref as rr  # noqa: E402
from conftest import box_triangles, write_stl  # noqa: E402

pytestmark = pytest.mark.mesh


def test_zbuffer_front_part_hides_back_part():
    # две пластины друг за другом по направлению взгляда: видна должна быть только ближняя (синяя)
    near = trimesh.creation.box(extents=[40, 40, 2])
    far = near.copy()
    near.apply_translation([0, 0, 10])
    cam = rr.Camera(np.vstack([near.vertices, far.vertices]), elev=90, azim=0, width=120, height=120, margin=10)
    img = rr.render([far, near], [(1, 0, 0), (0, 0, 1)], cam)
    center = img[60, 60]
    assert center[2] > 0.3 and center[0] < 0.05


def test_auto_explode_stacks_by_height():
    base = trimesh.creation.box(extents=[100, 100, 10])
    lid = trimesh.creation.box(extents=[100, 100, 5])
    lid.apply_translation([0, 0, 20])
    sh = rr.auto_explode([lid, base], 1.0)
    assert np.allclose(sh[1], 0) and sh[0][2] > 0      # нижняя стоит, верхняя поднялась
    assert all(np.allclose(s, 0) for s in rr.auto_explode([lid, base], 0))


def test_cli_writes_png(tmp_path, capsys):
    a = write_stl(tmp_path / "a.stl", box_triangles(30, 20, 10))
    b = write_stl(tmp_path / "b.stl", box_triangles(30, 20, 5, 0, 0))
    out = tmp_path / "ref.png"
    assert rr.main([str(a), str(b), "--out", str(out), "--title", "Тест"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert out.stat().st_size > 10_000 and res["parts"] == 2 and res["size_mm"] == [30.0, 20.0, 10.0]


def test_spec_file(tmp_path):
    write_stl(tmp_path / "a.stl", box_triangles(30, 20, 10))
    spec = {"title": "S", "out": "r.png", "parts": [{"stl": "a.stl", "label": "корпус", "explode": [0, 0, 0]}]}
    (tmp_path / "s.json").write_text(json.dumps(spec), encoding="utf-8")
    assert rr.main(["--spec", str(tmp_path / "s.json")]) == 0
    assert (tmp_path / "r.png").is_file()


def test_missing_file_code_2(tmp_path):
    assert rr.main([str(tmp_path / "none.stl")]) == 2


def test_pose_puts_print_oriented_lid_on_box(tmp_path, capsys):
    # крышка лежит «как печатать» (на столе); в сборке — перевернуть и поставить на коробку высотой 30
    write_stl(tmp_path / "box.stl", box_triangles(60, 40, 30))
    write_stl(tmp_path / "lid.stl", box_triangles(60, 40, 2))
    spec = {"out": "r.png", "parts": [{"stl": "box.stl"},
                                      {"stl": "lid.stl", "rotate": [180, 0, 0], "move": [0, 0, 30]}]}
    (tmp_path / "s.json").write_text(json.dumps(spec), encoding="utf-8")
    assert rr.main(["--spec", str(tmp_path / "s.json")]) == 0
    assert json.loads(capsys.readouterr().out)["size_mm"] == [60.0, 40.0, 32.0]


def test_pose_rotates_about_own_center():
    m = trimesh.creation.box(extents=[10, 20, 2])
    m.apply_translation([50, 0, 1])
    r = rr.pose(m, rotate=[0, 0, 90])
    assert np.allclose(r.bounds.mean(0), m.bounds.mean(0))            # центр на месте
    assert np.allclose(r.extents, [20, 10, 2])


def test_spec_bad_rotate(tmp_path):
    write_stl(tmp_path / "a.stl", box_triangles(10, 10, 10))
    spec = {"out": "r.png", "parts": [{"stl": "a.stl", "rotate": 180}]}
    (tmp_path / "s.json").write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(SystemExit):
        rr.main(["--spec", str(tmp_path / "s.json")])
