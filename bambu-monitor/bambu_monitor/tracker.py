"""Из потока состояний принтера получает задания печати, ошибки HMS и замеры.

Принтер шлёт сообщение каждые 1–2 с. Чтобы не дёргать базу на каждое, текущее задание
и открытые HMS держатся в памяти, а в базу пишутся только изменения (и раз в минуту — «жив»).
"""

import threading

from .db import Database
from .hms import hms_code, print_error_code
from .state import ACTIVE_STATES, END_STATES, snapshot

SAME_JOB_WINDOW = 600.0      # с: старт задания, отличающийся меньше, — то же задание
STALE_GAP = 900.0            # с: если не видели принтер дольше — конец берём по last_seen
SAMPLE_ACTIVE = 60.0         # с между замерами во время печати
SAMPLE_IDLE = 600.0          # с между замерами в простое
HMS_TOUCH = 60.0
JOB_SAVE_EVERY = 60.0        # с: без изменений задание пишется в базу не чаще


def _close(job: dict, status: str, end: float, grams_per_hour: float) -> dict:
    hours = max(0.0, end - job["started"]) / 3600
    weight = job.get("weight_g") or round(hours * grams_per_hour, 1)
    return {
        **job,
        "status": status,
        "ended": end,
        "percent": 100 if status == "finished" else job.get("percent", 0),
        "weight_g": weight,
        "weight_src": job.get("weight_src") or "estimate",
    }


def _signature(job: dict) -> tuple:
    """То, что стоит сразу записать в базу при изменении."""
    return (job.get("status"), job.get("percent"), job.get("name"), job.get("filament"),
            job.get("total_layers"))


class Tracker:
    def __init__(self, db: Database, grams_per_hour: float = 25.0) -> None:
        self.db = db
        self.grams_per_hour = grams_per_hour
        self._last_sample: dict[str, tuple[float, str]] = {}
        self._jobs: dict[str, dict | None] = {}        # открытое задание по принтеру
        self._saved: dict[str, tuple[float, tuple]] = {}  # когда и что последний раз записано
        self._closed: dict[str, str] = {}              # id последнего закрытого задания
        self._hms: dict[str, dict[str, dict]] = {}     # открытые HMS по принтеру
        self._lock = threading.Lock()

    def update(self, serial: str, state: dict, now: float) -> dict:
        snap = snapshot(state)
        with self._lock:
            self._track_job(serial, snap, now)
            self._track_hms(serial, snap, now)
            self._track_sample(serial, snap, now)
        return snap

    def forget(self) -> None:
        """Сбросить кэш: база изменилась снаружи (например, импорт облака)."""
        with self._lock:
            self._jobs.clear()
            self._saved.clear()
            self._closed.clear()
            self._hms.clear()

    # --- задания ---
    def _running(self, serial: str) -> dict | None:
        if serial not in self._jobs:
            self._jobs[serial] = self.db.running_job(serial)
        return self._jobs[serial]

    def _store(self, serial: str, job: dict, now: float) -> None:
        sig = _signature(job)
        last_ts, last_sig = self._saved.get(serial, (0.0, ()))
        if job["status"] != "running" or sig != last_sig or now - last_ts >= JOB_SAVE_EVERY:
            self.db.save_job(job)
            self._saved[serial] = (now, sig)
        if job["status"] == "running":
            self._jobs[serial] = job
        else:
            self._jobs[serial] = None
            self._closed[serial] = job["id"]
            self._saved.pop(serial, None)

    def _track_job(self, serial: str, snap: dict, now: float) -> None:
        state = snap["gcode_state"]
        job = self._running(serial)
        if state in ACTIVE_STATES:
            self._job_active(serial, snap, job, now)
        elif job and state in END_STATES:
            end = now if now - (job["last_seen"] or now) < STALE_GAP else job["last_seen"]
            status = "finished" if state == "FINISH" else "failed"
            self._store(serial, _close(job, status, end, self.grams_per_hour), now)
        elif job and state == "IDLE":
            # задание отменили и принтер уже вернулся в простой
            self._store(serial, _close(job, "failed", job["last_seen"] or now, self.grams_per_hour), now)

    def _job_active(self, serial: str, snap: dict, job: dict | None, now: float) -> None:
        start = float(snap["start_time"]) if snap["start_time"] > 0 else None
        if job and start and abs(job["started"] - start) > SAME_JOB_WINDOW:
            # прошлое задание закончилось, пока приложение не видело принтер
            status = "finished" if (job.get("percent") or 0) >= 99 else "failed"
            self._store(serial, _close(job, status, job["last_seen"] or now, self.grams_per_hour), now)
            job = None
        if job is None:
            job_start = start or now
            job_id = f"{serial}:{int(job_start)}"
            if self._closed.get(serial) == job_id:
                return  # это задание уже закрыто, принтер ещё не сменил состояние
            existing = self.db.get_job(job_id)
            if existing and existing["status"] != "running":
                self._closed[serial] = job_id
                return
            job = existing or {
                "id": job_id, "serial": serial, "started": job_start, "status": "running",
                "source": "lan", "name": "", "filament": "",
            }
        self._store(serial, {
            **job,
            "last_seen": now,
            "name": snap["file"] or job.get("name") or "",
            "percent": snap["percent"],
            "layers": snap["layer"],
            "total_layers": snap["total_layers"],
            "filament": snap["filament"] or job.get("filament") or "",
        }, now)

    # --- HMS ---
    def _open_hms(self, serial: str) -> dict[str, dict]:
        if serial not in self._hms:
            self._hms[serial] = self.db.open_hms(serial)
        return self._hms[serial]

    def _track_hms(self, serial: str, snap: dict, now: float) -> None:
        codes: dict[str, str] = {}
        for item in snap["hms"]:
            try:
                codes[hms_code(item.get("attr", 0), item.get("code", 0))] = "hms"
            except (TypeError, ValueError):
                continue
        error = print_error_code(snap["print_error"])
        if error:
            codes[error] = "print_error"
        open_rows = self._open_hms(serial)
        for code, kind in codes.items():
            row = open_rows.get(code)
            if row is None:
                row_id = self.db.add_hms(serial, code, kind, now)
                open_rows[code] = {"id": row_id, "code": code, "kind": kind,
                                   "first_seen": now, "last_seen": now}
            elif now - row["last_seen"] >= HMS_TOUCH:
                self.db.touch_hms(row["id"], now)
                open_rows[code] = {**row, "last_seen": now}
        for code in [c for c in open_rows if c not in codes]:
            self.db.clear_hms(open_rows.pop(code)["id"], now)

    # --- замеры ---
    def _track_sample(self, serial: str, snap: dict, now: float) -> None:
        last_ts, last_state = self._last_sample.get(serial, (0.0, ""))
        interval = SAMPLE_ACTIVE if snap["gcode_state"] in ACTIVE_STATES else SAMPLE_IDLE
        if now - last_ts >= interval or snap["gcode_state"] != last_state:
            self.db.add_sample(serial, now, snap)
            self._last_sample[serial] = (now, snap["gcode_state"])
