"""image_to_mesh.py: обработка готовой сетки (--mesh) без обращения к нейросети."""
import pytest

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

import trimesh  # noqa: E402

import image_to_mesh as itm  # noqa: E402

pytestmark = pytest.mark.mesh


def test_up_axis_by_extension():
    assert itm.up_axis("a.glb", "auto") == "y"
    assert itm.up_axis("a.OBJ", "auto") == "y"
    assert itm.up_axis("a.stl", "auto") == "z"
    assert itm.up_axis("a.stl", "y") == "y"
    with pytest.raises(ValueError):
        itm.up_axis("a.glb", "x")


def test_glb_y_up_becomes_z_up_with_height(tmp_path):
    # высокий ящик «стоит» по Y, как отдаёт сервис в glTF
    box = trimesh.creation.box((20, 60, 10))
    src = tmp_path / "raw.glb"
    box.export(src)
    out = tmp_path / "fig.stl"
    assert itm.main(["--mesh", str(src), "--out", str(out), "--height-mm", "90"]) == 0
    m = trimesh.load(out)
    assert m.is_watertight
    assert m.extents[2] == pytest.approx(90, abs=0.1)
    assert m.extents[0] == pytest.approx(30, abs=0.1)   # масштаб 1,5 по всем осям
    assert m.bounds[0][2] == pytest.approx(0, abs=1e-3)


def test_stl_z_up_is_not_rotated(tmp_path):
    box = trimesh.creation.box((20, 10, 60))
    src = tmp_path / "raw.stl"
    box.export(src)
    out = tmp_path / "fig.stl"
    assert itm.main(["--mesh", str(src), "--out", str(out), "--height-mm", "30", "--base-mm", "2"]) == 0
    m = trimesh.load(out)
    assert m.extents[2] == pytest.approx(30, abs=0.1)
    assert m.extents[0] > 10   # подставка шире ящика


def test_missing_mesh_and_both_sources(tmp_path, capsys):
    assert itm.main(["--mesh", str(tmp_path / "nope.glb"), "--out", str(tmp_path / "o.stl"),
                     "--height-mm", "10"]) == 1
    assert "нет файла" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        itm.main(["--mesh", "a.glb", "--img", "b.png", "--out", "o.stl", "--height-mm", "10"])


def test_flat_mesh_is_reported_not_crashing(tmp_path, capsys):
    # пластина без толщины по Z (STL Z-вверх) — сообщение и код 1, а не деление на ноль
    plate = trimesh.Trimesh([[0, 0, 0], [10, 0, 0], [0, 10, 0]], [[0, 1, 2]])
    src = tmp_path / "flat.stl"
    plate.export(src)
    assert itm.main(["--mesh", str(src), "--out", str(tmp_path / "o.stl"), "--height-mm", "10"]) == 1
    assert "плоская" in capsys.readouterr().err
