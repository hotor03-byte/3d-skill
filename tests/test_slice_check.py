"""Тесты slice_check.py: развёртка пресетов, разбор вывода слайсера; нарезка — если есть Bambu Studio."""
import json
import zipfile

import pytest

import slice_check as sc
from conftest import box_triangles, write_stl


def _preset(root, kind, name, **data):
    d = root / kind
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps({"name": name, **data}), encoding="utf-8")


def test_load_preset_merges_inherit_chain(tmp_path):
    _preset(tmp_path, "filament", "base", filament_density=["1.20"], filament_type=["PLA"], a="base")
    _preset(tmp_path, "filament", "mid", inherits="base", filament_type=["PETG"])
    _preset(tmp_path, "filament", "leaf", inherits="mid", filament_density=["1.27"])
    p = sc.load_preset("filament", "leaf", [tmp_path])
    assert p["filament_type"] == ["PETG"] and p["filament_density"] == ["1.27"] and p["a"] == "base"
    assert "inherits" not in p


def test_user_preset_shadows_system(tmp_path):
    user, system = tmp_path / "user", tmp_path / "system"
    _preset(system, "process", "P", sparse_infill_density="15%")
    _preset(user, "process", "P", inherits="Pbase")
    _preset(system, "process", "Pbase", wall_loops="2")
    p = sc.load_preset("process", "P", [user, system])
    assert p["wall_loops"] == "2" and "sparse_infill_density" not in p


def test_missing_preset_suggests_close_names(tmp_path):
    _preset(tmp_path, "filament", "Bambu PETG Basic @BBL A1")
    with pytest.raises(sc.SliceError, match="Похожие: Bambu PETG Basic @BBL A1"):
        sc.load_preset("filament", "Bambu PETG Basik @BBL A1", [tmp_path])


def test_inherit_loop_is_reported(tmp_path):
    _preset(tmp_path, "machine", "a", inherits="b")
    _preset(tmp_path, "machine", "b", inherits="a")
    with pytest.raises(sc.SliceError, match="зацикливание"):
        sc.load_preset("machine", "a", [tmp_path])


def test_apply_overrides_returns_new_dict():
    base = {"sparse_infill_density": "15%"}
    out = sc.apply_overrides(base, "40", ["wall_loops=3"])
    assert out == {"sparse_infill_density": "40%", "wall_loops": "3"}
    assert base == {"sparse_infill_density": "15%"}
    with pytest.raises(sc.SliceError):
        sc.apply_overrides(base, None, ["bad"])


def test_grams_from_length_petg():
    # 1 м нити 1,75 мм PETG 1,27 г/см³ ≈ 3,05 г
    assert sc.grams_from_length(1000, {"filament_diameter": ["1.75"], "filament_density": ["1.27"]}) == \
        pytest.approx(3.055, abs=0.01)


def test_parse_gcode_header_and_slice_info():
    head = "; total filament length [mm] : 1177.89\n; total filament weight [g] : 3.54\n"
    assert sc.parse_gcode_header(head) == {"length_mm": 1177.89, "weight_g": 3.54}
    xml = ('<config><plate><metadata key="support_used" value="true"/><metadata key="outside" value="false"/>'
           '<warning msg="floating" level="1"/></plate></config>')
    assert sc.parse_slice_info(xml) == [{"support_used": True, "outside": False, "warnings": ["floating"]}]


def test_hms():
    assert sc.hms(1326) == "22 мин"
    assert sc.hms(5000) == "1 ч 23 мин"


def test_missing_slicer_gives_code_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sc, "find_slicer", lambda: None)
    stl = write_stl(tmp_path / "c.stl", box_triangles(20, 20, 20))
    assert sc.main([str(stl)]) == 2
    assert "Bambu Studio не найден" in capsys.readouterr().err


