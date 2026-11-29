import json
import struct
import subprocess
import sys
import zipfile

from conftest import box_triangles, write_stl
import pytest

import format_preflight as fp
import image_to_mesh


def glb(path, document):
    payload = json.dumps({"asset": {"version": "2.0"}, **document}).encode()
    payload += b" " * (-len(payload) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 20 + len(payload), len(payload), 0x4E4F534A) + payload)
    return path


def package(path, model):
    relationships = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/model.model"/>
    </Relationships>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("3D/model.model", model)
    return path


def model(attributes='', objects='', build=''):
    return f'''<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" {attributes}>
      <resources>{objects}</resources><build>{build}</build>
    </model>'''


def test_stl_reports_dimensions_without_assigning_units(tmp_path):
    source = write_stl(tmp_path / "box.stl", box_triangles(2, 3, 4))
    report = fp.inspect_model(source)
    assert report["status"] == "ok"
    summary = report["summary"]
    assert summary["unit"] == {"name": None, "source": "unknown"}
    assert summary["inventory"] == {"triangles": 12}
    assert summary["dimensions"] == [2, 3, 4]
    assert fp.inspect_model(source, stl_unit="millimeter")["summary"]["unit"] == {
        "name": "millimeter", "source": "confirmed"}


def test_glb_distinguishes_meshes_instances_and_stl_losses(tmp_path):
    source = glb(tmp_path / "copy.glb", {
        "accessors": [{"count": 3}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}, {"mesh": 0}], "materials": [{}],
    })
    report = fp.inspect_model(source)
    assert report["status"] == "ok"
    summary = report["summary"]
    assert summary["unit"] == {"name": "meter", "source": "format"}
    assert summary["inventory"]["mesh_definitions"] == 1
    assert summary["inventory"]["mesh_nodes"] == 2
    assert summary["inventory"]["triangle_budget_count"] == 2
    assert "materials" in summary["not_in_stl"]


def test_3mf_reports_default_unit_objects_components_and_build(tmp_path):
    objects = '''<object id="1" type="model"><mesh><vertices>
      <vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>
      </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
      <object id="2" type="model"><components><component objectid="1"/></components></object>'''
    report = fp.inspect_model(package(tmp_path / "sample.3mf", model(objects=objects, build='<item objectid="2"/>')))
    assert report["status"] == "ok"
    summary = report["summary"]
    assert summary["unit"] == {"name": "millimeter", "source": "format_default"}
    assert summary["inventory"] == {"objects": 2, "mesh_definitions": 1, "components": 1,
                                    "build_items": 1, "triangle_budget_count": 1}


def test_unknown_required_extension_blocks_glb_and_3mf(tmp_path):
    source_glb = glb(tmp_path / "required.glb", {
        "extensionsUsed": ["EXAMPLE_feature"], "extensionsRequired": ["EXAMPLE_feature"],
    })
    source_3mf = package(tmp_path / "required.3mf", model('xmlns:x="urn:example" requiredextensions="x"'))
    for source in (source_glb, source_3mf):
        result = fp.inspect_model(source)
        assert result["status"] == "blocked"
        assert result["summary"]["issues"][0]["code"] == "required_extension_unsupported"


def test_image_converter_stops_on_unsupported_extension(tmp_path, capsys):
    source = glb(tmp_path / "required.glb", {
        "extensionsUsed": ["EXAMPLE_feature"], "extensionsRequired": ["EXAMPLE_feature"],
    })
    target = tmp_path / "should_not_exist.stl"
    assert image_to_mesh.main(["--mesh", str(source), "--out", str(target), "--height-mm", "20"]) == 1
    assert "required_extension_unsupported" in capsys.readouterr().err
    assert not target.exists()


