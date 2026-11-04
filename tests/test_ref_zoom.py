"""Тесты ref_zoom.py (нужен pillow)."""

import pytest

pytest.importorskip("PIL")

from PIL import Image  # noqa: E402

import ref_zoom as rz  # noqa: E402


def test_parse_box():
    """Парсинг координат прямоугольника."""
    assert rz.parse_box("1,2,30,40") == (1, 2, 30, 40)
    with pytest.raises(ValueError):
        rz.parse_box("a,b")
    with pytest.raises(ValueError):
        rz.parse_box("5,5,5,10")


def test_clip_box():
    """Обрезка прямоугольника по размерам изображения."""
    assert rz.clip_box((-10, -10, 50, 50), (40, 30)) == (0, 0, 40, 30)
    with pytest.raises(ValueError):
        rz.clip_box((100, 100, 200, 200), (40, 30))


def test_zoom_basic():
    """Базовый zoom: размер, цвет линий, фон."""
    img = Image.new("RGB", (100, 80), (128, 128, 128))
    box = (10, 10, 60, 50)
    result = rz.zoom(img, box, k=4, step=10)
    assert result.size == (200, 160)
    # Проверка синей линии (x=20 -> X=40, Y=80)
    assert result.getpixel((40, 80)) == (0, 110, 255)
    # Проверка красной линии (x=50 -> X=160, Y=100)
    assert result.getpixel((160, 100)) == (255, 60, 60)
    # Проверка серого фона (X=10, Y=5)
    pixel = result.getpixel((10, 5))
    assert abs(pixel[0] - 128) <= 10 and abs(pixel[1] - 128) <= 10 and abs(pixel[2] - 128) <= 10


def test_zoom_with_traces():
    """Zoom с обводкой трассировки: проверка зелёного пикселя."""
    img = Image.new("RGB", (100, 80), (128, 128, 128))
    box = (10, 10, 60, 50)
    traces = {"t": [[20, 20], [40, 20]]}
    result = rz.zoom(img, box, k=4, step=10, traces=traces)
    # Точка (30, 20) -> X=(30-10+0.5)*4=82, Y=(20-10+0.5)*4=42
    assert result.getpixel((82, 42)) == (0, 220, 0)


def test_main_multiple_boxes(tmp_path, monkeypatch):
    """Main с двумя боксами: создание файлов и код возврата."""
    img = Image.new("RGB", (100, 80), (128, 128, 128))
    img_path = tmp_path / "test.webp"
    img.save(img_path)
    out_dir = tmp_path / "out"
    args = [
        "--img", str(img_path),
        "--box", "10,10,60,50",
        "--box", "20,20,80,60",
        "--k", "4",
        "--step", "10",
        "--out", str(out_dir / "zoom")
    ]
    monkeypatch.setattr("sys.argv", ["ref_zoom.py"] + args)
    code = rz.main(args)
    assert code == 0
    assert (out_dir / "zoom_1.png").exists()
    assert (out_dir / "zoom_2.png").exists()


def test_main_single_box_output(tmp_path, monkeypatch):
    """Main с одним боксом и --out, заканчивающимся на .png: сохранение в указанный файл."""
    img = Image.new("RGB", (100, 80), (128, 128, 128))
    img_path = tmp_path / "test.webp"
    img.save(img_path)
    out_path = tmp_path / "single.png"
    args = [
        "--img", str(img_path),
        "--box", "10,10,60,50",
        "--k", "4",
        "--step", "10",
        "--out", str(out_path)
    ]
    monkeypatch.setattr("sys.argv", ["ref_zoom.py"] + args)
    code = rz.main(args)
    assert code == 0
    assert out_path.exists()


def test_main_invalid_box(tmp_path, monkeypatch):
    """Main с некорректным --box: ошибка с кодом 2."""
    img = Image.new("RGB", (100, 80), (128, 128, 128))
    img_path = tmp_path / "test.webp"
    img.save(img_path)
    args = [
        "--img", str(img_path),
        "--box", "1,2",
        "--out", str(tmp_path / "out")
    ]
    monkeypatch.setattr("sys.argv", ["ref_zoom.py"] + args)
    with pytest.raises(SystemExit) as exc_info:
        rz.main(args)
    assert exc_info.value.code == 2


def test_grid_on_multiples_when_box_starts_off_grid():
    # рамка с 143: линии на 160 (синяя), 150 и 200 (красные, кратны 50), а не на 153, 163…
    img = Image.new("RGB", (300, 300), (128, 128, 128))
    res = rz.zoom(img, (143, 10, 205, 60), k=2, step=10)
    assert res.getpixel(((160 - 143) * 2, 30)) == (0, 110, 255)
    assert res.getpixel(((150 - 143) * 2, 30)) == (255, 60, 60)
    assert res.getpixel(((200 - 143) * 2, 30)) == (255, 60, 60)
    assert res.getpixel(((153 - 143) * 2, 30)) != (0, 110, 255)


def test_closed_trace_draws_last_segment():
    img = Image.new("RGB", (100, 100), (128, 128, 128))
    tr = {"t": [[10, 10], [40, 10], [40, 40]]}
    mid = ((25 - 0 + 0.5) * 2, (25 - 0 + 0.5) * 2)        # середина отрезка (40,40)->(10,10)
    assert rz.zoom(img, (0, 0, 60, 60), k=2, step=100, traces=tr).getpixel(mid) != (0, 220, 0)
    assert rz.zoom(img, (0, 0, 60, 60), k=2, step=100, traces=tr, closed=True).getpixel(mid) == (0, 220, 0)