@pytest.mark.slicer
@pytest.mark.skipif(sc.find_slicer() is None, reason="Bambu Studio не установлен")
def test_real_slice_cube_petg(tmp_path):
    stl = write_stl(tmp_path / "cube.stl", box_triangles(20, 20, 20))
    kept = tmp_path / "kept"
    s = sc.slice_files([stl], sc.DEFAULT_PRINTER, sc.DEFAULT_PROCESS, sc.DEFAULT_FILAMENT, sc.DEFAULT_BED,
                       keep=kept, price_per_kg=1000)
    assert s["ok"], s["message"]
    p = s["plates"][0]
    assert 2.5 < p["grams"] < 6.0          # кубик 20 мм при 15 % ≈ 3,5 г (при 100 % было бы 10,2 г)
    assert 600 < p["time_s"] < 3600
    assert s["cost"] == pytest.approx(p["grams"], abs=0.1)
    profile = s["process_profile"]
    assert profile["studio_version"] and profile["studio_version_source"] == "gcode_header"
    assert profile["printer_model"] == "Bambu Lab A1" and profile["preset_nozzle_mm"] == 0.4
    assert profile["material"] == "PETG"
    assert profile["physical"] == {"nozzle_mm": None, "plate": None, "ams": "unknown", "filament": None}
    assert profile["multi_plate_send"] == "one_plate_at_a_time"
    assert profile["slicer_plate"] == sc.DEFAULT_BED
    assert json.loads((kept / "process_profile.json").read_text(encoding="utf-8")) == profile


def test_cli_profile_reports_mismatches_and_resolved_presets(tmp_path, monkeypatch, capsys):
    import hashlib
    from types import SimpleNamespace

    stl = write_stl(tmp_path / "cube.stl", box_triangles(20, 20, 20))
    roots = tmp_path / "presets"
    _preset(roots, "machine", "machine-parent", printer_model="Bambu Lab A1", nozzle_diameter=["0.4"])
    _preset(roots, "machine", sc.DEFAULT_PRINTER, inherits="machine-parent")
    _preset(roots, "process", sc.DEFAULT_PROCESS, wall_loops="2")
    _preset(roots, "filament", sc.DEFAULT_FILAMENT, filament_type=["PETG"])
    monkeypatch.setattr(sc, "find_slicer", lambda: "mock-slicer")
    monkeypatch.setattr(sc, "preset_roots", lambda: [roots])
    settings_hash = {}

    def run_slicer(*args, cwd, **kwargs):
        for kind in sc.KINDS:
            preset = cwd / f"{kind}.json"
            settings_hash[kind] = hashlib.sha256(preset.read_bytes()).hexdigest()
        assert json.loads((cwd / "process.json").read_text(encoding="utf-8"))["wall_loops"] == "3"
        (cwd / "result.json").write_text(json.dumps({"return_code": 0, "sliced_plates": [{"id": 1}, {"id": 2}]}))
        metadata = ''.join(f'<plate><metadata key="index" value="{i}"/>'
                           '<metadata key="outside" value="false"/>'
                           '<metadata key="support_used" value="false"/></plate>' for i in (1, 2))
        with zipfile.ZipFile(cwd / sc.SLICED_3MF, "w") as archive:
            archive.writestr("Metadata/plate_1.gcode", "; BambuStudio 02.09.02.62\nG1 X1\n")
            archive.writestr("Metadata/plate_2.gcode", "; BambuStudio 02.09.02.62\nG1 X2\n")
            archive.writestr("Metadata/slice_info.config", f"<config>{metadata}</config>")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sc.subprocess, "run", run_slicer)
    assert sc.main([str(stl), "--json", "--physical-nozzle-mm", "0.2", "--ams", "lite",
                    "--physical-plate", "Smooth PEI Plate", "--loaded-filament", "PETG Basic",
                    "--set", "wall_loops=3"]) == 0
    profile = json.loads(capsys.readouterr().out)["process_profile"]
    assert profile["physical"] == {"nozzle_mm": 0.2, "plate": "Smooth PEI Plate", "ams": "lite",
                                   "filament": "PETG Basic"}
    assert profile["studio_version"] == "02.09.02.62"
    assert profile["process_override_keys"] == ["wall_loops"]
    assert profile["presets"]["machine"]["name"] == sc.DEFAULT_PRINTER
    assert {kind: preset["sha256"] for kind, preset in profile["presets"].items()} == settings_hash
    assert {issue["code"] for issue in profile["issues"]} == {
        "nozzle_mismatch", "plate_mismatch", "a1_multi_plate",
    }

