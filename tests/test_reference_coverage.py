import json

import pytest
from PIL import Image

import reference_coverage


def manifest(tmp_path):
    Image.new("RGB", (100, 80), "white").save(tmp_path / "Спереди.png")
    path = tmp_path / "views.json"
    data = {
        "features": [
            {"id": "face", "label": "Лицо"},
            {"id": "arm", "label": "Правая рука", "next_view": "вид справа"},
            {"id": "back", "label": "Спина", "next_view": "вид сзади"},
        ],
        "views": [
            {
                "image": "Спереди.png",
                "view": "спереди",
                "silhouette": "cropped",
                "regions": {
                    "face": {"status": "visible", "box": [5, 6, 40, 50]},
                    "arm": {"status": "occluded", "box": [60, 20, 85, 65]},
                },
            }
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_cli_marks_regions_and_reports_unseen_features(tmp_path, capsys):
    path = manifest(tmp_path)
    output = tmp_path / "notes"
    assert reference_coverage.main([str(path), "--out", str(output)]) == 0
    capsys.readouterr()
    report = json.loads((output / "reference-coverage.json").read_text(encoding="utf-8"))
    assert report["inputs"][0]["size_px"] == [100, 80]
    assert report["inputs"][0]["silhouette"] == "cropped"
    assert [feature["status"] for feature in report["features"]] == ["visible", "occluded", "unknown"]
    assert [feature["next_view"] for feature in report["needs_reference"]] == ["вид справа", "вид сзади"]
    with Image.open(output / "reference-view-1.png") as result:
        assert result.getpixel((39, 30)) != (255, 255, 255)
        assert result.getpixel((84, 32)) != (255, 255, 255)
    with Image.open(tmp_path / "Спереди.png") as original:
        assert original.getpixel((39, 30)) == (255, 255, 255)


def test_visible_in_another_view_but_cropped_view_is_still_flagged(tmp_path):
    path = manifest(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    Image.new("RGB", (100, 80), "white").save(tmp_path / "Справа.png")
    data["views"].append({
        "image": "Справа.png", "view": "справа", "silhouette": "full",
        "regions": {"arm": {"status": "visible", "box": [1, 2, 86, 75]}},
    })
    path.write_text(json.dumps(data), encoding="utf-8")
    report = reference_coverage.build_report(path, tmp_path / "notes")
    assert [row["id"] for row in report["needs_reference"]] == ["back"]
    assert report["silhouette_review"] == ["спереди"]
    assert report["features"][1]["observations"] == [
        {"view": "спереди", "status": "occluded"},
        {"view": "справа", "status": "visible"},
    ]


def test_bad_coordinates_fail_before_any_output(tmp_path):
    path = manifest(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["views"][0]["regions"]["face"]["box"][2] = 101
    path.write_text(json.dumps(data), encoding="utf-8")
    output = tmp_path / "notes"
    with pytest.raises(ValueError, match="face"):
        reference_coverage.build_report(path, output)
    assert not output.exists()