def test_local_glb_reaches_image_converter_and_keeps_target_height(tmp_path, capsys):
    trimesh = pytest.importorskip("trimesh")
    pytest.importorskip("manifold3d")
    pytest.importorskip("networkx")
    source = tmp_path / "shape.glb"
    source.write_bytes(trimesh.Scene(trimesh.creation.box(extents=[0.020, 0.030, 0.040])).export(file_type="glb"))
    target = tmp_path / "print.stl"
    assert image_to_mesh.main(["--mesh", str(source), "--out", str(target), "--height-mm", "30"]) == 0
    assert "Вход: GLB" in capsys.readouterr().out
    assert fp.inspect_model(target)["summary"]["dimensions"][2] == pytest.approx(30, abs=0.01)


def test_3mf_reports_missing_build_object(tmp_path):
    source = package(tmp_path / "missing.3mf", model(build='<item objectid="9"/>'))
    assert fp.inspect_model(source)["summary"]["issues"][0]["code"] == "object_reference"


def test_3mf_dtd_forbidden_in_otherwise_readable_unicode_file(tmp_path):
    source = package(tmp_path / "doctype.3mf", ("<!DOCTYPE model>" + model()).encode("utf-16"))
    assert fp.inspect_model(source)["summary"]["issues"][0]["code"] == "xml_doctype"


def test_step_uses_observed_representation_units_without_claiming_pmi(tmp_path):
    build123d = pytest.importorskip("build123d")
    source = tmp_path / "block.step"
    assert build123d.export_step(build123d.Box(2, 3, 4), source)
    report = fp.inspect_model(source)
    assert report["status"] == "ok"
    summary = report["summary"]
    assert summary["unit"] == {"name": "millimetre", "source": "representation"}
    assert summary["inventory"]["transfer_roots"] == 1
    assert "PMI" in summary["not_in_stl"]


def test_step_cli_emits_json_even_when_reader_rejects_input(tmp_path):
    pytest.importorskip("build123d")
    source = tmp_path / "invalid.step"
    source.write_text("This is not a STEP file", encoding="utf-8")
    result = subprocess.run([sys.executable, "-X", "utf8", fp.__file__, str(source)],
                            capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.returncode == 1
    assert json.loads(result.stdout)["summary"]["issues"][0]["code"] == "step_read"



def test_stl_import_uses_explicit_budgets_instead_of_fit_defaults(tmp_path, monkeypatch):
    source = write_stl(tmp_path / "box.stl", box_triangles(2, 3, 4))
    monkeypatch.setenv("SKILL3D_MAX_TRIANGLES", "3")
    assert fp.inspect_model(source, max_triangles=12)["status"] == "ok"
    result = fp.inspect_model(source, max_triangles=11)
    assert result["status"] == "blocked"
    assert "11" in result["summary"]["issues"][0]["message"]

def test_preflight_records_evidence_even_if_input_is_rejected(tmp_path):
    import hashlib

    source = tmp_path / "invalid.stl"
    source.write_bytes(b"not an STL")
    report = fp.inspect_model(source)
    assert report["status"] == "blocked"
    assert report["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert report["evidence_level"] == "PROVEN"
    assert report["tool_version"].startswith("sha256:")
    assert report["physical_verification"] == "pending"
    assert report["summary"]["uncertainty"]["not_checked"]

    oversized = fp.inspect_model(source, max_bytes=1)
    assert oversized["input_sha256"] is None
    assert oversized["summary"]["uncertainty"]["observed"] == ["file_size"]


def test_preflight_does_not_attest_changed_rejected_file(tmp_path, monkeypatch):
    import os

    source = write_stl(tmp_path / "changing.stl", box_triangles(2, 3, 4))
    replacement = tmp_path / "other.stl"
    replacement.write_bytes(b"incomplete file")

    def replace_during_inspection(path, *args):
        os.replace(replacement, path)
        raise fp.Blocked("stl_read", "Invalid STL after replacement")

    monkeypatch.setattr(fp, "_stl", replace_during_inspection)
    result = fp.inspect_model(source)
    assert result["status"] == "blocked"
    assert result["input_sha256"] is None
    assert result["summary"]["issues"][0]["code"] == "input_changed"
