"""Тесты views_sheet.py: карта нормалей, вырезка коробкой, размер листа."""
import pytest

pytest.importorskip("trimesh")

import numpy as np  # noqa: E402
import trimesh  # noqa: E402
from PIL import Image  # noqa: E402

import views_sheet as vs  # noqa: E402

pytestmark = pytest.mark.mesh


def mask_bbox(mask):
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def test_views_keep_control_geometry_aspect_and_common_scale():
    mesh = trimesh.creation.box(extents=[120, 40, 80])
    marker = trimesh.creation.box(extents=[8, 8, 8])
    marker.apply_translation([64, 0, 20])
    mesh = trimesh.util.concatenate([mesh, marker])
    size = 260
    azims = [-90, 0]
    cams = [vs.Camera(mesh.vertices, 10, a, size, size, 8) for a in azims]
    span = max(cam.span for cam in cams)
    sheet = np.asarray(vs.build_sheet(mesh, azims, 10, size, None, "Масштаб"))
    for row in range(2):
        for col, (azim, cam) in enumerate(zip(azims, cams)):
            cell = sheet[vs.LABEL_H + row * (size + vs.LABEL_H) + vs.LABEL_H:
                         vs.LABEL_H + row * (size + vs.LABEL_H) + vs.LABEL_H + size,
                         col * size:(col + 1) * size]
            mask = np.any(cell < 245, axis=2)
            x0, y0, x1, y1 = mask_bbox(mask)
            cam.span = span
            points = cam.project(mesh.vertices)
            expected_w = np.ptp(points[:, 0])
            expected_h = np.ptp(points[:, 1])
            assert x1 - x0 == pytest.approx(expected_w, abs=2)
            assert y1 - y0 == pytest.approx(expected_h, abs=2)
            assert (x1 - x0) / (y1 - y0) == pytest.approx(expected_w / expected_h, rel=0.03)


def test_mixed_winding_does_not_punch_holes():
    mesh = trimesh.creation.box(extents=[120, 40, 80])
    flipped = mesh.copy()
    flipped.faces[::2] = flipped.faces[::2, ::-1]
    for mode in ("light", "normals"):
        good = vs.render_view(mesh, 24, -58, 240, mode)
        bad = vs.render_view(flipped, 24, -58, 240, mode)
        good_mask = np.any(good < 0.98, axis=2)
        bad_mask = np.any(bad < 0.98, axis=2)
        iou = np.count_nonzero(good_mask & bad_mask) / np.count_nonzero(good_mask | bad_mask)
        assert iou > 0.99


def test_normals_face_camera_are_blue():
    # грань, смотрящая прямо в камеру, в карте нормалей — (0.5, 0.5, 1.0): «к нам» = синий
    plate = trimesh.creation.box(extents=[40, 2, 40])
    img = vs.render_view(plate, elev=0, azim=-90, size=120, mode="normals")
    centre = img[60, 60]
    assert centre[2] > 0.95 and abs(centre[0] - 0.5) < 0.05 and abs(centre[1] - 0.5) < 0.05


def test_crop_box_keeps_only_region():
    a = trimesh.creation.box(extents=[10, 10, 10])
    b = a.copy()
    b.apply_translation([50, 0, 0])
    both = trimesh.util.concatenate([a, b])
    part = vs.crop_box(both, [40, 60, -10, 10, -10, 10])
    assert part.bounds[0][0] > 40 and len(part.faces) == len(b.faces)


def test_crop_box_empty_region_stops():
    with pytest.raises(SystemExit):
        vs.crop_box(trimesh.creation.box(extents=[10, 10, 10]), [100, 110, 0, 1, 0, 1])


def test_sheet_has_two_rows_and_ref_column(tmp_path):
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=10)
    ref = Image.new("RGB", (50, 80), "red")
    sheet = vs.build_sheet(mesh, [-90, 0], 10, 100, ref, "тест")
    assert sheet.size == (3 * 100, vs.LABEL_H + 2 * (100 + vs.LABEL_H))
    # ячейка-референс есть в обоих рядах
    px = np.array(sheet)
    assert (px[vs.LABEL_H + vs.LABEL_H + 50, 20] == [255, 0, 0]).all()


def test_cli_writes_png(tmp_path):
    stl = tmp_path / "s.stl"
    trimesh.creation.icosphere(subdivisions=2, radius=10).export(stl)
    out = tmp_path / "v.png"
    assert vs.main([str(stl), "--out", str(out), "--azims=-90,0", "--size", "80"]) == 0
    assert Image.open(out).size[0] == 160
