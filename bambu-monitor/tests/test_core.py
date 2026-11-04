import json

import pytest

from bambu_monitor import cloud
from bambu_monitor.db import Database
from bambu_monitor.hms import hms_code, hms_hint, hms_url, print_error_code
from bambu_monitor.state import current_tray, fan_percent, merge, snapshot, wifi_dbm
from bambu_monitor.stats import daily_hours, maintenance_view, summary, usage_since
from bambu_monitor.tracker import Tracker

SN = "03919A000000001"
T0 = 1_780_000_000.0


@pytest.fixture
def db():
    return Database(":memory:")


def report(state="RUNNING", start=T0, percent=10, **extra):
    base = {"gcode_state": state, "gcode_start_time": str(int(start)), "mc_percent": percent,
            "subtask_name": "Деталь", "nozzle_temper": 240.0, "bed_temper": 70.0,
            "ams": {"tray_now": "1", "ams": [{"id": "0", "tray": [
                {"id": "0", "tray_type": "PLA"}, {"id": "1", "tray_type": "PETG", "tray_color": "FF0000FF"}]}]}}
    return {**base, **extra}


# --- state ---
def test_merge_deep_and_immutable():
    base = {"a": 1, "ams": {"tray_now": "1", "x": 2}}
    out = merge(base, {"ams": {"tray_now": "254"}, "b": 3})
    assert out == {"a": 1, "b": 3, "ams": {"tray_now": "254", "x": 2}}
    assert base["ams"]["tray_now"] == "1"


def test_snapshot_fields():
    snap = snapshot(report(cooling_fan_speed="15", wifi_signal="-52dBm", hms=[{"attr": 1, "code": 2}]))
    assert snap["filament"] == "PETG" and snap["filament_color"] == "#FF0000"
    assert snap["part_fan"] == 100 and snap["wifi"] == -52 and snap["start_time"] == int(T0)
    assert snap["hms"] == [{"attr": 1, "code": 2}]


def test_current_tray_external_and_none():
    assert current_tray({"ams": {"tray_now": "254"}, "vt_tray": {"tray_type": "PLA"}})["tray_type"] == "PLA"
    assert current_tray({"ams": {"tray_now": "255"}}) == {}
    assert current_tray({}) == {}


def test_small_parsers():
    assert fan_percent("7") == 47 and fan_percent(None) == 0
    assert wifi_dbm("bad") is None


# --- hms ---
def test_hms_format_and_links():
    assert hms_code(0x03000100, 0x00010003) == "0300_0100_0001_0003"
    assert print_error_code(0x03008003) == "0300_8003"
    assert print_error_code(0) is None and print_error_code("x") is None
    assert hms_url("0300_0100_0001_0003", "A1 mini").endswith("/a1-mini/troubleshooting/hmscode/0300_0100_0001_0003")
    assert "Вентилятор хотэнда" in hms_hint("0300_0300_0002_0002")
    assert "вики" in hms_hint("FFFF_0000_0000_0000")


# --- tracker ---
def test_job_lifecycle_finished(db):
    tr = Tracker(db, grams_per_hour=20)
    tr.update(SN, report("PREPARE", percent=0), T0)
    tr.update(SN, report("RUNNING", percent=50), T0 + 1800)
    assert db.running_job(SN)["percent"] == 50
    tr.update(SN, report("RUNNING", percent=99), T0 + 3500)
    tr.update(SN, report("FINISH", percent=100), T0 + 3600)
    job = db.get_job(f"{SN}:{int(T0)}")
    assert job["status"] == "finished" and job["ended"] == T0 + 3600
    assert job["weight_g"] == 20.0 and job["filament"] == "PETG"
    tr.update(SN, report("FINISH", percent=100), T0 + 3700)  # повтор FINISH не создаёт задание
    assert len(db.jobs(SN)) == 1


def test_job_failed_and_cancel_to_idle(db):
    tr = Tracker(db)
    tr.update(SN, report("RUNNING"), T0)
    tr.update(SN, report("FAILED"), T0 + 600)
    assert db.jobs(SN)[0]["status"] == "failed"
    tr.update(SN, report("RUNNING", start=T0 + 1000), T0 + 1000)
    tr.update(SN, report("IDLE", start=T0 + 1000), T0 + 1200)
    assert [j["status"] for j in db.jobs(SN)] == ["failed", "failed"]


def test_missed_end_closes_old_job_by_last_seen(db):
    tr = Tracker(db)
    tr.update(SN, report("RUNNING", percent=100), T0)
    tr.update(SN, report("RUNNING", start=T0 + 7200, percent=1), T0 + 7200)
    old = db.get_job(f"{SN}:{int(T0)}")
    assert old["status"] == "finished" and old["ended"] == T0
    assert db.running_job(SN)["started"] == T0 + 7200


def test_stale_end_uses_last_seen(db):
    tr = Tracker(db)
    tr.update(SN, report("RUNNING"), T0)
    tr.update(SN, report("FINISH"), T0 + 5 * 3600)  # приложение долго не видело принтер
    assert db.jobs(SN)[0]["ended"] == T0


