"""Тесты наложения compare_ref.py: STL в ортопроекции, вырезы, контрольные точки, подгонка (numpy, scipy, pillow, trimesh)."""
import json
import math

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("PIL")
pytest.importorskip("trimesh")

import trimesh  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import compare_ref as cr  # noqa: E402
from conftest import box_triangles, write_stl  # noqa: E402

pytestmark = pytest.mark.mesh

# пластина 80 (X) × 120 (Z) × 4 (Y) с окном 20 × 30: левый нижний угол окна в (20, 70)
W, H, HOLE = 80, 120, (20, 70, 40, 100)


def frame_stl(path):
    """Пластина с окном — четыре бруска (для ортопроекции замкнутость не нужна)."""
    hx0, hz0, hx1, hz1 = HOLE
    tris = []
    for x0, z0, x1, z1 in [(0, 0, W, hz0), (0, hz1, W, H), (0, hz0, hx0, hz1), (hx1, hz0, W, hz1)]:
        tris += [tuple((p[0], p[2], p[1]) for p in t)       # box по осям (x, z, y) -> (x, y, z)
                 for t in box_triangles(x1 - x0, z1 - z0, 4, x0, z0)]
    return write_stl(path, tris)


def photo_png(path, scale=3.0, off=(50, 40), hole=True):
    """«Фото» той же пластины: тёмная на сером фоне, окно — фон (Z вверх -> y кадра вниз)."""
    img = Image.new("RGB", (int(W * scale) + 2 * off[0], int(H * scale) + 2 * off[1]), (150, 150, 150))
    d = ImageDraw.Draw(img)
    d.rectangle([off[0], off[1], off[0] + W * scale, off[1] + H * scale], fill=(25, 25, 25))
    if hole:
        hx0, hz0, hx1, hz1 = HOLE
        d.rectangle([off[0] + hx0 * scale, off[1] + (H - hz1) * scale,
                     off[0] + hx1 * scale, off[1] + (H - hz0) * scale], fill=(150, 150, 150))
    img.save(path)
    return path


def to_px(x, z, scale=3.0, off=(50, 40)):
    return [off[0] + x * scale, off[1] + (H - z) * scale]


def run(capsys, *args):
    assert cr.main([*map(str, args), "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_parse_view():
    assert cr.parse_view("x,z") == [(0, 1.0), (2, 1.0)]
    assert cr.parse_view("-y, z") == [(1, -1.0), (2, 1.0)]
    for bad in ("x", "x,x", "x,w"):
        with pytest.raises(ValueError):
            cr.parse_view(bad)


def test_stl_raster_has_hole_and_true_size(tmp_path):
    raw, tf = cr.stl_raster(frame_stl(tmp_path / "f.stl"), "x,z", 600)
    assert tf["size_mm"] == [W, H]
    assert raw.shape[0] == 600
    assert raw.shape[1] == pytest.approx(600 * W / H, abs=2)
    s = tf["scale"]
    assert not raw[int((H - 85) * s), int(30 * s)]        # середина окна — пусто
    assert raw[int((H - 20) * s), int(30 * s)]            # ниже окна — материал


def test_stl_raster_preserves_control_geometry_aspect(tmp_path):
    marker = trimesh.creation.box(extents=[8, 8, 8])
    marker.apply_translation([64, 0, 20])
    meshes = [trimesh.creation.box(extents=[120, 40, 80]),
              trimesh.creation.cylinder(radius=30, height=90, sections=96),
              trimesh.util.concatenate([trimesh.creation.box(extents=[120, 40, 80]), marker])]
    for i, mesh in enumerate(meshes):
        path = tmp_path / f"control_{i}.stl"
        mesh.export(path)
        for view in ("x,z", "-y,z"):
            raw, tf = cr.stl_raster(path, view, 400)
            ys, xs = np.nonzero(raw)
            actual = (xs.max() + 1 - xs.min()) / (ys.max() + 1 - ys.min())
            expected = tf["size_mm"][0] / tf["size_mm"][1]
            assert actual == pytest.approx(expected, rel=0.01)


def test_overlay_matches_photo(tmp_path, capsys):
    stl = frame_stl(tmp_path / "f.stl")
    ref = photo_png(tmp_path / "ref.png")
    pts = {"окно лев. низ": {"ref": to_px(20, 70), "model": [20, 70]},
           "окно прав. верх": {"ref": to_px(40, 100), "model": [40, 100]},
           "угол": {"ref": to_px(80, 0), "model": [80, 0]}}
    (tmp_path / "p.json").write_text(json.dumps(pts, ensure_ascii=False), encoding="utf-8")
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--ref-holes", "--stl", stl, "--stl-view", "x,z",
              "--points", tmp_path / "p.json", "--detail", "0.1,0.1,0.6,0.5", "--label", "m",
              "--out", tmp_path / "cmp.png")
    ov = rep["m"]["overlay"]
    assert ov["iou"] > 0.97
    assert len(ov["model_holes"]) == 1 and len(ov["photo_holes"]) == 1
    assert ov["hole_iou"][0] > 0.85
    assert max(p["dist_mm"] for p in ov["points"]) < 1.0
    assert (tmp_path / "cmp.png").exists()


def test_misplaced_hole_and_point_are_flagged(tmp_path, capsys):
    stl = frame_stl(tmp_path / "f.stl")
    ref = tmp_path / "ref.png"
    img = Image.open(photo_png(ref, hole=False))
    d = ImageDraw.Draw(img)                                  # окно на фото на 10 мм правее, чем в модели
    d.rectangle([*to_px(30, 100), *to_px(50, 70)], fill=(150, 150, 150))
    img.save(ref)
    pts = {"окно": {"ref": to_px(30, 70), "model": [20, 70]}}
    (tmp_path / "p.json").write_text(json.dumps(pts, ensure_ascii=False), encoding="utf-8")
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--ref-holes", "--stl", stl,
              "--points", tmp_path / "p.json", "--label", "m", "--out", tmp_path / "cmp.png")
    ov = rep["m"]["overlay"]
    assert ov["hole_iou"][0] < 0.5
    dx, dy = ov["points"][0]["photo_minus_model_mm"]
    assert dx == pytest.approx(10, abs=1) and abs(dy) < 1


