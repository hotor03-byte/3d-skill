import copy
import json

import pytest

from efficiency import sha256
from print_experiment import evaluate_experiment, main
from slice_check import build_process_profile


def save_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


@pytest.fixture
def experiment(tmp_path):
    model = tmp_path / "coupon.stl"
    model.write_bytes(b"model fixture")
    gcode = tmp_path / "plate_1.gcode"
    gcode.write_bytes(b"; slicer fixture\n")
    names = {kind: kind for kind in ("machine", "process", "filament")}
    profile = build_process_profile(
        {"plates": [{}], "studio_version": "0.0-test"}, names,
        {"machine": {"printer_model": "Bambu Lab A1", "nozzle_diameter": ["0.4"]},
         "process": {}, "filament": {"filament_type": ["PETG"]}},
        {kind: "0" * 64 for kind in names}, {}, bed="Textured PEI Plate",
    )
    passport = save_json(tmp_path / "process_profile.json", profile)
    plan = {
        "schema": "3d-print-experiment-plan/v1",
        "experiment_id": "coupon-1",
        "objective": "Fit against the drawing",
        "decision_rule": "guard_band",
        "artifacts": {
            name: {"path": path.name, "sha256": sha256(path)}
            for name, path in {"model": model, "gcode": gcode, "process_profile": passport}.items()
        },
        "features": [{
            "id": "width", "method": "Caliper between reference faces",
            "lower_mm": 9.9, "upper_mm": 10.1, "uncertainty_mm": 0.05, "minimum_readings": 1,
        }],
        "instruments": [{
            "id": "caliper", "resolution_mm": 0.01,
            "calibration": {"status": "confirmed", "date": "2026-11-29"},
        }],
    }
    plan_path = save_json(tmp_path / "plan.json", plan)
    measurements = {
        "schema": "3d-print-experiment-observations/v1",
        "plan_sha256": sha256(plan_path),
        "specimens": [{"id": "sample-1", "measurements": [{
            "id": "reading-1", "feature_id": "width", "instrument_id": "caliper",
            "unit": "mm", "value": 10.05,
        }]}],
    }
    return plan, plan_path, measurements, tmp_path / "observations.json"


def test_without_observations_is_pending_even_with_complete_slicing_passport(experiment):
    plan, path, _, _ = experiment
    report = evaluate_experiment(path)
    assert report["schema"] == "3d-print-experiment/v1"
    assert report["verdict"] == report["physical_verification"] == "pending"
    assert report["artifact_hashes"] == {name: entry["sha256"] for name, entry in plan["artifacts"].items()}


@pytest.mark.parametrize(("value", "verdict"), [(10.05, "pass"), (10.11, "inconclusive"), (10.16, "fail")])
def test_guard_band_decision_has_exact_inclusive_specification_boundaries(experiment, value, verdict):
    _, plan_path, obs, obs_path = experiment
    obs["specimens"][0]["measurements"][0]["value"] = value
    report = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert report["physical_verification"] == "recorded"
    assert report["verdict"] == verdict
    reading = report["specimens"][0]["features"][0]["readings"][0]
    assert reading["verdict"] == verdict


@pytest.mark.parametrize(("calibration", "resolution", "reason"), [
    ({"status": "unknown"}, 0.01, "calibration_unconfirmed"),
    ({"status": "confirmed", "date": "2026-11-29"}, 0.1, "resolution_for_tolerance"),
])
def test_inadequate_instrument_produces_inconclusive(experiment, calibration, resolution, reason):
    plan, plan_path, obs, obs_path = experiment
    plan["instruments"][0].update(calibration=calibration, resolution_mm=resolution)
    save_json(plan_path, plan)
    obs["plan_sha256"] = sha256(plan_path)
    report = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert report["verdict"] == "inconclusive"
    assert reason in report["specimens"][0]["features"][0]["readings"][0]["issues"]


@pytest.mark.parametrize("role", ["model", "gcode", "process_profile"])
def test_any_artifact_mismatch_rejects_experiment_binding(experiment, role):
    plan, plan_path, obs, obs_path = experiment
    artifact = plan_path.parent / plan["artifacts"][role]["path"]
    artifact.write_bytes(artifact.read_bytes() + b"\n")
    with pytest.raises(ValueError, match=f"{role}.*SHA-256"):
        evaluate_experiment(plan_path, save_json(obs_path, obs))


