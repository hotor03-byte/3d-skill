"""Тесты compare_ref.py: замер силуэта и разница «фото | модель» (нужны numpy, scipy, pillow)."""
import json

import pytest

pytest.importorskip("scipy")
pytest.importorskip("PIL")

from PIL import Image, ImageDraw  # noqa: E402

import compare_ref as cr  # noqa: E402

pytestmark = pytest.mark.mesh


def ellipse_png(path, w, h, fg=(30, 30, 30), bg=(200, 200, 200), size=(400, 400)):
    """Эллипс w×h по центру кадра на ровном фоне."""
    img = Image.new("RGB", size, bg)
    cx, cy = size[0] / 2, size[1] / 2
    ImageDraw.Draw(img).ellipse([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], fill=fg)
    img.save(path)
    return path


def run(capsys, *args):
    assert cr.main([*map(str, args), "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_same_shape_has_no_difference(tmp_path, capsys):
    ref = ellipse_png(tmp_path / "ref.png", 240, 300)
    model = ellipse_png(tmp_path / "model.png", 160, 200, fg=(120, 140, 160), bg=(240, 244, 248))
    rep = run(capsys, "--ref", ref, "--render", model, "--label", "m", "--out", tmp_path / "cmp.png")
    assert rep["фото"]["aspect_w_h"] == pytest.approx(0.8, abs=0.02)
    assert max(abs(v) for v in rep["m"]["diff_width"]) < 0.03
    assert (tmp_path / "cmp.png").exists()


def test_wider_model_is_flagged(tmp_path, capsys):
    ref = ellipse_png(tmp_path / "ref.png", 240, 300)          # 0,8 : 1, как маска на фото
    model = ellipse_png(tmp_path / "model.png", 300, 300)      # 1 : 1 — ошибка версии v1
    rep = run(capsys, "--ref", ref, "--render", model, "--label", "m", "--out", tmp_path / "cmp.png")
    assert rep["m"]["diff_aspect"] == pytest.approx(0.2, abs=0.03)
    assert min(rep["m"]["diff_width"]) > 0.1


def test_dark_mode_ignores_thin_lines_and_holes(tmp_path, capsys):
    # тёмный предмет с вырезом и тонкой стрелкой размера рядом — как карточка товара
    img = Image.new("RGB", (400, 400), (150, 150, 150))
    d = ImageDraw.Draw(img)
    d.ellipse([80, 50, 320, 350], fill=(20, 20, 20))
    d.ellipse([140, 150, 190, 175], fill=(150, 150, 150))   # «глаз»
    d.line([(40, 50), (40, 350)], fill=(10, 10, 10), width=2)  # стрелка размера
    ref = tmp_path / "ref.png"
    img.save(ref)
    model = ellipse_png(tmp_path / "model.png", 240, 300)
    rep = run(capsys, "--ref", ref, "--ref-mode", "dark", "--render", model, "--label", "m",
              "--out", tmp_path / "cmp.png")
    assert rep["фото"]["aspect_w_h"] == pytest.approx(0.8, abs=0.02)
    assert max(abs(v) for v in rep["m"]["diff_width"]) < 0.03