def test_photo_holes_off_by_default(tmp_path, capsys):
    rep = run(capsys, "--ref", photo_png(tmp_path / "ref.png"), "--ref-mode", "dark",
              "--stl", frame_stl(tmp_path / "f.stl"), "--label", "m", "--out", tmp_path / "cmp.png")
    assert rep["m"]["overlay"]["photo_holes"] == []


def test_points_need_stl(tmp_path):
    with pytest.raises(SystemExit):
        cr.main(["--ref", str(photo_png(tmp_path / "r.png")), "--render", str(tmp_path / "r.png"),
                 "--points", "p.json", "--out", str(tmp_path / "c.png")])


def test_similarity_fit_removes_tilt_and_scale():
    model = np.array([[0, 0], [40, 0], [40, 20], [0, 30]], float)
    a = math.radians(4)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    photo = 1.1 * model @ rot.T + [5, -3]
    fit = cr.similarity_fit(model, photo)
    assert fit["scale"] == pytest.approx(1.1, abs=0.01)
    assert fit["rotation_deg"] == pytest.approx(4, abs=0.1)
    assert np.abs(fit["residual"]).max() < 1e-6
    photo[2] += [3, 0]                     # одна точка формы ушла на 3 мм: остаток виден именно у неё
    res = np.abs(cr.similarity_fit(model, photo)["residual"]).max(axis=1)
    assert res.argmax() == 2 and res[2] > 1.0


def test_dark_mode_keeps_bright_crack_at_edge(tmp_path, capsys):
    # серебряная трещина выходит на край тёмного предмета — силуэт не должен «откусываться»
    img = Image.new("RGB", (400, 400), (110, 110, 110))
    d = ImageDraw.Draw(img)
    d.ellipse([80, 50, 320, 350], fill=(25, 25, 25))
    d.ellipse([110, 100, 290, 300], fill=(70, 70, 70))      # освещённая фактура светлее порога Оцу
    d.line([(85, 120), (200, 200)], fill=(220, 220, 220), width=6)
    ref = tmp_path / "ref.png"
    img.save(ref)
    model = tmp_path / "m.png"
    m = Image.new("RGB", (400, 400), (240, 240, 240))
    ImageDraw.Draw(m).ellipse([80, 50, 320, 350], fill=(90, 90, 90))
    m.save(model)
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--render", model, "--label", "m",
              "--out", tmp_path / "cmp.png")
    assert max(abs(v) for v in rep["m"]["diff_width"]) < 0.03
    assert rep["m"]["overlay"]["iou"] > 0.97