@pytest.mark.parametrize("plates", [[], [{"id": 1}]])
def test_success_requires_plate_output_and_metadata(tmp_path, plates):
    (tmp_path / "result.json").write_text(
        json.dumps({"return_code": 0, "error_string": "Success.", "sliced_plates": plates}),
        encoding="utf-8",
    )
    with pytest.raises(sc.SliceError):
        sc.summarize(tmp_path, {}, None)


def test_nonzero_slicer_exit_cannot_be_summarized(tmp_path, monkeypatch):
    from types import SimpleNamespace

    stl = write_stl(tmp_path / "cube.stl", box_triangles(20, 20, 20))
    monkeypatch.setattr(sc, "find_slicer", lambda: "mock-slicer")
    monkeypatch.setattr(sc, "load_preset", lambda *args: {})
    monkeypatch.setattr(sc, "preset_roots", lambda: [])
    def failed_process(*args, cwd, **kwargs):
        (cwd / "result.json").write_text(json.dumps({"return_code": 0, "sliced_plates": [{"id": 1}]}))
        return SimpleNamespace(returncode=7, stdout="", stderr="failed")

    monkeypatch.setattr(sc.subprocess, "run", failed_process)
    with pytest.raises(sc.SliceError, match="7"):
        sc.slice_files([stl], sc.DEFAULT_PRINTER, sc.DEFAULT_PROCESS, sc.DEFAULT_FILAMENT, sc.DEFAULT_BED)



def test_reported_slicing_error_keeps_warning_without_metadata(tmp_path):
    (tmp_path / "result.json").write_text(json.dumps({
        "return_code": -100, "error_string": "floating objects",
        "sliced_plates": [{"id": 1, "warning_message": "add supports"}],
    }))
    report = sc.summarize(tmp_path, {}, None, process_code=4294967196)
    assert not report["ok"]
    assert report["message"] == "floating objects"
    assert report["plates"][0]["warnings"] == ["add supports"]
    assert report["plates"][0]["support_used"] is None


def test_metadata_matches_plate_ids_even_when_reordered(tmp_path):
    (tmp_path / "result.json").write_text(json.dumps({
        "return_code": 0, "sliced_plates": [{"id": 2}, {"id": 1}],
    }))
    with zipfile.ZipFile(tmp_path / sc.SLICED_3MF, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G1 X1\n")
        archive.writestr("Metadata/plate_2.gcode", "G1 X2\n")
        archive.writestr("Metadata/slice_info.config", """
<config>
 <plate>
  <metadata key="index" value="1"/><metadata key="outside" value="false"/>
  <metadata key="support_used" value="true"/><warning msg="support &amp; stability"/>
 </plate>
 <plate>
  <metadata key="index" value="2"/><metadata key="outside" value="false"/>
  <metadata key="support_used" value="false"/>
 </plate>
</config>""")
    report = sc.summarize(tmp_path, {}, None)
    assert report["ok"]
    assert report["studio_version"] is None
    assert [plate["support_used"] for plate in report["plates"]] == [False, True]
    assert report["plates"][1]["warnings"] == ["support & stability"]


def test_metadata_without_gcode_is_not_a_slice(tmp_path):
    (tmp_path / "result.json").write_text(json.dumps({
        "return_code": 0, "sliced_plates": [{"id": 1}],
    }))
    with zipfile.ZipFile(tmp_path / sc.SLICED_3MF, "w") as archive:
        archive.writestr("Metadata/slice_info.config", """
<config><plate>
  <metadata key="index" value="1"/>
  <metadata key="outside" value="false"/>
  <metadata key="support_used" value="false"/>
</plate></config>""")
    with pytest.raises(sc.SliceError, match="G-code"):
        sc.summarize(tmp_path, {}, None)
