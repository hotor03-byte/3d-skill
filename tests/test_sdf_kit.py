import math

import numpy as np
import pytest

pytest.importorskip("skimage")
pytest.importorskip("trimesh")
pytest.importorskip("networkx")

import sdf_kit as sk  # noqa: E402

pytestmark = pytest.mark.mesh


def test_smooth_union_gives_one_closed_piece():
    F = sk.Field((-15, -10, -10), (35, 10, 10), 0.4)
    F.add(sk.capsule((0, 0, 0), (20, 0, 0), 4, 3), k=1.5)
    F.add(sk.sphere((24, 0, 0), 5), k=1.5)
    m = F.mesh()
    assert m.is_watertight
    capsule_vol = math.pi * 3.5 ** 2 * 20          # грубо, средний радиус
    assert m.volume > capsule_vol


def test_detached_part_is_reported_with_its_center():
    F = sk.Field((-10, -10, -10), (40, 10, 10), 0.5)
    F.add(sk.sphere((0, 0, 0), 4))
    F.add(sk.sphere((30, 0, 0), 4))               # «кок висит над головой»
    with pytest.raises(RuntimeError, match="2 кусков"):
        F.mesh()


def test_body_touching_field_edge_is_an_error():
    F = sk.Field((-5, -5, -5), (5, 5, 5), 0.5)
    F.add(sk.sphere((0, 0, 0), 6))
    with pytest.raises(RuntimeError, match="края поля"):
        F.mesh()


def test_surface_y_finds_outer_surface_over_a_gap():
    # «шея» до y=3, щель, «ухо» с y=5 до y=7: поверхность снаружи — 7, а не 3
    F = sk.Field((-10, -12, -10), (10, 12, 10), 0.25)
    F.add(sk.capsule((-5, 0, 0), (5, 0, 0), 3, 3))
    F.add(sk.capsule((-5, 6, 0), (5, 6, 0), 1, 1))
    assert sk.surface_y(F, 0, 0, +1) == pytest.approx(7, abs=0.3)
    assert sk.surface_y(F, 0, 0, -1) == pytest.approx(-3, abs=0.3)


def test_engrave_line_cuts_a_groove_of_given_depth():
    F = sk.Field((-20, -12, -12), (20, 12, 12), 0.2)
    F.add(sk.capsule((-10, 0, 0), (10, 0, 0), 8, 8))
    before = F.d.copy()
    sk.engrave_line(F, [(-6, 0), (6, 0)], side=+1, r=0.6, depth=0.5)
    assert sk.surface_y(F, 0, 0, +1) == pytest.approx(8 - 0.5, abs=0.25)
    assert sk.surface_y(F, 0, 0, -1) == pytest.approx(-8, abs=0.25)    # другая сторона цела
    assert (F.d >= before - 1e-6).all()                                 # только вычитание
    assert F.mesh().is_watertight


def test_wool_ball_is_oval_and_closed():
    F = sk.Field((-15, -15, -15), (15, 15, 15), 0.3)
    sk.wool_ball(F, (0, 0, 0), axis=(1, 0, 0), L=10, W=7, H=7, n_tufts=9, seed=3)
    m = F.mesh()
    ext = m.extents
    assert m.is_watertight
    assert ext[0] / ext[2] == pytest.approx(10 / 7, rel=0.15)           # овал вдоль оси
    assert ext[0] <= 2 * 10 * 1.08


def test_wool_ball_is_repeatable_by_seed():
    def build(seed):
        F = sk.Field((-10, -10, -10), (10, 10, 10), 0.4)
        sk.wool_ball(F, (0, 0, 0), (1, 0, 0), 6, 5, 5, 8, seed)
        return F.d
    assert np.array_equal(build(1), build(1))
    assert not np.array_equal(build(1), build(2))


