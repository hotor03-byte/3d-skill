"""Run the repository, installed Codex and golden checks in one evidence directory."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


PYTEST_OUTCOMES = re.compile(r"\b(\d+) (subtests passed|passed|failed|skipped|deselected|xfailed|xpassed|errors?)\b")
PYTEST_TIME = re.compile(r"\bin \d+(?:\.\d+)?s\b")
EXPECTED_RELEASE_SUITES = ("common", "printable", "figkit")
EXPECTED_RELEASE_CHECKS = (
    "canonical_codex_bundle", "kimi_routes", "manifest_reviewed_hash", "required_files", "routes",
    "runtime", "recipe_index", "copies", "tests", "startup", "audit", "codemap", "canonical_codemap",
)
AGENTS = ("codex", "kimi")
SCHEMA = "3d-release-evidence/v1"
DIGEST = re.compile(r"[a-f0-9]{64}")


def _artifact(path: Path, folder: Path) -> dict:
    return {"path": path.relative_to(folder).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _incomplete(reason: str) -> dict:
    return {"status": "incomplete", "reason": reason}


def _overall(results) -> str:
    statuses = {result["status"] for result in results}
    if "failed" in statuses:
        return "failed"
    return "passed" if statuses == {"passed"} else "incomplete"


def _counter(value) -> bool:
    return type(value) is int and value >= 0


def _digest(value, prefix: str = "") -> str | None:
    if isinstance(value, str) and value.startswith(prefix) and DIGEST.fullmatch(value[len(prefix):]):
        return value
    return None


def _pytest(report: dict, returncode: int) -> dict:
    runs = report.get("runs")
    if (report.get("schema") != 1 or report.get("agent") != "source"
            or type(report.get("ok")) is not bool or not isinstance(runs, list)
            or len(runs) != 1 or not isinstance(runs[0], dict)):
        return _incomplete("invalid_pytest_result")
    run = runs[0]
    stdout = run.get("stdout")
    if not isinstance(stdout, str) or not _counter(run.get("returncode")):
        return _incomplete("invalid_pytest_result")
    # Look at the terminal totals line, rather than numbers printed by test bodies.
    counts = {}
    for line in reversed(stdout.splitlines()):
        if PYTEST_TIME.search(line):
            counts = {("errors" if name == "error" else name.replace(" ", "_")): int(value)
                      for value, name in PYTEST_OUTCOMES.findall(line)}
            if counts:
                break
    if counts.get("failed", 0) or counts.get("errors", 0):
        return {"status": "failed", "counts": counts}
    if not counts.get("passed"):
        reason = "pytest_unavailable" if run["returncode"] == 127 else "missing_pytest_counts"
        return {**_incomplete(reason), "counts": counts}
    passed = returncode == run["returncode"] == 0 and report["ok"]
    return {"status": "passed" if passed else "failed", "counts": counts}


def _release(report: dict, returncode: int) -> dict:
    suites = report.get("counts")
    checks = report.get("checks")
    if (report.get("schema") != 1 or report.get("agent") != "codex"
            or type(report.get("ok")) is not bool or not isinstance(suites, dict)
            or not isinstance(checks, dict) or not checks
            or any(type(ok) is not bool for ok in checks.values())):
        return _incomplete("invalid_release_result")
    counts = {}
    for label in EXPECTED_RELEASE_SUITES:
        values = suites.get(label)
        if isinstance(values, dict):
            ran, skipped = values.get("run"), values.get("skipped")
            if _counter(ran) and _counter(skipped) and ran > skipped:
                counts[label] = {"run": ran, "skipped": skipped}
    result = {"counts": counts,
              "failed_checks": [name for name in EXPECTED_RELEASE_CHECKS if checks.get(name) is False],
              "bundle_sha256": _digest(report.get("bundle_version"), "sha256:"),
              "copy_manifest_sha256": _digest(report.get("copy_manifest_sha256"))}
    if returncode or not report["ok"] or not all(checks.values()):
        return {"status": "failed", **result}
    if set(EXPECTED_RELEASE_CHECKS) - checks.keys():
        return {**_incomplete("missing_release_checks"), **result}
    if len(counts) != len(EXPECTED_RELEASE_SUITES):
        return {**_incomplete("missing_release_counts"), **result}
    if result["bundle_sha256"] is None or result["copy_manifest_sha256"] is None:
        return {**_incomplete("missing_release_fingerprint"), **result}
    return {"status": "passed", **result}


def _golden_agent(info, agent: str, folder: Path) -> dict:
    if not isinstance(info, dict) or not isinstance(info.get("report"), str):
        return _incomplete("missing_details")
    try:
        path = Path(info["report"]).resolve()
        if path.name != "report.json" or not path.is_relative_to(folder / "golden"):
            return _incomplete("invalid_details")
        report = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, RuntimeError, ValueError):
        return _incomplete("invalid_details")
    if not isinstance(report, dict):
        return _incomplete("invalid_details")
    passed, total = report.get("passed"), report.get("total")
    cases = report.get("cases")
    if (report.get("schema") != 2 or report.get("agent") != agent
            or not _counter(passed) or not _counter(total) or not 0 <= passed <= total or not total
            or passed != info.get("passed") or total != info.get("total")
            or type(info.get("ok")) is not bool or not _counter(info.get("returncode"))
            or type(report.get("ok")) is not bool or not isinstance(cases, dict) or len(cases) != total):
        return _incomplete("invalid_details")
    if any(not isinstance(case, dict) or case.get("status") not in ("pass", "fail")
           for case in cases.values()):
        return _incomplete("invalid_details")
    if sum(case["status"] == "pass" for case in cases.values()) != passed:
        return _incomplete("invalid_details")
    ok = report["ok"] and info["ok"] and passed == total and info["returncode"] == 0
    result = {"report": _artifact(path, folder), "counts": {"passed": passed, "total": total},
              "bundle_sha256": _digest(report.get("bundle_version"), "sha256:"),
              "fixture_sha256": _digest(report.get("fixture_sha256"))}
    if ok and (result["bundle_sha256"] is None or result["fixture_sha256"] is None):
        return {**_incomplete("missing_golden_fingerprint"), **result}
    return {"status": "passed" if ok else "failed", **result}


def _golden(report: dict, returncode: int, folder: Path) -> dict:
    reports = report.get("agents")
    if not isinstance(reports, dict):
        reports = {}
    agents = {name: _golden_agent(reports.get(name), name, folder) for name in AGENTS}
    status = _overall(agents.values())
    if status == "passed":
        if report.get("schema") != 1 or type(report.get("ok")) is not bool:
            status = "incomplete"
        elif returncode or not report["ok"]:
            status = "failed"
    return {"status": status, "agents": agents}


def _collect(command: list[str], repo: Path, folder: Path, filename: str) -> tuple[dict | None, dict]:
    try:
        completed = subprocess.run(
            command, cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, check=False,
        )
    except OSError:
        return None, _incomplete("command_unavailable")
    details = {"exit_code": completed.returncode}
    try:
        report = json.loads(completed.stdout)
        if not isinstance(report, dict):
            raise ValueError("Expected JSON object")
    except ValueError:
        diagnostic = folder / f"{filename}.log"
        diagnostic.write_text(completed.stderr + "\n" + completed.stdout, encoding="utf-8")
        return None, {**_incomplete("invalid_report"), **details,
                      "diagnostic": _artifact(diagnostic, folder)}
    path = folder / f"{filename}.json"
    path.write_text(completed.stdout, encoding="utf-8", newline="\n")
    return report, {**details, "report": _artifact(path, folder)}


def run_gate(repo: Path, output: Path, codex_root: Path, *, timeout: int,
             write_codemap: bool = False) -> dict:
    source = repo / "3d-print-bambu/scripts/skill_health.py"
    installed = codex_root / "scripts/skill_health.py"
    python = [sys.executable, "-X", "utf8"]
    base_args = ["--json", "--timeout", str(timeout)]
    canonical = [*python, str(source), "test", "--agent", "source", *base_args]
    release = [*python, str(installed), "release", *base_args]
    if write_codemap:
        release.append("--write-codemap")
    golden = [*python, str(installed), "golden", *base_args, "--out", str(output / "golden")]
    checks = {name: _incomplete("not_run") for name in ("canonical_pytest", "codex_release", "golden")}
    source_files = {
        "gate": Path(__file__),
        "source_health": source,
        "installed_health": installed,
        "golden_harness": repo / "tests/golden_3d.py",
        "copy_manifest": repo / "docs/copy-manifest.json",
    }
    fingerprints = {name: hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
                    for name, path in source_files.items()}
    summary = {"schema": SCHEMA, "status": "incomplete",
               "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "inputs_sha256": fingerprints, "checks": checks}
    summary_path = output / "summary.json"
    _write_json(summary_path, summary)
    stages = (
        ("canonical_pytest", canonical, _pytest),
        ("codex_release", release, _release),
        ("golden", golden, lambda report, code: _golden(report, code, output)),
    )
    for name, command, parse in stages:
        print(f"3d-release-evidence: {name}", file=sys.stderr, flush=True)
        raw, details = _collect(command, repo, output, name)
        result = {} if raw is None else parse(raw, details["exit_code"])
        checks[name] = {**details, **result}
        _write_json(summary_path, summary)
    summary["status"] = _overall(checks.values())
    if summary["status"] == "passed":
        release_result = checks["codex_release"]
        golden_agents = checks["golden"]["agents"]
        fixtures = fingerprints["golden_harness"]
        manifest = fingerprints["copy_manifest"]
        consistency = {
            "same_codex_bundle": bool(release_result["bundle_sha256"]
                                      and release_result["bundle_sha256"] == golden_agents["codex"]["bundle_sha256"]),
            "same_golden_harness": bool(fixtures
                                        and all(item["fixture_sha256"] == fixtures for item in golden_agents.values())),
            "same_copy_manifest": bool(manifest and release_result["copy_manifest_sha256"] == manifest),
        }
        summary["consistency"] = consistency
        if not all(consistency.values()):
            summary["status"] = "incomplete"
    summary["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write_json(summary_path, summary)
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="parent for the new evidence directory")
    parser.add_argument("--timeout", type=int, default=1800, help="timeout for the existing checks, in seconds")
    parser.add_argument("--write-codemap", action="store_true", help="pass through to installed Codex release")
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    repo = Path(__file__).resolve().parents[1]
    parent = args.out.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="release-", dir=parent))
    print(f"3d-release-evidence: {output / 'summary.json'}", file=sys.stderr, flush=True)
    try:
        result = run_gate(repo, output, Path.home() / ".codex/skills/3d-modeling",
                          timeout=args.timeout, write_codemap=args.write_codemap)
    except KeyboardInterrupt:
        return 130
    print(json.dumps({"status": result["status"], "summary": str(output / "summary.json")},
                     ensure_ascii=False))
    return {"passed": 0, "failed": 1, "incomplete": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