def almond_png(path, tilt=0.0, round_r=0.0, scale=3.0, off=(60, 60)):
    """Пластина 80 × 120 с вырезом-миндалиной (острые углы) — «фото», можно повернуть и скруглить углы."""
    from shapely.geometry import Polygon
    img = Image.new("RGB", (int(W * scale) + 2 * off[0], int(H * scale) + 2 * off[1]), (150, 150, 150))
    d = ImageDraw.Draw(img)
    d.rectangle([off[0], off[1], off[0] + W * scale, off[1] + H * scale], fill=(25, 25, 25))
    poly = Polygon(ALMOND)
    if round_r:
        poly = poly.buffer(-round_r).buffer(round_r, quad_segs=16)
    d.polygon([tuple(to_px(x, z, scale, off)) for x, z in poly.exterior.coords], fill=(150, 150, 150))
    img.rotate(tilt, resample=Image.BICUBIC, fillcolor=(150, 150, 150)).save(path)
    return path, img.size


def almond_stl(path, step=0.25):
    """Та же пластина в STL из узких брусков по X: в каждой полосе — материал ниже и выше выреза."""
    from shapely.geometry import LineString, Polygon
    hole, tris = Polygon(ALMOND), []
    for x in np.arange(0, W, step):
        cut = hole.intersection(LineString([(x + step / 2, -1), (x + step / 2, H + 1)]))
        spans = [(0.0, H)] if cut.is_empty else [(0.0, cut.bounds[1]), (cut.bounds[3], H)]
        for z0, z1 in spans:
            tris += [tuple((q[0], q[2], q[1]) for q in t) for t in box_triangles(step, z1 - z0, 4, x, z0)]
    return write_stl(path, tris)


ALMOND = [(15 + 50 * s, 60 + 8 * s + 12 * math.sin(math.pi * s)) for s in np.linspace(0, 1, 40)] + \
         [(15 + 50 * s, 60 + 8 * s - 9 * math.sin(math.pi * s)) for s in np.linspace(1, 0, 40)][1:-1]


def rotated(pt, size, deg):
    """Где окажется пиксель после PIL rotate(deg) (против часовой, вокруг центра кадра)."""
    a, (cx, cy) = math.radians(deg), (size[0] / 2, size[1] / 2)
    x, y = pt[0] - cx, pt[1] - cy
    return [cx + x * math.cos(a) + y * math.sin(a), cy - x * math.sin(a) + y * math.cos(a)]


def tilted_case(tmp_path, round_r):
    ref, size = almond_png(tmp_path / "ref.png", tilt=4, round_r=round_r)
    corners = {"угол лев.": (15, 60), "угол прав.": (65, 68), "низ лев.": (0, 0), "верх прав.": (80, 120)}
    off = (60, 60)
    pts = {k: {"ref": rotated(to_px(x, z, 3.0, off), size, 4), "model": [x, z]} for k, (x, z) in corners.items()}
    (tmp_path / "p.json").write_text(json.dumps(pts, ensure_ascii=False), encoding="utf-8")
    return ref


def test_tilted_photo_aligned_by_points_and_sharp_corners_pass(tmp_path, capsys):
    pytest.importorskip("shapely")
    ref = tilted_case(tmp_path, 0)
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--ref-holes", "--stl", almond_stl(tmp_path / "a.stl"),
              "--points", tmp_path / "p.json", "--label", "m", "--out", tmp_path / "cmp.png")
    ov = rep["m"]["overlay"]
    assert ov["aligned_by"]["rotation_deg"] == pytest.approx(4, abs=0.3)
    assert ov["iou"] > 0.98 and ov["hole_gap"][0] < cr.TOL_HOLE_MM
    assert rep["m"]["problems"] == []


