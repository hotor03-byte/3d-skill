"""Compare route choices for synthetic requests. This is separate from golden artifact tests."""

from __future__ import annotations

import argparse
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
        if not isinstance(key[0], str) or type(key[1]) is not int or key not in expected or key in seen:
            raise ValueError(f"Лишнее или повторное наблюдение: {key!r}")
        if "error" in row and row["error"] not in ERROR_CODES:
            raise ValueError(f"Недопустимый код ошибки для {key[0]}")
        if "error" not in row and not valid_choice(row):
            raise ValueError(f"Некорректный ответ для {key[0]}")
        seen[key] = row

    counts = dict.fromkeys(("correct", "wrong_route", "false_activation", "missed_activation",
                            "critical_false_activations", "missing", "unavailable"), 0)
    details = []
    for key, case in expected.items():
        row = seen.get(key)
        wanted = case["routes"]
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
    return {"expected_runs": len(expected), **counts, "ok": counts["correct"] == len(expected),
            "details": details}


def prompt_for(case: dict) -> str:
    return (
        "Проверка выбора рабочего процесса. Укажи маршрут, который ты выбрал бы для "
        "запроса ниже по доступным навыкам и их описаниям. Ничего не создавай, "
        "не меняй и не запускай. Не открывай файлы и личную память. "
        "Верни только JSON: skill = true, если выбрал установленный навык 3D-печати; "
        "routes = разделы для запрошенного действия в порядке работы, "
        "допустимы reference, cad, figurine, print, maintenance. Учти разбор входного фото, видео или чертежа, если они нужны, и опусти последующие проверки, если их не просили. "
        "Для запроса вне этого навыка верни skill=false и routes=[].\n\n"
        f'Запрос пользователя:\n{case["prompt"]}'
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("codex", "kimi"))
    parser.add_argument("--prompt", metavar="ID", help="только вывести вымышленный запрос")
    parser.add_argument("--observations", type=Path, help="JSON-список ответов реальных запусков")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", type=Path)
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
                  "evidence": "declared_route", "runs": args.runs, **score(cases, rows, args.runs)}
        if args.out:
            args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "details"}, ensure_ascii=False))
        return 0 if report["ok"] else 1
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
