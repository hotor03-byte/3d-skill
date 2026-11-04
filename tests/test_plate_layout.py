"""Тесты plate_layout.py (нужны numpy, scipy, shapely, trimesh, pillow — запуск через uv)."""
import json

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("shapely")
pytest.importorskip("scipy")

import plate_layout as pl  # noqa: E402
from conftest import box_triangles, write_stl  # noqa: E402

pytestmark = pytest.mark.mesh


def run(tmp_path, specs, *extra):
    out = tmp_path / "out"
    code = pl.main([*specs, "--out", str(out), *extra])
    report = json.loads((out / "Стол_раскладка.json").read_text(encoding="utf-8"))
    return code, report, out


def test_small_parts_share_one_plate_with_gap(tmp_path):
    a = write_stl(tmp_path / "a.stl", box_triangles(60, 40, 10))
    code, rep, out = run(tmp_path, [str(a) + "#6"])
    assert code == 0 and len(rep["plates"]) == 1
    plate = rep["plates"][0]
    assert len(plate["parts"]) == 6 and not plate["errors"]
    assert plate["min_gap_mm"] >= 5.0 - pl.GAP_TOLERANCE
    assert (out / "Стол_1.stl").is_file() and (out / "Стол_раскладка.png").is_file()


def test_big_parts_go_to_separate_plates(tmp_path):
    a = write_stl(tmp_path / "big.stl", box_triangles(200, 150, 5))
    code, rep, _ = run(tmp_path, [str(a) + "#2"])
    assert code == 0 and len(rep["plates"]) == 2


def test_corner_zone_stays_free_after_centering(tmp_path):
    # 230×200 почти во весь стол: по центру угол 18×28 (+5 мм) задет, поэтому рядом ничего не должно встать в угол
    big = write_stl(tmp_path / "big.stl", box_triangles(150, 230, 5))
    small = write_stl(tmp_path / "s.stl", box_triangles(60, 20, 5))
    code, rep, _ = run(tmp_path, [str(big), str(small) + "#3"])
    assert code == 0
    for plate in rep["plates"]:
        assert not plate["errors"]
        assert plate["to_zone_mm"] >= 5.0 - pl.GAP_TOLERANCE


def test_misfit_reported_with_code_1(tmp_path):
    huge = write_stl(tmp_path / "huge.stl", box_triangles(300, 20, 5))
    code, rep, _ = run(tmp_path, [str(huge)])
    assert code == 1 and rep["misfits"] == ["huge"]


def test_diagonal_needs_fine_step(tmp_path):
    # 300 мм не влезает прямо, но по диагонали стола (≈ 330 мм) влезает при шаге 15°
    rod = write_stl(tmp_path / "rod.stl", box_triangles(290, 10, 5))
    code90, _, _ = run(tmp_path, [str(rod)])
    code15, rep, _ = run(tmp_path, [str(rod), "--step", "15"])
    assert code90 == 1 and code15 == 0
    assert rep["plates"][0]["parts"][0]["angle"] % 90 != 0


def test_bad_arguments(tmp_path):
    a = write_stl(tmp_path / "a.stl", box_triangles(10, 10, 10))
    assert pl.main([str(a), "--out", str(tmp_path / "o"), "--step", "0"]) == 2
    with pytest.raises(SystemExit):
        pl.main([str(tmp_path / "missing.stl"), "--out", str(tmp_path / "o")])
