import pytest

from skill_routing_eval import load_cases, score


def test_corpus_covers_all_routes_and_near_misses():
    cases = load_cases()
    assert {"cad", "figurine", "print", "maintenance", "reference"} <= {
        route for case in cases for route in case["routes"]
    }
    assert {"explicit", "implicit", "contextual", "negative", "near_miss"} <= {
        case["kind"] for case in cases
    }


def test_scores_wrong_routes_false_activations_and_absent_runs():
    cases = [
        {"id": "photo", "routes": ["reference", "figurine"], "critical": False},
        {"id": "illustration", "routes": [], "critical": True},
    ]
    seen = [
        {"case": "photo", "attempt": 1, "routes": ["reference", "figurine"], "skill": True},
        {"case": "photo", "attempt": 2, "routes": ["reference", "cad"], "skill": True},
        {"case": "illustration", "attempt": 1, "routes": ["figurine"], "skill": True},
    ]
    result = score(cases, seen, runs=2)
    assert result["correct"] == 1
    assert result["wrong_route"] == 1
    assert result["critical_false_activations"] == 1
    assert result["missing"] == 1
    assert result["ok"] is False


def test_distinguishes_unavailable_evidence_and_rejects_duplicate_attempts():
    cases = [{"id": "one", "routes": ["cad"], "critical": False}]
    seen = [{"case": "one", "attempt": 1, "error": "runtime_unavailable"}]
    assert score(cases, seen, runs=1)["unavailable"] == 1
    with pytest.raises(ValueError, match="one"):
        score(cases, seen * 2, runs=1)



def test_only_fixed_error_codes_are_accepted():
    cases = [{"id": "one", "routes": ["cad"], "critical": False}]
    with pytest.raises(ValueError, match="one"):
        score(cases, [{"case": "one", "attempt": 1, "error": "provider detail"}], runs=1)

def test_observations_reject_extra_fields_and_keep_order_semantics():
    cases = [{"id": "one", "routes": ["reference", "cad"], "critical": False}]
    row = {"case": "one", "attempt": 1, "routes": ["cad", "reference"], "skill": True}
    assert score(cases, [row], runs=1)["wrong_route"] == 1
    with pytest.raises(ValueError, match="one"):
        score(cases, [{**row, "raw_trace": "ignored before the change"}], runs=1)
    with pytest.raises(ValueError, match="one"):
        score(cases, [{**row, "error": "timeout"}], runs=1)


def test_cli_hashes_suite_and_preserves_order_independent_metrics(tmp_path, capsys):
    import hashlib
    import json

    from skill_routing_eval import CORPUS, main

    observations = tmp_path / "observations.json"
    row = {"case": "figure-illustration", "attempt": 1, "routes": [], "skill": False}
    observations.write_text(json.dumps([row]), encoding="utf-8")
    output = tmp_path / "report.json"
    skill = tmp_path / "SKILL.md"
    skill.write_text("test skill entry", encoding="utf-8")
    argv = ["--agent", "codex", "--case", row["case"], "--observations", str(observations),
            "--out", str(output), "--skill-entry", str(skill)]
    assert main(argv) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["evidence"] == "declared_route"
    assert report["fingerprints"]["corpus_sha256"] == hashlib.sha256(CORPUS.read_bytes()).hexdigest()
    assert report["fingerprints"]["skill_entry_sha256"] == hashlib.sha256(skill.read_bytes()).hexdigest()
    assert len(report["fingerprints"]["prompt_template_sha256"]) == 64
    assert report["rates"]["activation_precision"] is None
    assert str(skill) not in capsys.readouterr().out


def test_activation_recall_counts_unavailable_positive_attempts():
    cases = [{"id": "one", "routes": ["cad"], "critical": False}]
    observations = [
        {"case": "one", "attempt": 3, "error": "runtime_unavailable"},
        {"case": "one", "attempt": 1, "routes": ["cad"], "skill": True},
    ]
    result = score(cases, observations, runs=3)
    assert result["rates"]["activation_recall"] == pytest.approx(1 / 3)
    assert result["rates"]["activation_precision"] == 1
    assert result["rates"]["failed_attempt_rate"] == pytest.approx(2 / 3)