def test_start_time_zero_then_set_keeps_same_job(db):
    tr = Tracker(db)
    tr.update(SN, report("PREPARE", start=0), T0)
    tr.update(SN, report("RUNNING", start=T0 + 60), T0 + 120)
    assert len(db.jobs(SN)) == 1


def test_hms_open_touch_clear(db):
    tr = Tracker(db)
    bad = [{"attr": 0x03000300, "code": 0x00020002}]
    tr.update(SN, report(hms=bad, print_error=0x03008003), T0)
    assert set(db.open_hms(SN)) == {"0300_0300_0002_0002", "0300_8003"}
    tr.update(SN, report(hms=bad), T0 + 120)
    rows = db.open_hms(SN)
    assert set(rows) == {"0300_0300_0002_0002"} and rows["0300_0300_0002_0002"]["last_seen"] == T0 + 120
    tr.update(SN, report(hms=[]), T0 + 200)
    assert db.open_hms(SN) == {} and len(db.hms_events(SN)) == 2


def test_samples_interval(db):
    tr = Tracker(db)
    for i in range(5):
        tr.update(SN, report(), T0 + i * 20)  # каждые 20 с, запись раз в 60 с
    assert len(db.samples(SN, 0)) == 2
    tr.update(SN, report("FINISH"), T0 + 100)  # смена состояния — сразу
    assert len(db.samples(SN, 0)) == 3


# --- stats ---
def jobs_fixture():
    return [
        {"id": "a", "serial": SN, "started": T0, "ended": T0 + 7200, "status": "finished",
         "weight_g": 100.0, "filament": "PETG"},
        {"id": "b", "serial": SN, "started": T0 + 10000, "ended": T0 + 13600, "status": "failed",
         "weight_g": None, "filament": "PLA"},
    ]


def test_summary_and_usage():
    s = summary(jobs_fixture(), T0 + 20000, grams_per_hour=25, hours_before=10)
    assert s["jobs"] == 2 and s["finished"] == 1 and s["success_rate"] == 50.0
    assert s["hours"] == 13.0 and s["kg"] == round(0.1 + 0.025 + 0.25, 2)
    u = usage_since(jobs_fixture(), T0 + 3600, T0 + 20000, 25)
    assert u.hours == 2.0 and u.kg == pytest.approx(0.05 + 0.025)


def test_daily_and_maintenance_view():
    daily = daily_hours(jobs_fixture(), T0 + 20000, 0)
    assert sum(sum(v.values()) for v in daily.values()) == pytest.approx(3.0)
    view = maintenance_view(jobs_fixture(), {"fans": T0 + 14000}, T0 + 20000, 25)
    fans = next(v for v in view if v["id"] == "fans")
    assert fans["state"] == "ok" and fans["used_hours"] == 0
    rail = next(v for v in view if v["id"] == "x_rail")
    assert rail["state"] == "due" and rail["left"] == "нет отметки о выполнении"


# --- cloud ---
def test_cloud_import_merges_and_adds(db):
    db.save_job({"id": f"{SN}:{int(T0)}", "serial": SN, "name": "x", "started": T0, "ended": T0 + 3600,
                 "last_seen": T0 + 3600, "status": "finished", "source": "lan", "weight_g": 25.0,
                 "weight_src": "estimate"})
    iso = lambda t: __import__("datetime").datetime.fromtimestamp(t, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tasks = [
        {"id": 1, "deviceId": SN.lower(), "status": 2, "startTime": iso(T0 + 60), "endTime": iso(T0 + 3600),
         "weight": 40.5, "costTime": 3500, "title": "x"},
        {"id": 2, "deviceId": SN, "status": 3, "startTime": iso(T0 - 90000), "endTime": iso(T0 - 90000 + 1800),
         "weight": 100, "costTime": 3600, "title": "сбой", "amsDetailMapping": [{"filamentType": "PETG"}]},
        {"id": 3, "deviceId": SN, "status": 2, "startTime": iso(T0), "endTime": None},
    ]
    assert cloud.import_tasks(db, tasks) == {"added": 1, "updated": 1, "skipped": 1}
    assert db.get_job(f"{SN}:{int(T0)}")["weight_g"] == 40.5
    failed = db.get_job("cloud:2")
    assert failed["status"] == "failed" and failed["weight_g"] == 50.0 and failed["filament"] == "PETG"
    assert cloud.import_tasks(db, tasks)["added"] == 0  # повторный импорт без дублей


def test_cloud_bad_token(monkeypatch):
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 401, "no", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(PermissionError):
        cloud.fetch_tasks("t")


def test_pushall_message():
    from bambu_monitor.mqtt_link import pushall_message
    assert json.loads(pushall_message(3))["pushing"] == {"sequence_id": "3", "command": "pushall",
                                                        "version": 1, "push_target": 1}


def test_bad_color_rejected():
    snap = snapshot(report(ams={"tray_now": "254"}, vt_tray={"tray_type": "PLA", "tray_color": "red;x:"}))
    assert snap["filament_color"] == ""