def test_rounded_corners_on_photo_are_flagged(tmp_path, capsys):
    # на фото углы скруглены R4, в модели острые — IoU выреза высокий, а контур расходится
    pytest.importorskip("shapely")
    ref = tilted_case(tmp_path, 4)
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--ref-holes", "--stl", almond_stl(tmp_path / "a.stl"),
              "--points", tmp_path / "p.json", "--label", "m", "--out", tmp_path / "cmp.png")
    ov = rep["m"]["overlay"]
    assert ov["hole_iou"][0] > 0.85
    assert ov["hole_gap"][0] > cr.TOL_HOLE_MM
    assert any("вырез фото 1" in t for t in rep["m"]["problems"])


def test_ref_trace_replaces_invisible_hole(tmp_path, capsys):
    # вырез на фото не виден (тёмный, как глаза маски) — его обводка из JSON сравнивается с моделью
    stl = frame_stl(tmp_path / "f.stl")
    ref = photo_png(tmp_path / "ref.png", hole=False)
    hx0, hz0, hx1, hz1 = HOLE
    trace = {"окно": [to_px(hx0, hz0), to_px(hx1, hz0), to_px(hx1, hz1), to_px(hx0, hz1)]}
    (tmp_path / "t.json").write_text(json.dumps(trace, ensure_ascii=False), encoding="utf-8")
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--ref-trace", tmp_path / "t.json", "--stl", stl,
              "--label", "m", "--out", tmp_path / "cmp.png")
    ov = rep["m"]["overlay"]
    assert len(ov["photo_holes"]) == 1 and ov["hole_iou"][0] > 0.9


def test_mirror_pairs_detects_tilted_eyes():
    hs = [{"center": [-0.22, 0.44], "size": [0.36, 0.13]}, {"center": [0.26, 0.44], "size": [0.30, 0.12]},
          {"center": [0.0, 0.8], "size": [0.1, 0.1]}]
    pairs = cr.mirror_pairs(hs)
    assert len(pairs) == 1 and pairs[0][:2] == (1, 2) and pairs[0][2] > 0.15


def test_find_turn_recovers_view_angle(tmp_path):
    # пластина 80 × 4 мм, снятая повёрнутой на 30°: ширина силуэта 80·cos30 + 4·sin30
    stl = frame_stl(tmp_path / "f.stl")
    w = 80 * math.cos(math.radians(30)) + 4 * math.sin(math.radians(30))
    img = Image.new("RGB", (400, 460), (150, 150, 150))
    ImageDraw.Draw(img).rectangle([200 - w * 1.5, 50, 200 + w * 1.5, 50 + 120 * 3], fill=(25, 25, 25))
    fill = cr.silhouette(img, None, "dark")
    turn, score = cr.find_turn(stl, "x,z", fill)
    assert abs(turn) == pytest.approx(30, abs=3) and score > 0.95


def test_stl_turn_rejects_points(tmp_path):
    with pytest.raises(SystemExit):
        cr.main(["--ref", str(photo_png(tmp_path / "r.png")), "--stl", str(frame_stl(tmp_path / "f.stl")),
                 "--stl-turn", "20", "--points", "p.json", "--out", str(tmp_path / "c.png")])


@pytest.mark.parametrize("extra", [["--detail", "0.5,0.1"], ["--detail", "0.6,0.1,0.2,0.5"]])
def test_bad_detail_is_input_error(tmp_path, extra):
    with pytest.raises(SystemExit) as e:
        cr.main(["--ref", str(photo_png(tmp_path / "r.png")), "--stl", str(frame_stl(tmp_path / "f.stl")),
                 *extra, "--out", str(tmp_path / "c.png")])
    assert e.value.code == 2


def test_bad_points_file_message(tmp_path):
    (tmp_path / "p.json").write_text('{"a": {"ref": [1, 2]}}', encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cr.main(["--ref", str(photo_png(tmp_path / "r.png")), "--ref-mode", "dark",
                 "--stl", str(frame_stl(tmp_path / "f.stl")), "--points", str(tmp_path / "p.json"),
                 "--out", str(tmp_path / "c.png")])
    assert "model" in str(e.value.code)


def test_flat_view_is_clear_error(tmp_path):
    # пластина толщиной 0 по оси «вверх» выбранного вида — понятная ошибка, а не картинка в гигапиксели
    stl = write_stl(tmp_path / "flat.stl", [((0, 0, 0), (10, 0, 0), (0, 10, 0))])
    with pytest.raises(SystemExit):
        cr.stl_raster(stl, "x,z", 300)
