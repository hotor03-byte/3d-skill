"""Small, synthetic release-gate fixtures. No slicer or subprocess is required."""

import hashlib
import json
import subprocess
from pathlib import Path

import release_evidence as checker


def run_fixture(monkeypatch, tmp_path, *, pytest_text=None, golden_agent_missing=False,
                golden_failure=False, release_failure=False, invalid_release=False,
                outside_report=False, bundle_changed=False,
                release_checks_missing=False, kimi_digest_missing=False):
    secret = "SECRET_ONLY_IN_LOCAL_DIAGNOSTICS"
    calls = []
    for folder in ("tests", "docs"):
        (tmp_path / folder).mkdir()
    fixture = tmp_path / "tests/golden_3d.py"
    fixture.write_text("synthetic harness", encoding="utf-8")
    manifest = tmp_path / "docs/copy-manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    fixture_hash = hashlib.sha256(fixture.read_bytes()).hexdigest()
    manifest_hash = hashlib.sha256(manifest.read_bytes()).hexdigest()
    bundle = "sha256:" + "0" * 64
    labels = ("canonical_codex_bundle", "kimi_routes", "manifest_reviewed_hash", "required_files",
              "routes", "runtime", "recipe_index", "copies", "tests", "startup", "audit",
              "codemap", "canonical_codemap")
    checks = dict.fromkeys(("tests",) if release_checks_missing else labels, True)
    checks["tests"] = not release_failure

    def fake_run(command, **kwargs):
        assert kwargs["cwd"] == tmp_path
        assert kwargs["capture_output"] is True
        calls.append(command)
        kind = command[4]
        if kind == "test":
            result = {"schema": 1, "ok": True, "agent": "source",
                      "runs": [{"returncode": 0, "command": [secret],
                                "stdout": pytest_text if pytest_text is not None else
                                "=== 21 passed, 4 skipped, 2 warnings, 5 subtests passed in 1.00s ===\n",
                                "stderr": secret}]}
        elif kind == "release":
            if invalid_release:
                return subprocess.CompletedProcess(command, 1, "not JSON", secret)
            result = {"schema": 1, "ok": not release_failure, "agent": "codex",
                      "counts": {key: {"run": 3, "skipped": 0}
                                 for key in ("common", "printable", "figkit")},
                      "checks": checks, "diagnostic": secret,
                      "bundle_version": bundle, "copy_manifest_sha256": manifest_hash}
        elif kind == "golden":
            output = Path(command[command.index("--out") + 1])
            reports = {}
            for agent in ("codex", "kimi"):
                if golden_agent_missing and agent == "kimi":
                    break
                folder = tmp_path if outside_report and agent == "kimi" else output / agent
                folder.mkdir(parents=True, exist_ok=True)
                report_path = folder / "report.json"
                passed = 4 if golden_failure and agent == "kimi" else 6
                ok = passed == 6
                detailed = {"schema": 2, "agent": agent, "passed": passed, "total": 6, "ok": ok,
                            "bundle_version": "sha256:" + "1" * 64 if bundle_changed else bundle,
                            "fixture_sha256": fixture_hash,
                            "cases": {str(i): {"status": "pass" if i < passed else "fail"}
                                      for i in range(6)}, "diagnostic": secret}
                if agent == "kimi" and kimi_digest_missing:
                    del detailed["bundle_version"]
                report_path.write_text(json.dumps(detailed), encoding="utf-8")
                reports[agent] = {"report": str(report_path), "passed": passed, "total": 6,
                                  "ok": ok, "returncode": int(not ok)}
            result = {"schema": 1, "ok": not golden_failure, "agents": reports}
        else:
            raise AssertionError(f"Unexpected command {kind!r}")
        return subprocess.CompletedProcess(command, int(not result["ok"]), json.dumps(result), "")

    monkeypatch.setattr(checker.subprocess, "run", fake_run)
    run = tmp_path / "run-local"
    run.mkdir()
    summary = checker.run_gate(tmp_path, run, tmp_path / "codex", timeout=40, write_codemap=True)
    assert [command[4] for command in calls] == ["test", "release", "golden"]
    assert calls[0][5:8] == ["--agent", "source", "--json"]
    assert "--write-codemap" in calls[1]
    assert "--write-codemap" not in calls[0] and "--write-codemap" not in calls[2]
    disk = (run / "summary.json").read_text(encoding="utf-8")
    assert json.loads(disk) == summary
    assert secret not in disk and str(tmp_path) not in disk
    return run, summary


def assert_report_integrity(run, report):
    path = run / report["path"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == report["sha256"]


def test_complete_gate_reports_counts_and_checksums(tmp_path, monkeypatch):
    run, summary = run_fixture(monkeypatch, tmp_path)
    assert summary["status"] == "passed"
    assert all(summary["consistency"].values())
    checks = summary["checks"]
    assert checks["canonical_pytest"]["counts"] == {"passed": 21, "skipped": 4, "subtests_passed": 5}
    assert checks["codex_release"]["counts"]["printable"] == {"run": 3, "skipped": 0}
    assert checks["golden"]["agents"]["codex"]["counts"] == {"passed": 6, "total": 6}
    for check in checks.values():
        assert_report_integrity(run, check["report"])
    for agent in checks["golden"]["agents"].values():
        assert_report_integrity(run, agent["report"])


def test_missing_agent_never_passes(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, golden_agent_missing=True)
    assert summary["status"] == "incomplete"
    assert summary["checks"]["golden"]["agents"]["kimi"]["status"] == "incomplete"


def test_failure_does_not_prevent_collection_of_other_evidence(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, release_failure=True, golden_failure=True)
    assert summary["status"] == "failed"
    checks = summary["checks"]
    assert checks["canonical_pytest"]["status"] == "passed"
    assert checks["codex_release"]["status"] == "failed"
    assert checks["golden"]["status"] == "failed"
    assert checks["golden"]["agents"]["kimi"]["counts"]["passed"] == 4


def test_unreadable_or_untrusted_report_stays_incomplete(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, invalid_release=True, outside_report=True)
    assert summary["status"] == "incomplete"
    assert summary["checks"]["codex_release"]["reason"] == "invalid_report"
    assert summary["checks"]["golden"]["agents"]["kimi"]["reason"] == "invalid_details"


def test_pytest_without_counts_stays_incomplete(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, pytest_text="Unrecognized output")
    assert summary["checks"]["canonical_pytest"]["status"] == "incomplete"
    assert summary["status"] == "incomplete"


def test_reports_from_different_installed_bundles_are_not_a_complete_run(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, bundle_changed=True)
    assert summary["status"] == "incomplete"
    assert summary["consistency"]["same_codex_bundle"] is False


def test_no_pass_without_every_release_check_and_kimi_fingerprint(tmp_path, monkeypatch):
    _, summary = run_fixture(monkeypatch, tmp_path, release_checks_missing=True, kimi_digest_missing=True)
    assert summary["status"] == "incomplete"
    assert summary["checks"]["codex_release"]["status"] == "incomplete"
    assert summary["checks"]["golden"]["agents"]["kimi"]["status"] == "incomplete"
