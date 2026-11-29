#!/usr/bin/env python3
"""Privacy-preserving local measurements for the 3D skill."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
from pathlib import Path

SCHEMA = "3d-tool-result/v1"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG = ROOT / "telemetry" / "events.jsonl"
USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    cyr = sum(1 for char in text if "\u0400" <= char <= "\u04ff")
    asc = sum(1 for char in text if ord(char) < 128)
    return max(1, int(cyr * 0.55 + asc * 0.37 + (len(text) - cyr - asc) * 1.15))


def compact_json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def emit(tool: str, summary: dict, artifacts: list | None = None, metrics: dict | None = None,
         log: str | None = None) -> None:
    print(compact_json({
        "schema": SCHEMA,
        "tool": tool,
        "status": "ok",
        "summary": summary,
        "artifacts": artifacts or [],
        "metrics": metrics or {},
        "log": log,
    }))


def evidence_fields(level: str, tool_path: Path, input_sha256: str | None,
                    assumptions: list[str] | None = None, **environment: str) -> dict:
    if level not in {"PROVEN", "MEASURED", "HEURISTIC"}:
        raise ValueError(f"invalid evidence level: {level}")
    return {"evidence_level": level, "input_sha256": input_sha256,
            "tool_version": "sha256:" + sha256(tool_path),
            "environment": {"python": sys.version.split()[0], **environment},
            "assumptions": assumptions or [], "physical_verification": "pending"}


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def sha256(path: Path, *, max_bytes: int | None = None) -> str:
    digest = hashlib.sha256()
    total = 0
    chunk_size = 1024 * 1024
    with path.open("rb") as handle:
        while block := handle.read(chunk_size if max_bytes is None else min(chunk_size, max_bytes - total + 1)):
            total += len(block)
            if max_bytes is not None and total > max_bytes:
                raise ValueError("Файл превысил лимит размера при чтении")
            digest.update(block)
    return digest.hexdigest()


def measure(paths: list[str]) -> dict:
    files = []
    for raw in paths:
        path = Path(raw).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"not a file: {path}")
        text = read_text(path)
        files.append({
            "path": str(path),
            "bytes": path.stat().st_size,
            "tokens_est": count_tokens(text),
            "sha256": sha256(path),
        })
    return {
        "files": files,
        "totals": {
            "files": len(files),
            "bytes": sum(item["bytes"] for item in files),
            "tokens_est": sum(item["tokens_est"] for item in files),
        },
        "estimate": True,
        "method": "cyr*0.55 + ascii*0.37 + other*1.15",
    }


def number(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value


def load_usage(path: str | None) -> dict:
    if not path:
        return {}
    data = json.loads(read_text(Path(path).expanduser()))
    if not isinstance(data, dict):
        raise ValueError("usage JSON must be an object")
    usage = {}
    for key in USAGE_KEYS:
        if key in data and data[key] is not None:
            usage[key] = number(data[key], key)
    if not usage:
        raise ValueError("usage JSON has no recognized token fields")
    return usage


def load_prices(path: str | None) -> dict:
    if not path:
        return {}
    data = json.loads(read_text(Path(path).expanduser()))
    if not isinstance(data, dict):
        raise ValueError("price JSON must be an object")
    prices = {}
    for key in ("input", "cached_input", "cache_write", "output"):
        if key in data:
            value = float(data[key])
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"price {key} must be finite and non-negative")
            prices[key] = value
    currency = data.get("currency")
    if currency is not None:
        if not isinstance(currency, str) or not currency.strip():
            raise ValueError("price currency must be a non-empty string")
        prices["currency"] = currency.strip()
    return prices


def calculate_cost(usage: dict, prices: dict) -> tuple[float, str]:
    currency = prices.get("currency")
    if not currency:
        raise ValueError("price JSON must include currency")
    rates = ("input", "cached_input", "cache_write", "output")
    if any(rate not in prices for rate in rates):
        raise ValueError("price JSON must include input, cached_input, cache_write and output")
    input_total = usage.get("input_tokens", 0)
    cached = usage.get("cached_tokens", 0)
    cache_write = usage.get("cache_write_tokens", 0)
    if cached + cache_write > input_total:
        raise ValueError("cached_tokens + cache_write_tokens exceeds input_tokens")
    regular = input_total - cached - cache_write
    output = usage.get("output_tokens", 0)
    cost = (
        regular * prices["input"]
        + cached * prices["cached_input"]
        + cache_write * prices["cache_write"]
        + output * prices["output"]
    ) / 1_000_000
    return round(cost, 10), currency


def event_from_args(args) -> dict:
    usage = load_usage(args.usage_file)
    cost = None
    currency = args.currency
    if args.price_file:
        if not usage:
            raise ValueError("--price-file requires --usage-file")
        cost, currency = calculate_cost(usage, load_prices(args.price_file))
    elif args.cost is not None:
        cost = float(args.cost)
        if not math.isfinite(cost) or cost < 0:
            raise ValueError("--cost must be finite and non-negative")
        if not currency:
            raise ValueError("--currency is required with --cost")
    duration_ms = None
    if args.duration_ms is not None:
        duration_ms = float(args.duration_ms)
        if not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError("--duration-ms must be finite and non-negative")
    event = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "agent": args.agent,
        "task_id": args.task_id,
        "tool": args.tool,
        "status": args.status,
        "duration_ms": duration_ms,
        "usage": usage,
        "usage_source": "reported" if usage else "none",
        "cost": cost,
        "currency": currency,
    }
    return event


def append_event(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (compact_json(event) + "\n").encode("utf-8")
    with path.open("ab") as handle:
        handle.write(payload)
        handle.flush()


def read_events(path: Path) -> tuple[list[dict], int]:
    events = []
    invalid = 0
    with path.open("r", encoding="utf-8-sig") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("event must be an object")
                events.append(event)
            except (ValueError, json.JSONDecodeError):
                invalid += 1
    return events, invalid


def summary(path: Path) -> dict:
    if not path.is_file():
        return {
            "events": 0,
            "invalid_lines": 0,
            "by_agent": {},
            "by_tool": {},
            "by_status": {},
            "duration_ms_total": 0,
            "reported_usage_events": 0,
            "usage_totals": {key: 0 for key in USAGE_KEYS},
            "cost_totals": {},
        }
    events, invalid = read_events(path)
    by_agent: dict[str, int] = {}
    by_tool: dict[str, int] = {}
    by_status: dict[str, int] = {}
    durations = []
    usage_totals = {key: 0 for key in USAGE_KEYS}
    usage_events = 0
    costs: dict[str, float] = {}
    for event in events:
        agent = str(event.get("agent", "unknown"))
        tool = str(event.get("tool", "unknown"))
        status = str(event.get("status", "unknown"))
        by_agent[agent] = by_agent.get(agent, 0) + 1
        by_tool[tool] = by_tool.get(tool, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        duration = event.get("duration_ms")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
            durations.append(float(duration))
        usage = event.get("usage")
        if isinstance(usage, dict) and usage:
            usage_events += 1
            for key in USAGE_KEYS:
                value = usage.get(key, 0)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    usage_totals[key] += value
        cost = event.get("cost")
        currency = event.get("currency")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0 and currency:
            costs[currency] = costs.get(currency, 0.0) + float(cost)
    return {
        "events": len(events),
        "invalid_lines": invalid,
        "by_agent": by_agent,
        "by_tool": by_tool,
        "by_status": by_status,
        "duration_ms_total": round(sum(durations), 3),
        "duration_ms_avg": round(sum(durations) / len(durations), 3) if durations else None,
        "reported_usage_events": usage_events,
        "usage_totals": usage_totals,
        "cost_totals": {currency: round(value, 10) for currency, value in sorted(costs.items())},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    measure_parser = sub.add_parser("measure", help="measure local text files")
    measure_parser.add_argument("paths", nargs="+")

    record_parser = sub.add_parser("record", help="append a privacy-safe telemetry event")
    record_parser.add_argument("--agent", required=True)
    record_parser.add_argument("--tool", required=True)
    record_parser.add_argument("--status", choices=("ok", "failed", "cached"), required=True)
    record_parser.add_argument("--task-id")
    record_parser.add_argument("--duration-ms", type=float)
    record_parser.add_argument("--usage-file")
    record_parser.add_argument("--price-file")
    record_parser.add_argument("--cost", type=float)
    record_parser.add_argument("--currency")
    record_parser.add_argument("--log-file", default=str(DEFAULT_LOG))

    summary_parser = sub.add_parser("summary", help="summarize telemetry")
    summary_parser.add_argument("--log-file", default=str(DEFAULT_LOG))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "measure":
            result = measure(args.paths)
            emit("efficiency.measure", result["totals"], artifacts=result["files"], metrics={
                "estimate": True,
                "method": result["method"],
            })
        elif args.command == "record":
            event = event_from_args(args)
            path = Path(args.log_file).expanduser().resolve()
            append_event(path, event)
            emit("efficiency.record", {"log": str(path)}, metrics={"usage_source": event["usage_source"]}, log=str(path))
        else:
            path = Path(args.log_file).expanduser().resolve()
            result = summary(path)
            emit("efficiency.summary", result, log=str(path) if path.is_file() else None)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(compact_json({
            "schema": SCHEMA,
            "tool": f"efficiency.{args.command}",
            "status": "failed",
            "summary": {"error": str(exc)},
            "artifacts": [],
            "metrics": {},
            "log": None,
        }), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
