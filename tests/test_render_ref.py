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


def mask_bbox(mask):
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def test_projection_preserves_control_geometry_aspect():
    marker = trimesh.creation.box(extents=[8, 8, 8])
    marker.apply_translation([64, 0, 20])
    meshes = [trimesh.creation.box(extents=[120, 40, 80]),
              trimesh.creation.cylinder(radius=30, height=90, sections=96),
              trimesh.util.concatenate([trimesh.creation.box(extents=[120, 40, 80]), marker])]
    for mesh in meshes:
        for elev, azim in ((0, -90), (24, -58)):
            cam = rr.Camera(mesh.vertices, elev, azim, 300, 300, 20)
            img = rr.render([mesh], [(0.2, 0.5, 0.8)], cam)
            x0, y0, x1, y1 = mask_bbox(np.any(img < 0.98, axis=2))
            projected = cam.project(mesh.vertices)
            expected = np.ptp(projected[:, 0]) / np.ptp(projected[:, 1])
            assert (x1 - x0) / (y1 - y0) == pytest.approx(expected, rel=0.02)


def test_mixed_winding_does_not_punch_holes():
    mesh = trimesh.creation.box(extents=[120, 40, 80])
    flipped = mesh.copy()
    flipped.faces[::2] = flipped.faces[::2, ::-1]
    cam = rr.Camera(mesh.vertices, 24, -58, 300, 300, 20)
    good = np.any(rr.render([mesh], [(0.2, 0.5, 0.8)], cam) < 0.98, axis=2)
    bad = np.any(rr.render([flipped], [(0.2, 0.5, 0.8)], cam) < 0.98, axis=2)
    iou = np.count_nonzero(good & bad) / np.count_nonzero(good | bad)
    assert iou > 0.99


def test_assembly_panels_share_one_scale(tmp_path, monkeypatch):
    base = trimesh.creation.box(extents=[120, 40, 80])
    lid = trimesh.creation.cylinder(radius=30, height=90, sections=48)
    cams = []

    def record_render(meshes, colors, cam):
        cams.append(cam)
        return np.tile(rr.BG, (cam.h, cam.w, 1))

    monkeypatch.setattr(rr, "render", record_render)
    rr.sheet([rr.PartView(base, "корпус", (0.9, 0.4, 0.2), np.zeros(3)),
              rr.PartView(lid, "крышка", (0.2, 0.5, 0.8), np.array([0.0, 0.0, 100.0]))],
             "Масштаб", tmp_path / "ref.png", width=300, height=240)
    assert len(cams) == 2 and cams[0].span == pytest.approx(cams[1].span)
    a = np.ptp(cams[0].project(base.vertices)[:, :2], axis=0)
    b = np.ptp(cams[1].project(base.vertices)[:, :2], axis=0)
    assert np.allclose(a, b)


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
