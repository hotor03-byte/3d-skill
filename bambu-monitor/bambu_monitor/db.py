"""SQLite: задания печати, замеры, ошибки HMS, отметки обслуживания."""

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    serial TEXT NOT NULL,
    name TEXT,
    started REAL NOT NULL,
    ended REAL,
    last_seen REAL,
    status TEXT NOT NULL,          -- running | finished | failed
    percent INTEGER DEFAULT 0,
    layers INTEGER DEFAULT 0,
    total_layers INTEGER DEFAULT 0,
    filament TEXT,
    weight_g REAL,
    weight_src TEXT,               -- estimate | cloud
    source TEXT DEFAULT 'lan'      -- lan | cloud
);
CREATE INDEX IF NOT EXISTS jobs_serial ON jobs(serial, started);
CREATE TABLE IF NOT EXISTS samples (
    ts REAL NOT NULL, serial TEXT NOT NULL, state TEXT, percent INTEGER,
    nozzle REAL, nozzle_target REAL, bed REAL, bed_target REAL,
    part_fan INTEGER, hotend_fan INTEGER, wifi INTEGER
);
CREATE INDEX IF NOT EXISTS samples_serial ON samples(serial, ts);
CREATE TABLE IF NOT EXISTS hms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    serial TEXT NOT NULL, code TEXT NOT NULL, kind TEXT NOT NULL,
    first_seen REAL NOT NULL, last_seen REAL NOT NULL, cleared REAL
);
CREATE INDEX IF NOT EXISTS hms_serial ON hms(serial, first_seen);
CREATE TABLE IF NOT EXISTS maint (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    serial TEXT NOT NULL, task_id TEXT NOT NULL, ts REAL NOT NULL, note TEXT
);
"""

JOB_FIELDS = (
    "id", "serial", "name", "started", "ended", "last_seen", "status", "percent",
    "layers", "total_layers", "filament", "weight_g", "weight_src", "source",
)
SAMPLE_KEEP_DAYS = 90


class Database:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            # WAL + NORMAL: запись без fsync на каждое сохранение (в разы быстрее);
            # при сбое питания можно потерять последние секунды, база остаётся целой.
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def _query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor.lastrowid or 0

    # --- задания ---
    def save_job(self, job: dict) -> None:
        values = tuple(job.get(f) for f in JOB_FIELDS)
        marks = ",".join("?" * len(JOB_FIELDS))
        updates = ",".join(f"{f}=excluded.{f}" for f in JOB_FIELDS[1:])
        self._execute(
            f"INSERT INTO jobs ({','.join(JOB_FIELDS)}) VALUES ({marks}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}",
            values,
        )

    def get_job(self, job_id: str) -> dict | None:
        rows = self._query("SELECT * FROM jobs WHERE id=?", (job_id,))
        return rows[0] if rows else None

    def running_job(self, serial: str) -> dict | None:
        rows = self._query(
            "SELECT * FROM jobs WHERE serial=? AND status='running' ORDER BY started DESC LIMIT 1",
            (serial,),
        )
        return rows[0] if rows else None

    def jobs(self, serial: str | None = None, since: float = 0.0, limit: int = 100000) -> list[dict]:
        if serial:
            return self._query(
                "SELECT * FROM jobs WHERE serial=? AND started>=? ORDER BY started DESC LIMIT ?",
                (serial, since, limit),
            )
        return self._query(
            "SELECT * FROM jobs WHERE started>=? ORDER BY started DESC LIMIT ?", (since, limit)
        )

    def find_job_near(self, serial: str, started: float, window: float = 600.0) -> dict | None:
        rows = self._query(
            "SELECT * FROM jobs WHERE serial=? AND source='lan' AND ABS(started-?)<=? "
            "ORDER BY ABS(started-?) LIMIT 1",
            (serial, started, window, started),
        )
        return rows[0] if rows else None

    # --- замеры ---
    def add_sample(self, serial: str, ts: float, snap: dict) -> None:
        self._execute(
            "INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                ts, serial, snap["gcode_state"], snap["percent"], snap["nozzle"],
                snap["nozzle_target"], snap["bed"], snap["bed_target"],
                snap["part_fan"], snap["hotend_fan"], snap["wifi"],
            ),
        )

    def samples(self, serial: str, since: float) -> list[dict]:
        return self._query(
            "SELECT * FROM samples WHERE serial=? AND ts>=? ORDER BY ts", (serial, since)
        )

    def prune_samples(self, now: float | None = None) -> None:
        limit = (now or time.time()) - SAMPLE_KEEP_DAYS * 86400
        self._execute("DELETE FROM samples WHERE ts<?", (limit,))
        self._execute("PRAGMA optimize")

    # --- HMS ---
    def open_hms(self, serial: str) -> dict[str, dict]:
        rows = self._query("SELECT * FROM hms WHERE serial=? AND cleared IS NULL", (serial,))
        return {r["code"]: r for r in rows}

    def add_hms(self, serial: str, code: str, kind: str, ts: float) -> int:
        return self._execute(
            "INSERT INTO hms (serial, code, kind, first_seen, last_seen) VALUES (?,?,?,?,?)",
            (serial, code, kind, ts, ts),
        )

    def touch_hms(self, row_id: int, ts: float) -> None:
        self._execute("UPDATE hms SET last_seen=? WHERE id=?", (ts, row_id))

    def clear_hms(self, row_id: int, ts: float) -> None:
        self._execute("UPDATE hms SET cleared=? WHERE id=?", (ts, row_id))

    def hms_events(self, serial: str | None = None, since: float = 0.0, limit: int = 300) -> list[dict]:
        if serial:
            return self._query(
                "SELECT * FROM hms WHERE serial=? AND first_seen>=? ORDER BY first_seen DESC LIMIT ?",
                (serial, since, limit),
            )
        return self._query(
            "SELECT * FROM hms WHERE first_seen>=? ORDER BY first_seen DESC LIMIT ?", (since, limit)
        )

    # --- обслуживание ---
    def add_maint(self, serial: str, task_id: str, ts: float, note: str = "") -> None:
        self._execute(
            "INSERT INTO maint (serial, task_id, ts, note) VALUES (?,?,?,?)",
            (serial, task_id, ts, note[:500]),
        )

    def last_maint(self, serial: str) -> dict[str, float]:
        rows = self._query(
            "SELECT task_id, MAX(ts) AS ts FROM maint WHERE serial=? GROUP BY task_id", (serial,)
        )
        return {r["task_id"]: r["ts"] for r in rows}

    def maint_log(self, serial: str, limit: int = 100) -> list[dict]:
        return self._query(
            "SELECT * FROM maint WHERE serial=? ORDER BY ts DESC LIMIT ?", (serial, limit)
        )
