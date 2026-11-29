"""Check a local print experiment plan and operator-recorded measurements."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from decimal import Decimal, DecimalException, Inexact, localcontext
from pathlib import Path

from efficiency import emit, evidence_fields, sha256

PLAN_SCHEMA = "3d-print-experiment-plan/v1"
OBSERVATIONS_SCHEMA = "3d-print-experiment-observations/v1"
ARTIFACT_ROLES = ("model", "gcode", "process_profile")
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024


def _read_document(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("файл JSON больше 4 МиБ")
    return data


def _object_pairs(pairs) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("повторяющееся поле в JSON")
        result[name] = value
    return result


def _parse_document(data: bytes, schema: str) -> dict:
    value = json.loads(data.decode("utf-8-sig"), parse_float=Decimal, object_pairs_hook=_object_pairs)
    if not isinstance(value, dict) or value.get("schema") != schema:
        raise ValueError(f"ожидается JSON с schema {schema}")
    return value


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: нужна непустая строка")
    return value.strip()


def _number(value, field: str, *, positive: bool = False) -> Decimal:
    if type(value) not in (int, Decimal):
        raise ValueError(f"{field}: нужно число в миллиметрах")
    number = Decimal(value)
    if not number.is_finite() or number < 0 or (positive and number == 0):
        raise ValueError(f"{field}: недопустимое число в миллиметрах")
    return number


def _hash(value, field: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-fA-F]{64}", value) is None:
        raise ValueError(f"{field}: нужен SHA-256 в hex")
    return value.lower()


def _indexed(rows, label: str, *, allow_empty: bool = False) -> dict:
    if not isinstance(rows, list) or (not rows and not allow_empty):
        raise ValueError(f"{label}: нужен список записей")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label}: ожидается объект с id")
        key = _text(row.get("id"), f"{label}.id")
        if key in result:
            raise ValueError(f"{label}: повторный id {key}")
        result[key] = row
    return result


def _artifacts(plan: dict, root: Path) -> tuple[dict, bool]:
    artifacts = plan.get("artifacts")
    if not isinstance(artifacts, dict) or set(artifacts) != set(ARTIFACT_ROLES):
        raise ValueError("artifacts: нужны model, gcode и process_profile")
    hashes = {}
    profile = None
    for role in ARTIFACT_ROLES:
        entry = artifacts[role]
        if not isinstance(entry, dict):
            raise ValueError(f"{role}: нужны path и sha256")
        expected = _hash(entry.get("sha256"), f"{role}.sha256")
        relative = Path(_text(entry.get("path"), f"{role}.path"))
        if relative.anchor or ".." in relative.parts:
            raise ValueError(f"{role}: путь должен быть внутри каталога артефактов")
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"{role}: путь должен быть внутри каталога артефактов")
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"{role}: нужен существующий непустой файл")
        if role == "process_profile":
            data = _read_document(path)
            actual = hashlib.sha256(data).hexdigest()
        else:
            actual = sha256(path)
        if actual != expected:
            raise ValueError(f"{role}: SHA-256 файла отличается от плана")
        hashes[role] = actual
        if role == "process_profile":
            profile = _parse_document(data, "3d-slice-profile/v1")
    presets = profile.get("presets")
    if not isinstance(presets, dict):
        raise ValueError("process_profile: нет записей пресетов")
    for name in ("machine", "process", "filament"):
        entry = presets.get(name)
        if not isinstance(entry, dict):
            raise ValueError(f"process_profile: нет пресета {name}")
        _hash(entry.get("sha256"), f"process_profile.presets.{name}.sha256")
    issues = profile.get("issues", [])
    if not isinstance(issues, list) or any(not isinstance(issue, dict) for issue in issues):
        raise ValueError("process_profile.issues: ожидался список объектов")
    mismatch = any(issue.get("code") in ("nozzle_mismatch", "plate_mismatch") for issue in issues)
    return hashes, mismatch


def _features(rows) -> dict:
    result = {}
    for feature_id, row in _indexed(rows, "features").items():
        lower = _number(row.get("lower_mm"), f"{feature_id}.lower_mm")
        upper = _number(row.get("upper_mm"), f"{feature_id}.upper_mm", positive=True)
        uncertainty = _number(row.get("uncertainty_mm"), f"{feature_id}.uncertainty_mm", positive=True)
        minimum = row.get("minimum_readings")
        _text(row.get("method"), f"{feature_id}.method")
        if lower >= upper:
            raise ValueError(f"{feature_id}: верхний предел должен быть выше нижнего")
        if type(minimum) is not int or minimum < 1:
            raise ValueError(f"{feature_id}.minimum_readings: нужно целое число от 1")
        result[feature_id] = (lower, upper, uncertainty, minimum)
    return result


def _instruments(rows) -> dict:
    result = {}
    for instrument_id, row in _indexed(rows, "instruments").items():
        resolution = _number(row.get("resolution_mm"), f"{instrument_id}.resolution_mm", positive=True)
        calibration = row.get("calibration")
        if not isinstance(calibration, dict) or calibration.get("status") not in ("confirmed", "unknown", "expired"):
            raise ValueError(f"{instrument_id}.calibration: нужны confirmed, unknown или expired")
        if calibration["status"] == "confirmed":
            date.fromisoformat(_text(calibration.get("date"), f"{instrument_id}.calibration.date"))
        result[instrument_id] = (resolution, calibration["status"])
    return result


def _measurement(reading_id: str, row: dict, features: dict, instruments: dict, profile_mismatch: bool) -> dict:
    feature_id = _text(row.get("feature_id"), "feature_id")
    instrument_id = _text(row.get("instrument_id"), "instrument_id")
    if feature_id not in features or instrument_id not in instruments:
        raise ValueError(f"{reading_id}: размер или прибор отсутствуют в плане")
    if row.get("unit") != "mm":
        raise ValueError(f"{reading_id}: единица наблюдения должна быть mm")
    value = _number(row.get("value"), f"{reading_id}.value")
    lower, upper, uncertainty, _ = features[feature_id]
    resolution, calibration = instruments[instrument_id]
    with localcontext() as context:
        context.traps[Inexact] = True
        try:
            low, high = value - uncertainty, value + uncertainty
            resolution_too_coarse = resolution >= (upper - lower) / 2
            uncertainty_too_small = uncertainty < resolution / 2
        except Inexact:
            raise ValueError(f"{reading_id}: снизьте лишнюю точность чисел в JSON") from None
    issues = []
    if calibration != "confirmed":
        issues.append("calibration_unconfirmed")
    if resolution_too_coarse:
        issues.append("resolution_for_tolerance")
    if uncertainty_too_small:
        issues.append("uncertainty_below_half_resolution")
    if profile_mismatch:
        issues.append("slice_profile_configuration_mismatch")
    if issues:
        verdict = "inconclusive"
    elif lower <= low and high <= upper:
        verdict = "pass"
    elif high < lower or upper < low:
        verdict = "fail"
    else:
        verdict = "inconclusive"
    return {
        "id": reading_id, "feature_id": feature_id, "instrument_id": instrument_id,
        "value_mm": str(value), "interval_mm": [str(low), str(high)],
        "verdict": verdict, "issues": issues,
    }


def _combined_verdict(verdicts: list[str], minimum: int) -> str:
    if "fail" in verdicts:
        return "fail"
    if len(verdicts) >= minimum and all(verdict == "pass" for verdict in verdicts):
        return "pass"
    return "inconclusive"


def _specimens(observations: dict, features: dict, instruments: dict, mismatch: bool) -> tuple[list, int]:
    result = []
    used_readings = set()
    for specimen_id, specimen in _indexed(observations.get("specimens"), "specimens", allow_empty=True).items():
        groups = {feature_id: [] for feature_id in features}
        for reading_id, row in _indexed(specimen.get("measurements"), "measurements", allow_empty=True).items():
            if reading_id in used_readings:
                raise ValueError(f"measurements: повторный id {reading_id}")
            used_readings.add(reading_id)
            reading = _measurement(reading_id, row, features, instruments, mismatch)
            groups[reading["feature_id"]].append(reading)

        feature_reports = []
        for feature_id, readings in groups.items():
            lower, upper, _, minimum = features[feature_id]
            status = _combined_verdict([row["verdict"] for row in readings], minimum)
            feature_reports.append({
                "id": feature_id, "tolerance_mm": [str(lower), str(upper)], "minimum_readings": minimum,
                "verdict": status, "readings": readings,
            })
        result.append({
            "id": specimen_id, "features": feature_reports, "reading_count": sum(map(len, groups.values())),
            "verdict": _combined_verdict([row["verdict"] for row in feature_reports], len(features)),
        })
    return result, len(used_readings)


def evaluate_experiment(plan_path: Path, measurements: Path | None = None, *, artifact_root: Path | None = None) -> dict:
    """Read a fixed experiment plan, verify artifact identities, and score recorded readings."""
    plan_data = _read_document(plan_path)
    plan = _parse_document(plan_data, PLAN_SCHEMA)
    plan_hash = hashlib.sha256(plan_data).hexdigest()
    experiment_id = _text(plan.get("experiment_id"), "experiment_id")
    _text(plan.get("objective"), "objective")
    if plan.get("decision_rule") != "guard_band":
        raise ValueError("decision_rule: нужен заранее выбранный guard_band")
    features = _features(plan.get("features"))
    instruments = _instruments(plan.get("instruments"))
    artifact_hashes, mismatch = _artifacts(plan, (artifact_root or plan_path.parent).resolve())
    specimens, count = [], 0
    observations_hash = None
    if measurements is not None:
        data = _read_document(measurements)
        observations = _parse_document(data, OBSERVATIONS_SCHEMA)
        if _hash(observations.get("plan_sha256"), "plan_sha256") != plan_hash:
            raise ValueError("plan_sha256: наблюдения относятся к другой версии плана")
        observations_hash = hashlib.sha256(data).hexdigest()
        specimens, count = _specimens(observations, features, instruments, mismatch)
    verdict = _combined_verdict([row["verdict"] for row in specimens], len(specimens)) if count else "pending"
    return {
        "schema": "3d-print-experiment/v1", "experiment_id": experiment_id,
        **evidence_fields(
            "MEASURED" if count else "PROVEN", Path(__file__), plan_hash,
            ["Хэши подтверждают файлы плана. Физические показания и калибровка указаны оператором."],
        ),
        "artifact_hashes": artifact_hashes, "artifact_grouping": "operator_declared",
        "observations_sha256": observations_hash,
        "decision_rule": "guard_band", "verdict": verdict,
        "physical_verification": "recorded" if count else "pending",
        "observation_source": "operator_reported" if count else None,
        "slice_profile_configuration_mismatch": mismatch,
        "specimen_count": len(specimens), "reading_count": count, "specimens": specimens,
        "measured_specimen_count": sum(row["reading_count"] > 0 for row in specimens),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="план измерений и отпечатки артефактов")
    parser.add_argument("--measurements", type=Path, help="отдельный JSON с показаниями")
    parser.add_argument("--artifact-root", type=Path, help="каталог для относительных путей из плана")
    args = parser.parse_args(argv)
    try:
        report = evaluate_experiment(args.plan, args.measurements, artifact_root=args.artifact_root)
    except (OSError, ValueError, DecimalException) as exc:
        print(f"Ошибка записи эксперимента: {exc}", file=sys.stderr)
        return 2
    emit("print_experiment", report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
