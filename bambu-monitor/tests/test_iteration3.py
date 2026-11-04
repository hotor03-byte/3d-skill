"""Третья итерация: скорость трекера, этап и лотки, себестоимость, Telegram, камера, CSV."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from bambu_monitor import config, demo, hub as hub_module
from bambu_monitor.db import Database
from bambu_monitor.hub import Hub
from bambu_monitor.server import serve
from bambu_monitor.state import all_trays, snapshot, stage_text
from bambu_monitor.stats import Prices, idle_gaps, job_cost, summary
from bambu_monitor.tracker import Tracker

SN = "03919A000000001"
T0 = 1_780_000_000.0
TOKEN = "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij"


class CountingDb(Database):
    def __init__(self) -> None:
        super().__init__(":memory:")
        self.job_writes = 0
        self.reads = 0

    def save_job(self, job: dict) -> None:
        self.job_writes += 1
        super().save_job(job)

    def running_job(self, serial: str):
        self.reads += 1
        return super().running_job(serial)

    def open_hms(self, serial: str):
        self.reads += 1
        return super().open_hms(serial)


def running(i: int, percent: int) -> dict:
    return {"gcode_state": "RUNNING", "gcode_start_time": str(int(T0)), "mc_percent": percent,
            "layer_num": i, "total_layer_num": 500}


# --- трекер: база не дёргается на каждое сообщение ---
def test_tracker_writes_only_changes_and_heartbeat():
    db = CountingDb()
    tr = Tracker(db)
    for i in range(120):  # 2 минуты по сообщению в секунду, процент не меняется
        tr.update(SN, running(i, 5), T0 + i)
    assert db.job_writes == 2          # старт + «жив» через 60 с
    assert db.reads == 2               # задание и HMS прочитаны из базы один раз
    tr.update(SN, running(121, 6), T0 + 121)
    assert db.job_writes == 3          # процент изменился — записано сразу
    tr.update(SN, {**running(122, 100), "gcode_state": "FINISH"}, T0 + 122)
    job = db.get_job(f"{SN}:{int(T0)}")
    assert job["status"] == "finished" and job["last_seen"] == T0 + 121


def test_tracker_closed_job_not_reread_every_message():
    db = CountingDb()
    tr = Tracker(db)
    tr.update(SN, running(0, 99), T0)
    tr.update(SN, {**running(1, 100), "gcode_state": "FINISH"}, T0 + 10)
    calls = db.reads
    for i in range(30):  # принтер стоит в FINISH
        tr.update(SN, {**running(1, 100), "gcode_state": "FINISH"}, T0 + 20 + i)
    assert db.reads == calls and len(db.jobs(SN)) == 1


def test_tracker_forget_rereads_db():
    db = CountingDb()
    tr = Tracker(db)
    tr.update(SN, running(0, 10), T0)
    db.save_job({**db.get_job(f"{SN}:{int(T0)}"), "status": "finished", "ended": T0 + 5})
    tr.forget()
    tr.update(SN, running(1, 11), T0 + 6)  # то же задание уже закрыто снаружи — не открываем
    assert db.running_job(SN) is None


# --- этап и лотки ---
def test_stage_text():
    assert stage_text(2, "RUNNING") == "Нагрев стола"
    assert stage_text(255, "RUNNING") == "" and stage_text(0, "FINISH") == ""
    assert stage_text(99, "PAUSE") == "этап 99"
    assert snapshot({"gcode_state": "PAUSE", "stg_cur": 6})["stage_text"] == "Пауза: кончился пруток"


def test_all_trays():
    state = {"ams": {"tray_now": "1", "ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF", "remain": 40},
        {"id": "1", "tray_type": "PETG", "tray_color": "bad", "remain": "x"}, "мусор"]}]},
        "vt_tray": {"tray_type": "TPU", "tray_color": "00FF00FF"}}
    trays = all_trays(state)
    assert [t["slot"] for t in trays] == ["1", "2", "внешн."]
    assert trays[0] == {"slot": "1", "type": "PLA", "color": "#FFFFFF", "remain": 40, "active": False}
    assert trays[1]["active"] and trays[1]["color"] == "" and trays[1]["remain"] == -1
    assert all_trays({}) == []


# --- себестоимость и простой ---
def test_job_cost_and_summary():
    prices = Prices(filament_rub_kg=1000, kwh_rub=5, printer_watts=100, wear_rub_hour=10)
    job = {"serial": SN, "started": T0, "ended": T0 + 7200, "status": "finished", "weight_g": 50.0}
    # 0,05 кг × 1000 + 2 ч × 0,1 кВт × 5 + 2 ч × 10
    assert job_cost(job, 25, T0 + 8000, prices) == pytest.approx(50 + 1 + 20)
    failed = {**job, "started": T0 + 9000, "ended": T0 + 12600, "status": "failed", "weight_g": None}
    s = summary([job, failed], T0 + 20000, 25, prices=prices)
    assert s["cost_rub"] == round(71 + 25 + 0.5 + 10) and s["failed_cost_rub"] == round(25 + 0.5 + 10)
    assert s["median_gap_min"] == 30 and s["cost_per_hour"] == round(106.5 / 3, 1)
    assert summary([], T0, 25)["cost_per_hour"] is None


def test_idle_gaps_ignore_long_breaks_and_other_printers():
    jobs = [
        {"serial": "A", "started": T0, "ended": T0 + 3600, "status": "finished"},
        {"serial": "A", "started": T0 + 3600 + 600, "ended": T0 + 9000, "status": "finished"},
        {"serial": "A", "started": T0 + 9000 + 13 * 3600, "ended": T0 + 60000, "status": "finished"},
        {"serial": "B", "started": T0 + 3700, "ended": T0 + 5000, "status": "finished"},
    ]
    assert idle_gaps(jobs, T0 + 99999) == [10.0]


# --- настройки ---
def test_settings_validation_and_secret_hidden(tmp_path):
    h = Hub(Database(":memory:"), demo.demo_config(), connect=False, config_path=tmp_path / "c.json")
    h.update_settings({"filament_rub_kg": "1800", "kwh_rub": 7, "telegram_token": TOKEN,
                       "telegram_chat_id": "-100123"})
    assert h.cfg.filament_rub_kg == 1800 and h.cfg.telegram_token == TOKEN
    view = config.public_view(h.cfg)
    assert TOKEN not in json.dumps(view) and view["has_telegram_token"] and view["kwh_rub"] == 7
    h.update_settings({"telegram_token": ""})  # пустой — оставить прежний
    assert h.cfg.telegram_token == TOKEN
    with pytest.raises(ValueError):
        h.update_settings({"telegram_token": "плохой"})
    with pytest.raises(ValueError):
        h.update_settings({"telegram_chat_id": "abc"})
    with pytest.raises(ValueError):
        h.update_settings({"printer_watts": -5})
    h.update_settings({"telegram_clear": True, "telegram_chat_id": ""})
    assert h.cfg.telegram_token == "" and h.cfg.telegram_chat_id == ""
    loaded = config.load(tmp_path / "c.json")
    assert loaded.filament_rub_kg == 1800 and loaded.kwh_rub == 7


# --- события для Telegram ---
@pytest.fixture
def told(tmp_path):
    cfg = config.Config(printers=demo.DEMO_PRINTERS, telegram_token=TOKEN, telegram_chat_id="1")
    h = Hub(Database(":memory:"), cfg, connect=False, config_path=tmp_path / "c.json")
    sent: list[tuple[str, object]] = []
    h._tell = lambda text, photo_of=None: sent.append((text, photo_of))  # noqa: SLF001
    yield h, sent
    h.stop()


def test_events_finish_pause_hms_cancel(told):
    h, sent = told
    sn = demo.DEMO_PRINTERS[0].serial
    base = {"gcode_start_time": str(int(T0)), "subtask_name": "Деталь"}
    h.on_state(sn, {**base, "gcode_state": "RUNNING"}, T0)
    assert sent == []  # первое сообщение после запуска молчит
    h.on_state(sn, {**base, "gcode_state": "PAUSE", "stg_cur": 6}, T0 + 10)
    h.on_state(sn, {**base, "gcode_state": "RUNNING", "hms": [{"attr": 0x03000300, "code": 0x00020002}]}, T0 + 20)
    h.on_state(sn, {**base, "gcode_state": "FINISH", "hms": [{"attr": 0x03000300, "code": 0x00020002}]}, T0 + 30)
    texts = [t for t, _ in sent]
    assert "кончился пруток" in texts[0] and sent[0][1] == sn
    assert "HMS 0300_0300_0002_0002" in texts[1] and len(texts) == 3  # повтор HMS не шлётся
    assert "печать готова" in texts[2] and sent[2][1] == sn
    assert h.printers()[0]["finished_at"] == T0 + 30
    h.on_state(sn, {**base, "gcode_state": "RUNNING", "gcode_start_time": str(int(T0 + 99))}, T0 + 99)
    h.on_state(sn, {**base, "gcode_state": "IDLE"}, T0 + 120)
    assert "отменена" in sent[-1][0] and h.printers()[0]["finished_at"] is None


class FakeLink:
    def __init__(self) -> None:
        self.connected, self.last_message, self.last_error = True, T0, ""

    def stop(self) -> None:
        self.connected = False


def test_watch_offline_once_and_back(told):
    h, sent = told
    sn = demo.DEMO_PRINTERS[0].serial
    link = FakeLink()
    h._links[sn] = link  # noqa: SLF001
    h.watch_once(T0)
    link.connected = False
    h.watch_once(T0 + 60)
    h.watch_once(T0 + 60 + hub_module.OFFLINE_ALERT)
    h.watch_once(T0 + 60 + 2 * hub_module.OFFLINE_ALERT)
    offline = [t for t, _ in sent if "нет связи" in t]
    assert len(offline) == 1 and "10 мин" in offline[0]
    link.connected = True
    h.watch_once(T0 + 9999)
    assert "снова на связи" in sent[-1][0]


def test_watch_maintenance_due_increase(told):
    h, sent = told
    h._maint_counts = lambda p, now: (1, 0)  # noqa: SLF001
    h.watch_once(T0)
    assert not [t for t, _ in sent if "пора ТО" in t]  # стартовое значение — без сообщения
    h._maint_counts = lambda p, now: (2, 0)  # noqa: SLF001
    h.watch_once(T0 + 60)
    assert sum("пора ТО" in t for t, _ in sent) == 2  # по разу на каждый из двух демо-принтеров


def test_telegram_send_uses_photo_and_falls_back(monkeypatch, tmp_path):
    cfg = config.Config(printers=demo.DEMO_PRINTERS, telegram_token=TOKEN, telegram_chat_id="1")
    h = Hub(Database(":memory:"), cfg, connect=False, config_path=tmp_path / "c.json")
    calls = []
    monkeypatch.setattr(hub_module.notify, "send_photo", lambda *a, **k: calls.append(("photo", a[3])))
    monkeypatch.setattr(hub_module.notify, "send_message", lambda *a, **k: calls.append(("text", a[2])))
    h._telegram_send("готово", demo.DEMO_PRINTERS[0].serial)  # noqa: SLF001 — в демо камеры нет
    monkeypatch.setattr(h, "camera", lambda serial: b"\xff\xd8jpeg\xff\xd9")
    h._telegram_send("готово", demo.DEMO_PRINTERS[0].serial)  # noqa: SLF001
    assert calls == [("text", "готово"), ("photo", "готово")]
    h.stop()


def test_camera_cache_and_single_connection(monkeypatch, tmp_path):
    printer = config.Printer(name="P", serial=SN, host="10.0.0.5", access_code="12345678")
    h = Hub(Database(":memory:"), config.Config(printers=(printer,)), connect=False,
            config_path=tmp_path / "c.json")
    h._connect = True  # noqa: SLF001 — подключение к MQTT не нужно, только камера
    shots = []
    monkeypatch.setattr(hub_module.camera, "capture", lambda host, code: shots.append(host) or b"jpg")
    assert h.camera(SN) == b"jpg" and h.camera(SN) == b"jpg"
    assert shots == ["10.0.0.5"]  # второй раз — из кэша
    h.stop()


# --- API ---
@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    db = Database(":memory:")
    demo.seed_history(db, 1_780_000_000.0)
    h = Hub(db, demo.demo_config(), connect=False)
    httpd = serve(h, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    h.stop()


def test_api_csv_camera_and_telegram_test(app):
    with urllib.request.urlopen(app + "/api/jobs.csv?days=3650") as r:
        raw = r.read().decode("utf-8")
        assert r.headers["Content-Type"].startswith("text/csv")
    assert raw.startswith("﻿Начало;Конец;Принтер") and raw.count("\r\n") > 10
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(app + f"/api/camera?printer={demo.DEMO_PRINTERS[0].serial}")
    assert err.value.code == 502 and "демо" in json.loads(err.value.read())["error"]
    req = urllib.request.Request(app + "/api/telegram/test", data=b"{}",
                                 headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 400
    with urllib.request.urlopen(app + "/api/stats?days=3650") as r:
        stats = json.loads(r.read())
    assert stats["period"]["cost_rub"] > 0 and "cost_rub" in stats["jobs"][0]
