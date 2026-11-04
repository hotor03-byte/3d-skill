"""История печати из облака Bambu Lab (то же, что «История» в Bambu Handy / Studio).

Неофициальный API, описан в OpenBambuAPI (github.com/Doridian/OpenBambuAPI).
Токен получает сам пользователь скриптом cloud_login.py.
"""

import json
import urllib.error
import urllib.request
from datetime import datetime

from .db import Database

API = {"global": "https://api.bambulab.com", "china": "https://api.bambulab.cn"}
TIMEOUT = 30
STATUS = {2: "finished", 3: "failed"}


def _request(url: str, token: str = "", body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "bambu-monitor/1.0")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 — фиксированный https
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise PermissionError("Облако Bambu отклонило токен — запустите cloud_login.py заново") from exc
        raise ConnectionError(f"Облако Bambu: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ConnectionError(f"Нет связи с облаком Bambu: {exc.reason}") from exc


def _ts(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fetch_tasks(token: str, region: str = "global", limit: int = 1000) -> list[dict]:
    base = API.get(region, API["global"])
    data = _request(f"{base}/v1/user-service/my/tasks?limit={int(limit)}", token)
    return list(data.get("hits") or [])


def task_to_job(task: dict) -> dict | None:
    started, ended = _ts(task.get("startTime")), _ts(task.get("endTime"))
    status = STATUS.get(int(task.get("status") or 0))
    if not started or not ended or not status or not task.get("deviceId"):
        return None  # ещё печатается или неизвестный статус
    materials = {m.get("filamentType") for m in task.get("amsDetailMapping") or [] if m.get("filamentType")}
    return {
        "id": f"cloud:{task.get('id')}",
        "serial": str(task["deviceId"]).upper(),
        "name": task.get("title") or task.get("designTitle") or "",
        "started": started,
        "ended": ended,
        "last_seen": ended,
        "status": status,
        "percent": 100 if status == "finished" else 0,
        "layers": 0,
        "total_layers": 0,
        "filament": "/".join(sorted(materials)),
        # вес из слайса: для прерванных заданий завышен — пропорция по времени
        "weight_g": float(task.get("weight") or 0) or None,
        "weight_src": "cloud",
        "source": "cloud",
    }


def import_tasks(db: Database, tasks: list[dict]) -> dict:
    """Записать задания облака. Совпавшие с заданиями из LAN — только уточнить вес."""
    added = updated = skipped = 0
    for task in tasks:
        job = task_to_job(task)
        if job is None:
            skipped += 1
            continue
        if job["status"] == "failed" and job["weight_g"]:
            planned = float(task.get("costTime") or 0)
            real = job["ended"] - job["started"]
            if planned > 0:
                job = {**job, "weight_g": round(job["weight_g"] * min(1.0, real / planned), 1)}
        lan = db.find_job_near(job["serial"], job["started"])
        if lan:
            if job["weight_g"]:
                db.save_job({**lan, "weight_g": job["weight_g"], "weight_src": "cloud",
                             "filament": lan.get("filament") or job["filament"]})
            updated += 1
            continue
        if db.get_job(job["id"]) is None:
            added += 1
        db.save_job(job)
    return {"added": added, "updated": updated, "skipped": skipped}
