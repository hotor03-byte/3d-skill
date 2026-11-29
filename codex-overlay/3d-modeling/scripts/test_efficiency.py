"""Privacy-safe measurement and telemetry tests using only the standard library."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from efficiency import (
    append_event,
    calculate_cost,
    count_tokens,
    event_from_args,
    load_usage,
    measure,
    read_events,
    summary,
)


SCRIPT = Path(__file__).with_name("efficiency.py")


class EfficiencyTests(unittest.TestCase):
    def test_token_estimate_is_nonnegative_and_nonempty_text_counts(self):
        self.assertEqual(count_tokens(""), 0)
        self.assertGreaterEqual(count_tokens("ё"), 1)
        self.assertGreater(count_tokens("hello world"), count_tokens("hello"))

    def test_measure_reports_hash_without_file_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "brief.md"
            path.write_text("Привет, мир", encoding="utf-8")
            result = measure([str(path)])
        item = result["files"][0]
        self.assertEqual(item["bytes"], len("Привет, мир".encode("utf-8")))
        self.assertEqual(item["sha256"], hashlib.sha256("Привет, мир".encode("utf-8")).hexdigest())
        self.assertNotIn("text", item)
        self.assertTrue(result["estimate"])

    def test_usage_requires_real_nonnegative_integers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "usage.json"
            path.write_text(json.dumps({"input_tokens": 10, "cached_tokens": 3}), encoding="utf-8")
            self.assertEqual(load_usage(str(path)), {"input_tokens": 10, "cached_tokens": 3})
            for value in (True, 1.5, -1):
                path.write_text(json.dumps({"input_tokens": value}), encoding="utf-8")
                with self.subTest(value=value), self.assertRaises(ValueError):
                    load_usage(str(path))

    def test_cost_uses_only_explicit_usage_and_prices(self):
        usage = {"input_tokens": 1_000_000, "cached_tokens": 400_000,
                 "cache_write_tokens": 100_000, "output_tokens": 200_000}
        prices = {"input": 2, "cached_input": 0.2, "cache_write": 2.5,
                  "output": 8, "currency": "USD"}
        self.assertEqual(calculate_cost(usage, prices), (2.93, "USD"))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            calculate_cost({"input_tokens": 1, "cached_tokens": 2}, prices)

    def test_event_has_no_prompt_command_or_environment_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            usage = Path(temp) / "usage.json"
            usage.write_text('{"input_tokens":100,"output_tokens":20}', encoding="utf-8")
            args = argparse.Namespace(
                usage_file=str(usage), price_file=None, cost=None, currency=None,
                duration_ms=12.5, agent="codex", task_id=None, tool="run_stage", status="ok")
            event = event_from_args(args)
        self.assertEqual(set(event), {
            "ts", "agent", "task_id", "tool", "status", "duration_ms", "usage",
            "usage_source", "cost", "currency",
        })
        self.assertEqual(event["usage_source"], "reported")

    def test_append_summary_and_invalid_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            append_event(path, {"agent": "codex", "tool": "run_stage", "status": "ok",
                                "duration_ms": 10, "usage": {"input_tokens": 100}, "cost": None})
            append_event(path, {"agent": "kimi", "tool": "efficiency.measure", "status": "cached",
                                "duration_ms": 5, "usage": {}, "cost": 0.25, "currency": "USD"})
            with path.open("a", encoding="utf-8") as stream:
                stream.write("not-json\n")
            events, invalid = read_events(path)
            result = summary(path)
        self.assertEqual(len(events), 2)
        self.assertEqual(invalid, 1)
        self.assertEqual(result["events"], 2)
        self.assertEqual(result["by_agent"], {"codex": 1, "kimi": 1})
        self.assertEqual(result["duration_ms_total"], 15)
        self.assertEqual(result["usage_totals"]["input_tokens"], 100)
        self.assertEqual(result["cost_totals"], {"USD": 0.25})

    def test_cli_emits_contract_and_sanitized_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "brief.md"
            path.write_text("brief", encoding="utf-8")
            good = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPT), "measure", str(path)],
                capture_output=True, text=True, encoding="utf-8")
            bad = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPT), "measure", str(path) + ".missing"],
                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads(good.stdout)["schema"], "3d-tool-result/v1")
        self.assertEqual(bad.returncode, 2)
        failure = json.loads(bad.stderr)
        self.assertEqual(failure["status"], "failed")
        self.assertEqual(failure["tool"], "efficiency.measure")


if __name__ == "__main__":
    unittest.main(verbosity=2)
