import hashlib
import json

import pytest

import gcode_lens as lens


def scan(tmp_path, source, **limits):
    path = tmp_path / "plate.gcode"
    path.write_bytes(source)
    result = lens.inspect_gcode(path, **limits)
    assert path.read_bytes() == source
    assert result["schema"] == "3d-tool-result/v1"
    assert result["physical_verification"] == "pending"
    return result


def test_bambu_preview_modes_and_g92_do_not_mix_or_move(tmp_path):
    result = scan(tmp_path, b"""G21
G90
G28 X Y
G92 E0
M83
; FEATURE: Outer wall
G90
G1 X1 E1
M82
G91
G1 X2 E1
G90
G1 X4 E2
G92 E0
G1 X5 E1
""")
    summary = result["summary"]
    assert result["status"] == "ok"
    assert summary["moves"]["deposition"] == 3
    assert summary["moves"]["travel"] == 1
    assert summary["deposition_by_role"] == {"Outer wall": 3}
    assert summary["final_preview"]["xyz_mode"] == "absolute"
    assert summary["final_preview"]["effective_e_mode"] == "absolute"
    assert summary["final_preview"]["logical_position_mm"] == {"X": 5, "Y": 0, "Z": None, "E": 1}


def test_reports_issues_and_counts_after_large_header(tmp_path):
    text = b"; BambuStudio 02.09.02.62\r\n" + (b"; comment with no effect\r\n" * 9000) + b"""G21
G90
M83
G28
G92 E0
; CHANGE_LAYER
; FEATURE: Support interface
G1 X5
; FEATURE: Outer wall
G1 E.3
; FEATURE: Support
G1 X10 E.4
; CHANGE_LAYER
G59
"""
    result = scan(tmp_path, text)
    summary = result["summary"]
    assert result["status"] == "partial"
    assert result["input_sha256"] == hashlib.sha256(text).hexdigest()
    assert summary["eof_reached"] is True
    assert summary["studio_header_version"] == "02.09.02.62"
    assert summary["deposition_by_role"] == {"Support": 1}
    assert summary["moves"]["prime_or_unretract"] == 1
    last = summary["issue_locations"][-1]
    assert last["command"] == "G59"
    assert last["layer"] == 2
    assert last["byte_offset"] == text.index(b"G59") > 200_000


def test_xy_arc_wipe_and_inch_units(tmp_path):
    result = scan(tmp_path, b"""G20
G90
G28
M83
; TYPE: Bridge
G1 X1 E1
G17
G3 X2 Y1 I1 J0 E.5
; WIPE_START
G1 X3 E.25
; WIPE_END
G1 Z.25 E.1
""")
    summary = result["summary"]
    assert result["status"] == "ok"
    assert summary["deposition_by_role"] == {"Bridge": 2}
    assert summary["moves"]["wipe"] == 1
    assert summary["moves"]["travel"] == 1
    assert summary["final_preview"]["units"] == "inch"
    assert summary["final_preview"]["logical_position_mm"]["X"] == pytest.approx(76.2)


def test_waits_are_commands_and_partial_home_preserves_other_axes(tmp_path):
    result = scan(tmp_path, b"""G90
G28 X
G1 X10
G28 Z
M104 S200 T1
M109 S215
M140 S60
M190 S60
""")
    summary = result["summary"]
    assert summary["final_preview"]["logical_position_mm"] == {"X": 10, "Y": None, "Z": 0, "E": None}
    heat = summary["commanded_temperatures"]
    assert heat["nozzle"]["commands"] == 2
    assert heat["nozzle"]["waits"] == 1
    assert heat["nozzle"]["last_setpoint"]["value_c"] == 215
    assert heat["bed"]["last_wait"]["line"] == 8
    assert summary["a1_firmware_semantics"] == "unknown"
    assert summary["actual_temperature"] == "not_measured"


def test_unresolved_prefix_branch_and_unknown_comment_are_honest(tmp_path):
    result = scan(tmp_path, b"""G1 X10 E1
G28
G92 E0
M83
; FEATURE: PRIVATE_PERSONAL_LABEL
M622 J1
G1 X10 E2
M623
G1 X20 E1
G1 X22 E1
""")
    summary = result["summary"]
    assert result["status"] == "partial"
    assert "PRIVATE_PERSONAL_LABEL" not in json.dumps(result)
    assert summary["deposition_by_role"] == {"unclassified": 1}
    assert summary["moves"]["unresolved"] == 2
    assert summary["issue_counts"]["conditional_block_skipped"] == 1
    assert summary["issue_counts"]["movement_state_unknown"] == 2


def test_budget_and_malformed_command_do_not_dump_source(tmp_path):
    source = b"G90\n" + b"; sensitive data " * 9000 + b"\nG1 X5\n"
    result = scan(tmp_path, source, max_line_bytes=1024)
    assert result["status"] == "partial"
    assert result["summary"]["eof_reached"] is False
    assert result["summary"]["issue_counts"] == {"line_budget": 1}
    assert result["input_sha256"] is None
    assert "sensitive data" not in json.dumps(result)
    result = scan(tmp_path, source, max_bytes=16)
    assert result["status"] == "blocked"
    assert result["summary"]["issue_counts"] == {"file_budget": 1}


def test_cli_outputs_compact_json_and_uses_exit_codes(tmp_path, capsys):
    path = tmp_path / "broken.gcode"
    path.write_text("G91\nM83\nG1 Xword E2\n", encoding="ascii")
    assert lens.main([str(path)]) == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["summary"]["issue_locations"][0]["command"] == "G1"
    assert parsed["summary"]["issue_locations"][0]["line"] == 3
    assert "Xword" not in json.dumps(parsed)
    assert lens.main([str(tmp_path / "missing.gcode")]) == 2




def test_modal_change_in_conditional_requires_explicit_mode_recovery(tmp_path):
    result = scan(tmp_path, b"""G90
M82
G28
G92 E0
M622 J1
G91
M83
M623
G1 X1 E1
G90
G1 X2 E1
M83
; FEATURE: Outer wall
G1 X3 E1
G1 X4 E1
""")
    summary = result["summary"]
    assert summary["moves"]["unresolved"] == 2
    assert summary["deposition_by_role"] == {"Outer wall": 2}
    assert summary["final_preview"]["effective_e_mode"] == "relative"


def test_bare_g92_preserves_preview_extrusion_origin_for_later_named_reset(tmp_path):
    result = scan(tmp_path, b"G90\nM82\nG28\nG92 E3\nG92\nG92 E2\nG1 X1 E1\n")
    assert result["status"] == "ok"
    assert result["summary"]["moves"]["deposition"] == 1