def test_modified_plan_rejects_prior_observations(experiment):
    plan, plan_path, obs, obs_path = experiment
    plan["features"][0]["upper_mm"] = 10.2
    save_json(plan_path, plan)
    with pytest.raises(ValueError, match="plan_sha256"):
        evaluate_experiment(plan_path, save_json(obs_path, obs))


def test_repeat_readings_only_count_one_specimen(experiment):
    plan, plan_path, obs, obs_path = experiment
    plan["features"][0]["minimum_readings"] = 2
    save_json(plan_path, plan)
    obs["plan_sha256"] = sha256(plan_path)
    result = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert result["verdict"] == "inconclusive"
    first = obs["specimens"][0]["measurements"][0]
    obs["specimens"][0]["measurements"].append({**first, "id": "reading-2", "value": 10.03})
    result = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert result["verdict"] == "pass"
    assert result["specimen_count"] == 1
    assert result["reading_count"] == 2


@pytest.mark.parametrize(("entity", "duplicate"), [("specimen", "sample-1"), ("measurement", "reading-1")])
def test_rejects_duplicate_specimen_and_measurement_identifiers(experiment, entity, duplicate):
    _, plan_path, obs, obs_path = experiment
    extra = copy.deepcopy(obs["specimens"][0])
    if entity == "measurement":
        extra["id"] = "sample-2"
    obs["specimens"].append(extra)
    with pytest.raises(ValueError, match=duplicate):
        evaluate_experiment(plan_path, save_json(obs_path, obs))


def test_rejects_non_mm_measurements(experiment):
    _, plan_path, obs, obs_path = experiment
    obs["specimens"][0]["measurements"][0]["unit"] = "in"
    with pytest.raises(ValueError, match="mm"):
        evaluate_experiment(plan_path, save_json(obs_path, obs))


def test_rejects_path_outside_authorized_artifact_root(experiment):
    plan, plan_path, _, _ = experiment
    plan["artifacts"]["model"]["path"] = "../coupon.stl"
    save_json(plan_path, plan)
    with pytest.raises(ValueError, match="model.*каталог"):
        evaluate_experiment(plan_path)


def test_cli_reuses_compact_envelope_and_leaves_source_files_unchanged(experiment, capsys):
    _, plan_path, obs, obs_path = experiment
    save_json(obs_path, obs)
    original = obs_path.read_bytes()
    assert main([str(plan_path), "--measurements", str(obs_path)]) == 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["schema"] == "3d-tool-result/v1"
    assert report["summary"]["verdict"] == "pass"
    assert "Fit against the drawing" not in output
    assert obs_path.read_bytes() == original



def test_no_readings_in_an_observations_file_is_still_pending(experiment):
    _, plan_path, obs, obs_path = experiment
    obs["specimens"][0]["measurements"] = []
    report = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert report["specimen_count"] == 1
    assert report["measured_specimen_count"] == 0
    assert report["verdict"] == report["physical_verification"] == "pending"


def test_requires_slicing_passport_even_if_the_planned_hash_matches(experiment):
    plan, plan_path, _, _ = experiment
    profile = save_json(plan_path.parent / "process_profile.json", {"schema": "other"})
    plan["artifacts"]["process_profile"]["sha256"] = sha256(profile)
    with pytest.raises(ValueError, match="3d-slice-profile"):
        evaluate_experiment(save_json(plan_path, plan))


def test_configuration_mismatch_cannot_give_pass_for_that_process(experiment):
    plan, plan_path, obs, obs_path = experiment
    profile_path = plan_path.parent / "process_profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    profile["issues"] = [{"code": "plate_mismatch"}]
    save_json(profile_path, profile)
    plan["artifacts"]["process_profile"]["sha256"] = sha256(profile_path)
    save_json(plan_path, plan)
    obs["plan_sha256"] = sha256(plan_path)
    report = evaluate_experiment(plan_path, save_json(obs_path, obs))
    assert report["slice_profile_configuration_mismatch"] is True
    assert report["verdict"] == "inconclusive"


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), -0.1])
def test_rejects_non_dimensions(experiment, value):
    _, plan_path, obs, obs_path = experiment
    obs["specimens"][0]["measurements"][0]["value"] = value
    with pytest.raises(ValueError, match="reading-1.value"):
        evaluate_experiment(plan_path, save_json(obs_path, obs))


def test_near_boundary_precision_loss_does_not_turn_into_a_pass(experiment):
    _, plan_path, obs, obs_path = experiment
    data = json.dumps(obs).replace("10.05", "10.050000000000000000000000000000000000001")
    obs_path.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError, match="точность"):
        evaluate_experiment(plan_path, obs_path)
