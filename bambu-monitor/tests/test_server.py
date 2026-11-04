import json
import threading
import urllib.error
import urllib.request

import pytest

from bambu_monitor import config, demo
from bambu_monitor.db import Database
from bambu_monitor.hub import Hub
from bambu_monitor.server import serve


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    db = Database(":memory:")
    demo.seed_history(db, 1_780_000_000.0)
    hub = Hub(db, demo.demo_config(), connect=False)
    httpd = serve(hub, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", hub, tmp_path
    httpd.shutdown()
    httpd.server_close()


def call(base, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_pages_and_reads(app):
    base, hub, _ = app
    with urllib.request.urlopen(base + "/") as r:
        assert b"Bambu Monitor" in r.read()
    status, printers = call(base, "/api/printers")
    assert status == 200 and len(printers) == 2 and printers[0]["online"] is False
    status, stats = call(base, "/api/stats?days=3650")
    assert status == 200 and stats["total"]["jobs"] > 10
    status, m = call(base, f"/api/maintenance?printer={demo.DEMO_PRINTERS[0].serial}")
    assert status == 200 and len(m["tasks"]) == 12
    assert call(base, "/api/maintenance?printer=NOPE")[0] == 404
    assert call(base, "/api/nothing")[0] == 404


def test_mark_done_and_validation(app):
    base, hub, _ = app
    sn = demo.DEMO_PRINTERS[0].serial
    assert call(base, "/api/maintenance/done", {"printer": sn, "task_id": "y_rail", "note": "масло"})[0] == 200
    tasks = call(base, f"/api/maintenance?printer={sn}")[1]["tasks"]
    assert next(t for t in tasks if t["id"] == "y_rail")["state"] == "ok"
    assert call(base, "/api/maintenance/done", {"printer": sn, "task_id": "bad"})[0] == 400


def test_config_hides_secrets_and_keeps_code(app):
    base, hub, tmp = app
    p = {"name": "A1 №1", "serial": "03919a0001", "host": "192.168.1.5", "model": "A1", "access_code": "12345678"}
    assert call(base, "/api/config/printer", p)[0] == 200
    pub = call(base, "/api/config")[1]
    mine = next(x for x in pub["printers"] if x["serial"] == "03919A0001")
    assert mine["access_code"] == "" and mine["has_access_code"] is True
    assert call(base, "/api/config/printer", {**p, "access_code": "", "host": "192.168.1.6"})[0] == 200
    saved = json.loads((tmp / "config.json").read_text(encoding="utf-8"))
    mine = next(x for x in saved["printers"] if x["serial"] == "03919A0001")
    assert mine["access_code"] == "12345678" and mine["host"] == "192.168.1.6"
    assert call(base, "/api/config/printer", {"name": "x"})[0] == 400
    assert call(base, "/api/config/printer", {**p, "serial": "bad serial!"})[0] == 400


def test_foreign_origin_blocked(app):
    base, *_ = app
    status, _ = call(base, "/api/config/printer/delete", {"serial": "X"}, {"Origin": "http://evil.example"})
    assert status == 403


def test_cloud_without_token(app):
    base, *_ = app
    assert call(base, "/api/cloud/import", {})[0] == 401


def test_second_server_on_same_port_fails(app):
    base, hub, _ = app
    port = int(base.rsplit(":", 1)[1])
    with pytest.raises(OSError):
        serve(hub, port)
