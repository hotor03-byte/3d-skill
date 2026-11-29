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