def test_fluted_has_ridges_around_axis():
    F = sk.Field((-10, -8, -8), (10, 8, 8), 0.2)
    F.add(sk.fluted((0, 0, 0), (1, 0, 0), 7, 5, 5, n=5, amp=0.8))
    rs = []
    for ang in np.linspace(0, 2 * math.pi, 60, endpoint=False):
        r = 0.0
        while r < 7:
            y, z = r * math.cos(ang), r * math.sin(ang)
            if F.d[int(round((0 + 10) / 0.2)), int(round((y + 8) / 0.2)), int(round((z + 8) / 0.2))] > 0:
                break
            r += 0.05
        rs.append(r)
    assert max(rs) - min(rs) > 1.0                                       # рёбра и бороздки видны


def test_detail_sheet_puts_rows_side_by_side(tmp_path):
    from PIL import Image

    import detail_sheet as ds

    v = tmp_path / "v.png"
    m = tmp_path / "m.png"
    Image.new("RGB", (200, 100), "black").save(v)
    Image.new("RGB", (100, 100), "gray").save(m)
    out = tmp_path / "sheet.png"
    assert ds.main(["--row", f"Морда={v},{m}", "--row", f"Лапы={v},{m}", "--out", str(out)]) == 0
    im = Image.open(out)
    assert im.size == (840 + 420 + ds.GAP, 2 * (ds.ROW_H + ds.TITLE_H))


def test_detail_sheet_rejects_single_image(tmp_path):
    import detail_sheet as ds

    with pytest.raises(ValueError, match="минимум 2"):
        ds.parse_row(f"Морда={tmp_path / 'a.png'}")


def test_paw_is_one_piece_wider_at_toes_than_at_heel():
    F = sk.Field((-6, -10, -10), (26, 10, 10), 0.2)
    sk.paw(F, heel=(0, 0, 0), forward=(1, 0, 0), up=(0, 0, 1), L=18, W=10, H=9, n_toes=4)
    m = F.mesh()
    assert m.is_watertight
    v = m.vertices
    width = lambda x0, x1: np.ptp(v[(v[:, 0] > x0) & (v[:, 0] < x1)][:, 1])
    height = lambda x0, x1: np.ptp(v[(v[:, 0] > x0) & (v[:, 0] < x1)][:, 2])
    assert width(13, 16) > width(-2, 1)          # спереди шире (пальцы), сзади узко (пятка)
    assert height(-1, 3) > height(14, 17)        # пятка выше носка — «тапочка», не бутон


def test_smooth_engrave_keeps_groove_edge_smooth():
    F = sk.Field((-20, -12, -12), (20, 12, 12), 0.2)
    F.add(sk.capsule((-10, 0, 0), (10, 0, 0), 8, 8))
    sk.engrave_line(F, [(-6, 2), (0, 2.6), (6, 2)], side=+1, r=0.6, depth=0.4, k=0.3)
    m = F.mesh()
    assert m.is_watertight and len(m.split(only_watertight=False)) == 1


def test_cut_that_misses_the_surface_is_reported_as_void():
    F = sk.Field((-12, -12, -12), (12, 12, 12), 0.25)
    F.add(sk.sphere((0, 0, 0), 8))
    F.sub(sk.sphere((0, 0, 3), 1.0), 0.3)       # «ноздря» в 4 мм под поверхностью
    with pytest.raises(RuntimeError, match="пустота"):
        F.mesh()


def test_sharp_frames_picks_the_sharp_frame(tmp_path):
    cv2 = pytest.importorskip("cv2")
    import sharp_frames as sf

    path = tmp_path / "v.avi"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
    base = np.full((120, 160, 3), 200, np.uint8)
    cv2.rectangle(base, (40, 30), (120, 90), (20, 20, 20), -1)
    for i in range(10):
        f = base if i == 6 else cv2.GaussianBlur(base, (0, 0), 3)
        w.write(f)
    w.release()
    rows = sf.rank(path, 0, 1.0, "dark", 60)
    assert rows[0][0] == 6


def test_polygon_sdf_sign_and_distance():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    x = np.array([5.0, 12.0, 5.0])
    z = np.array([5.0, 5.0, 9.0])
    d = sk.polygon_sdf_2d(x, z, sq)
    assert d[0] == pytest.approx(-5) and d[1] == pytest.approx(2) and d[2] == pytest.approx(-1)


