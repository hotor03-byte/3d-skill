import json

import pytest

from bambu_monitor import config, demo
from bambu_monitor.db import Database
from bambu_monitor.discovery import parse_notify
from bambu_monitor.hms_texts import HmsTexts, parse
from bambu_monitor.hub import Hub

RAW = {"result": 0, "data": {
    "device_hms": {"ver": 1, "ru": [{"ecode": "0300040000020001", "intro": "Вентилятор обдува медленный"},
                                    {"ecode": "0500060000020045", "intro": ""}]},
    "device_error": {"ver": 1, "ru": [{"ecode": "03008003", "intro": "Спагетти"}]}}}

NOTIFY = ("NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nServer: UPnP/1.0\r\nLocation: 192.168.0.50\r\n"
          "NT: urn:bambulab-com:device:3dprinter:1\r\nUSN: 03919a0001\r\nCache-Control: max-age=1800\r\n"
          "DevModel.bambu.com: N2S\r\nDevName.bambu.com: A1-Moscow\r\nDevConnect.bambu.com: cloud\r\n\r\n")


def test_hms_texts_parse_and_lookup(tmp_path):
    texts = parse(RAW, "ru")
    assert texts == {"0300040000020001": "Вентилятор обдува медленный", "03008003": "Спагетти"}
    (tmp_path / "hms_ru.json").write_text(json.dumps(RAW), encoding="utf-8")
    h = HmsTexts(tmp_path)
    assert h.text("0300_0400_0002_0001") == "Вентилятор обдува медленный"
    assert h.text("0300_8003") == "Спагетти" and h.text("FFFF_0000") == "" and len(h) == 2
    assert not h.needs_refresh()


def test_hms_texts_offline_keeps_old(tmp_path, monkeypatch):
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.URLError("offline")
    monkeypatch.setattr("urllib.request.urlopen", boom)
    h = HmsTexts(tmp_path)
    assert h.needs_refresh() and h.refresh() is False and h.text("0300_8003") == ""


def test_parse_notify():
    p = parse_notify(NOTIFY, "192.168.0.50")
    assert p == {"serial": "03919A0001", "host": "192.168.0.50", "model": "A1", "model_code": "N2S",
                 "name": "A1-Moscow", "connect": "cloud"}
    assert parse_notify("NOTIFY * HTTP/1.1\r\nNT: upnp:rootdevice\r\nUSN: x\r\n", "1.2.3.4") is None
    assert parse_notify(NOTIFY.replace("03919a0001", "uuid:abc-1"), "1.2.3.4") is None


@pytest.fixture
def hub(tmp_path):
    db = Database(":memory:")
    return Hub(db, demo.demo_config(), connect=False, config_path=tmp_path / "demo_config.json"), tmp_path


def test_demo_does_not_touch_main_config(hub, monkeypatch, tmp_path):
    h, folder = hub
    main = tmp_path / "main_config.json"
    monkeypatch.setattr(config, "CONFIG_PATH", main)
    h.set_grams_per_hour(30)
    assert (folder / "demo_config.json").exists() and not main.exists()


def test_mark_all_done(hub):
    h, _ = hub
    sn = demo.DEMO_PRINTERS[0].serial
    h.mark_all_done(sn)
    tasks = h.maintenance(sn)["tasks"]
    assert all(t["state"] == "ok" for t in tasks) and len(h.maintenance(sn)["log"]) == 12
    with pytest.raises(KeyError):
        h.mark_all_done("NOPE")


def test_hms_text_used_in_events(hub, tmp_path):
    h, _ = hub
    (tmp_path / "hms_ru.json").write_text(json.dumps(RAW), encoding="utf-8")
    h.hms_texts = HmsTexts(tmp_path)
    sn = demo.DEMO_PRINTERS[0].serial
    h.db.add_hms(sn, "0300_0400_0002_0001", "hms", 1.0e9 * 1.8)
    ev = h.hms_events(sn, 3650)[0]
    assert ev["text"] == "Вентилятор обдува медленный" and ev["url"].endswith("0300_0400_0002_0001")
    h.db.add_hms(sn, "0300_0300_0002_0002", "hms", 1.0e9 * 1.8)
    assert "Вентилятор хотэнда" in h.hms_events(sn, 3650)[0]["text"]  # нет в словаре — подсказка


def test_utilization(hub):
    h, _ = hub
    s = h.stats(None, 30)
    assert 0 <= s["period"]["utilization"] <= 100


def test_discover_one_at_a_time(hub, monkeypatch):
    h, _ = hub
    monkeypatch.setattr("bambu_monitor.discovery.discover", lambda s: [{"serial": "03919A0001", "host": "1.2.3.4"}])
    assert h.discover(2)[0]["known"] is False
    h._discover_lock.acquire()
    try:
        with pytest.raises(ValueError):
            h.discover(2)
    finally:
        h._discover_lock.release()
