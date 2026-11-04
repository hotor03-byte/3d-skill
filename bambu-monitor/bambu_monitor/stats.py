"""Статистика печати и наработка для счётчиков обслуживания."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from statistics import median

from .maintenance import DEFAULT_TASKS, Usage, all_statuses


def job_end(job: dict, now: float) -> float:
    if job.get("ended"):
        return float(job["ended"])
    if job.get("status") == "running":
        return now
    return float(job.get("last_seen") or job["started"])


def job_hours(job: dict, now: float) -> float:
    return max(0.0, job_end(job, now) - float(job["started"])) / 3600


def job_kg(job: dict, grams_per_hour: float, now: float) -> float:
    if job.get("weight_g") and job.get("status") != "running":
        return float(job["weight_g"]) / 1000
    return job_hours(job, now) * grams_per_hour / 1000


@dataclass(frozen=True)
class Prices:
    """Цены для себестоимости, ₽."""
    filament_rub_kg: float = 0.0
    kwh_rub: float = 0.0
    printer_watts: float = 0.0
    wear_rub_hour: float = 0.0

    @classmethod
    def from_config(cls, cfg) -> "Prices":
        return cls(cfg.filament_rub_kg, cfg.kwh_rub, cfg.printer_watts, cfg.wear_rub_hour)


def job_cost(job: dict, grams_per_hour: float, now: float, prices: Prices) -> float:
    """Себестоимость задания: филамент + электричество + износ (сбойные задания тоже стоят денег)."""
    hours = job_hours(job, now)
    return (job_kg(job, grams_per_hour, now) * prices.filament_rub_kg
            + hours * prices.printer_watts / 1000 * prices.kwh_rub
            + hours * prices.wear_rub_hour)


GAP_LIMIT = 12 * 3600  # с: дольше — это не «ждёт снятия», а принтер просто не нужен


def idle_gaps(jobs: list[dict], now: float) -> list[float]:
    """Минуты от конца задания до старта следующего на том же принтере (не дольше GAP_LIMIT)."""
    by_printer: dict[str, list[dict]] = defaultdict(list)
    for job in jobs:
        by_printer[job["serial"]].append(job)
    gaps = []
    for items in by_printer.values():
        items.sort(key=lambda j: float(j["started"]))
        for prev, nxt in zip(items, items[1:]):
            gap = float(nxt["started"]) - job_end(prev, now)
            if 0 <= gap <= GAP_LIMIT:
                gaps.append(gap / 60)
    return gaps


def usage_since(jobs: list[dict], since: float, now: float, grams_per_hour: float) -> Usage:
    """Часы и кг печати после момента since (часть задания, попавшая в интервал)."""
    hours = kg = 0.0
    for job in jobs:
        start, end = float(job["started"]), job_end(job, now)
        overlap = max(0.0, end - max(start, since))
        if overlap <= 0:
            continue
        share = overlap / (end - start) if end > start else 1.0
        hours += overlap / 3600
        kg += job_kg(job, grams_per_hour, now) * share
    return Usage(hours=round(hours, 3), kg=round(kg, 4))


def summary(jobs: list[dict], now: float, grams_per_hour: float, hours_before: float = 0.0,
            prices: Prices | None = None) -> dict:
    done = [j for j in jobs if j["status"] in ("finished", "failed")]
    finished = sum(1 for j in done if j["status"] == "finished")
    hours = sum(job_hours(j, now) for j in jobs)
    kg = sum(job_kg(j, grams_per_hour, now) for j in jobs)
    durations = [job_hours(j, now) for j in done]
    gaps = idle_gaps(jobs, now)
    cost = sum(job_cost(j, grams_per_hour, now, prices) for j in jobs) if prices else 0.0
    failed_cost = (sum(job_cost(j, grams_per_hour, now, prices) for j in done if j["status"] == "failed")
                   if prices else 0.0)
    return {
        "jobs": len(jobs),
        "finished": finished,
        "failed": len(done) - finished,
        "running": sum(1 for j in jobs if j["status"] == "running"),
        "success_rate": round(finished / len(done) * 100, 1) if done else None,
        "hours": round(hours + hours_before, 1),
        "kg": round(kg + hours_before * grams_per_hour / 1000, 2),
        "avg_job_hours": round(sum(durations) / len(durations), 2) if durations else 0.0,
        "longest_job_hours": round(max(durations), 2) if durations else 0.0,
        "median_gap_min": round(median(gaps)) if gaps else None,
        "cost_rub": round(cost),
        "failed_cost_rub": round(failed_cost),
        "cost_per_hour": round(cost / hours, 1) if prices and hours else None,
    }


def daily_hours(jobs: list[dict], now: float, since: float) -> dict[str, dict[str, float]]:
    """Часы печати по дням (по местной дате старта) и по принтерам."""
    result: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for job in jobs:
        if float(job["started"]) < since:
            continue
        day = datetime.fromtimestamp(float(job["started"])).strftime("%Y-%m-%d")
        result[day][job["serial"]] += job_hours(job, now)
    return {d: {s: round(h, 2) for s, h in v.items()} for d, v in sorted(result.items())}


def filament_split(jobs: list[dict], now: float, grams_per_hour: float) -> dict[str, float]:
    result: dict[str, float] = defaultdict(float)
    for job in jobs:
        result[job.get("filament") or "не указан"] += job_kg(job, grams_per_hour, now)
    return {k: round(v, 2) for k, v in sorted(result.items(), key=lambda kv: -kv[1])}


def maintenance_view(jobs: list[dict], last_done: dict[str, float], now: float,
                     grams_per_hour: float, hours_before: float = 0.0) -> list[dict]:
    """Состояние каждой работы ТО. Без отметки наработка считается с начала учёта."""
    usage = {}
    for task in DEFAULT_TASKS:
        since = last_done.get(task.id, 0.0)
        used = usage_since(jobs, since, now, grams_per_hour)
        if task.id not in last_done and hours_before:
            used = Usage(used.hours + hours_before, used.kg + hours_before * grams_per_hour / 1000)
        usage[task.id] = used
    last_dt = {k: datetime.fromtimestamp(v) for k, v in last_done.items()}
    statuses = all_statuses(DEFAULT_TASKS, last_dt, datetime.fromtimestamp(now), usage)
    tasks = {t.id: t for t in DEFAULT_TASKS}
    view = []
    for st in statuses:
        task = tasks[st.task_id]
        view.append({
            "id": task.id, "title": task.title, "how": task.how, "source": task.source,
            "every_days": task.every_days, "every_hours": task.every_hours, "every_kg": task.every_kg,
            "ratio": round(st.ratio, 3), "state": st.state, "driver": st.driver, "left": st.left,
            "last_done": last_done.get(task.id),
            "used_hours": usage[task.id].hours, "used_kg": usage[task.id].kg,
        })
    return view
