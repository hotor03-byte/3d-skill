"""Compare route choices for synthetic requests. This is separate from golden artifact tests."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

CORPUS = Path(__file__).with_name("skill_routing_cases.json")
ROUTES = ["reference", "cad", "figurine", "print", "maintenance"]
KINDS = {"explicit", "implicit", "contextual", "negative", "near_miss"}
ERROR_CODES = ("runtime_unavailable", "timeout", "invalid_response", "tool_access_unavailable", "not_run")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_cases(path: Path = CORPUS) -> list[dict]:
    cases = read_json(path)
    if not isinstance(cases, list) or not cases:
        raise ValueError("Набор запросов должен быть непустым списком")
    ids = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("Каждый запрос должен быть объектом")
        name = case.get("id")
        routes = case.get("routes")
        if (not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_-]+", name) or name in ids
                or case.get("kind") not in KINDS or not isinstance(routes, list)
                or any(route not in ROUTES for route in routes) or len(routes) != len(set(routes))
                or not isinstance(case.get("prompt"), str) or not case["prompt"].strip()
                or type(case.get("critical")) is not bool or (case["critical"] and routes)):
            raise ValueError(f"Некорректный запрос: {name!r}")
        ids.add(name)
    return cases


def valid_choice(row: dict) -> bool:
    routes = row.get("routes")
    return (type(row.get("skill")) is bool and isinstance(routes, list)
            and all(route in ROUTES for route in routes)
            and len(routes) == len(set(routes)) and (row["skill"] or not routes))


def score(cases: list[dict], observations: list[dict], runs: int) -> dict:
    expected = {(case["id"], attempt): case for case in cases for attempt in range(1, runs + 1)}
    seen = {}
    if not isinstance(observations, list):
        raise ValueError("Наблюдения должны быть списком")
    for row in observations:
        if not isinstance(row, dict):
            raise ValueError("Каждое наблюдение должно быть объектом")
        key = (row.get("case"), row.get("attempt"))
        if not isinstance(key[0], str) or type(key[1]) is not int or key not in expected:
            raise ValueError("Наблюдение содержит неизвестный ID случая или номер попытки")
        if key in seen:
            raise ValueError(f"Повторное наблюдение для {key[0]}")
        if "error" in row:
            if set(row) != {"case", "attempt", "error"} or row["error"] not in ERROR_CODES:
                raise ValueError(f"Некорректная запись об ошибке для {key[0]}")
        elif set(row) != {"case", "attempt", "routes", "skill"} or not valid_choice(row):
            raise ValueError(f"Некорректный ответ для {key[0]}")
        seen[key] = row

    counts = dict.fromkeys(("correct", "wrong_route", "false_activation", "missed_activation",
                            "critical_false_activations", "missing", "unavailable"), 0)
    details = []
    true_activations = 0
    for key, case in expected.items():
        row = seen.get(key)
        wanted = case["routes"]
        if row and row.get("skill") and wanted:
            true_activations += 1
        if row is None:
            verdict = "missing"
        elif "error" in row:
            verdict = "unavailable"
        elif row["skill"] and not wanted:
            verdict = "false_activation"
            counts["critical_false_activations"] += int(case["critical"])
        elif not row["skill"] and wanted:
            verdict = "missed_activation"
        elif row["routes"] != wanted:
            verdict = "wrong_route"
        else:
            verdict = "correct"
        counts[verdict] += 1
        details.append({"case": key[0], "attempt": key[1], "expected": wanted,
                        "observed": row.get("routes") if row else None, "verdict": verdict,
                        **({"error": row["error"]} if row and "error" in row else {})})
    total = len(expected)
    rates = {
        "activation_precision": _ratio(true_activations, true_activations + counts["false_activation"]),
        "activation_recall": _ratio(true_activations, sum(bool(case["routes"]) for case in expected.values())),
        "wrong_route_rate": _ratio(counts["wrong_route"], true_activations),
        "failed_attempt_rate": _ratio(total - counts["correct"], total),
    }
    return {"expected_runs": total, **counts, "ok": counts["correct"] == total,
            "rates": rates, "details": details}


def _ratio(count: int, total: int) -> float | None:
    return count / total if total else None


PROMPT_TEMPLATE = (
    "Проверка выбора рабочего процесса. Укажи маршрут, который ты выбрал бы для "
    "запроса ниже по доступным навыкам и их описаниям. Ничего не создавай, "
    "не меняй и не запускай. Не открывай файлы и личную память. "
    "Верни только JSON: skill = true, если выбрал установленный навык 3D-печати; "
    "routes = разделы для запрошенного действия в порядке работы, "
    "допустимы reference, cad, figurine, print, maintenance. Учти разбор входного фото, видео "
    "или чертежа, если они нужны, и опусти последующие проверки, если их не просили. "
    "Для запроса вне этого навыка верни skill=false и routes=[].\n\n"
    "Запрос пользователя:\n{request}"
)


def prompt_for(case: dict) -> str:
    return PROMPT_TEMPLATE.format(request=case["prompt"])


def _fingerprints(observations: list[dict], skill_entry: Path | None,
                  bundle_report: Path | None) -> dict:
    bundle = None
    if bundle_report is not None:
        report = read_json(bundle_report)
        version = report.get("skill_version") if isinstance(report, dict) else None
        if not isinstance(version, str) or not re.fullmatch(r"(?:sha256:)?[a-fA-F0-9]{64}", version):
            raise ValueError("В отчёте doctor нет отпечатка комплекта skill_version")
        bundle = version.removeprefix("sha256:").lower()
    canonical_rows = sorted(observations, key=lambda row: (row["case"], row["attempt"]))
    serialized = json.dumps(canonical_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "corpus_sha256": hashlib.sha256(CORPUS.read_bytes()).hexdigest(),
        "prompt_template_sha256": hashlib.sha256(PROMPT_TEMPLATE.encode("utf-8")).hexdigest(),
        "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "observations_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        "skill_entry_sha256": hashlib.sha256(skill_entry.read_bytes()).hexdigest() if skill_entry else None,
        "bundle_sha256": bundle,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("codex", "kimi"))
    parser.add_argument("--prompt", metavar="ID", help="только вывести вымышленный запрос")
    parser.add_argument("--observations", type=Path, help="JSON-список ответов реальных запусков")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--skill-entry", type=Path, help="локальный SKILL.md для хэша")
    parser.add_argument("--bundle-report", type=Path, help="существующий JSON из skill_health.py doctor")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs должен быть положительным")
    try:
        cases = load_cases()
        if args.prompt:
            match = next((case for case in cases if case["id"] == args.prompt), None)
            if match is None:
                raise ValueError(f"Неизвестный запрос: {args.prompt}")
            print(prompt_for(match))
            return 0
        if args.agent is None or args.observations is None:
            parser.error("для оценки передай --agent и --observations")
        if args.case:
            cases = [case for case in cases if case["id"] in args.case]
            missing_ids = set(args.case) - {case["id"] for case in cases}
            if missing_ids:
                raise ValueError(f"Неизвестные запросы: {', '.join(sorted(missing_ids))}")
        rows = read_json(args.observations)
        report = {"schema": "3d-skill-eval/v1", "agent": args.agent,
                  "evidence": "declared_route", "runs": args.runs,
                  **score(cases, rows, args.runs),
                  "fingerprints": _fingerprints(rows, args.skill_entry, args.bundle_report),
                  "environment": {"evaluation_python": sys.version.split()[0]}}
        if args.out:
            args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "details"}, ensure_ascii=False))
        return 0 if report["ok"] else 1
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