def test_carved_follows_side_profile_and_top_width():
    # клин-морда: высокая у «стопа» (x=20), низкая у носа (x=0); ширина 2 у носа, 4 у стопа
    wedge = [(0, 0), (20, 0), (20, 10), (0, 5)]
    F = sk.Field((-4, -8, -4), (24, 8, 14), 0.2)
    F.add(sk.carved(wedge, [0, 20], [2, 4], r=1.0))
    m = F.mesh()
    v = m.vertices
    near = lambda x0, x1: v[(v[:, 0] > x0) & (v[:, 0] < x1)]
    assert np.ptp(near(18, 19.5)[:, 2]) > 1.6 * np.ptp(near(0.5, 2)[:, 2])     # профиль сбоку — клин
    assert np.ptp(near(18, 19.5)[:, 1]) > 1.6 * np.ptp(near(0.5, 2)[:, 1])     # сверху сужается к носу
    assert m.extents[0] == pytest.approx(20, abs=0.5)


def test_enhance_bright_lifts_dark_detail():
    pytest.importorskip("cv2")
    import sharp_frames as sf

    img = np.full((40, 40, 3), 20, np.uint8)
    img[15:25, 15:25] = 35                      # «глаз» на чёрном пластике
    plain, bright = sf.enhance(img, 2), sf.enhance(img, 2, bright=True)
    contrast = lambda im: float(im[35:45, 35:45].mean() - im[2:10, 2:10].mean())
    assert contrast(bright) > 2 * contrast(plain)


# ---------------------------------------------------------------- шерсть: ленты, клубок, узел
def test_band_is_flattened_along_given_normal():
    f, lo, hi = sk.band((0, 0, 0), (10, 0, 0), 2.0, 2.0, (0, 0, 1), flat=0.5)
    pt = lambda x, y, z: float(f(np.array(x, float), np.array(y, float), np.array(z, float)))
    assert pt(5, 1.9, 0) < 0                  # поперёк нормали — полная ширина 2
    assert pt(5, 0, 1.9) > 0                  # вдоль нормали — сплющена до 1
    assert pt(5, 0, 0.9) < 0


def test_yarn_ball_has_deep_grooves_not_smooth_pumpkin():
    F = sk.Field((-12, -12, -12), (12, 12, 12), 0.3)
    sk.yarn_ball(F, (0, 0, 0), (1, 0, 0), 8, 8, 8, 9, seed=5, prot=1.5)
    m = F.mesh()
    assert m.is_watertight
    r = np.linalg.norm(m.vertices, axis=1)
    assert r.max() <= 8.6
    assert np.percentile(r, 5) < 8 - 1.0      # борозды до ядра: поверхность местами глубже 1 мм


def test_knot_ball_is_one_lumpy_piece():
    F = sk.Field((-20, -12, -12), (20, 12, 12), 0.3)
    F.add(sk.capsule((-15, 0, 0), (15, 0, 0), 2.5, 2.5), 1.0)              # лапа насквозь
    sk.knot_ball(F, (0, 0, 0), (1, 0, 0), 9, 7, 7, 5, seed=11)
    m = F.mesh()
    assert m.is_watertight
    sec = m.vertices[np.abs(m.vertices[:, 0]) < 6]
    rr = np.hypot(sec[:, 1], sec[:, 2])
    assert rr.max() - np.percentile(rr, 50) > 0.8                           # бугристый контур, не гладкий


def test_cut_groove_never_leaves_inner_void():
    F = sk.Field((-10, -10, -6), (10, 10, 8), 0.25)
    F.add(sk.ellipsoid((0, 0, 0), (8, 4, 8)), 0)          # полуоси: вдоль оси X, по Z, по Y
    pts = [np.array([x, 0.0, 4.0]) for x in np.linspace(-5, 5, 6)]
    nrms = [np.array([0.0, 0.0, 1.0])] * 6
    sk.band_path(F, pts, nrms, [2.5] * 6, 0.7)                             # широкая лента поверх
    sk.cut_groove(F, [p + [0, 0, -1.5] for p in pts], nrms, r=0.6, below=0.3)
    m = F.mesh()                                                           # пустота -> RuntimeError
    assert m.is_watertight
