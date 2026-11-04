"""Сквозная проверка: поддельный принтер на тестовом TLS-брокере -> PrinterLink -> Hub -> база."""
import asyncio
import json
import ssl
import subprocess
import threading
import time

import pytest

amqtt_broker = pytest.importorskip("amqtt.broker")
import paho.mqtt.client as mqtt  # noqa: E402

from bambu_monitor import mqtt_link  # noqa: E402
from bambu_monitor.config import Config, Printer  # noqa: E402
from bambu_monitor.db import Database  # noqa: E402
from bambu_monitor.hub import Hub  # noqa: E402

PORT = 18884
SN = "03919A9999999"


def wait_for(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    folder = tmp_path_factory.mktemp("tls")
    key, cert = folder / "key.pem", folder / "cert.pem"
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                        "-out", str(cert), "-days", "1", "-subj", "/CN=BBLtest"],
                       check=True, capture_output=True, env={"MSYS_NO_PATHCONV": "1", **__import__("os").environ})
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("нет openssl для тестового сертификата")
    cfg = {"listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{PORT}", "ssl": True,
                                     "certfile": str(cert), "keyfile": str(key)}},
           "plugins": {"amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}}}
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    async def run():
        b = amqtt_broker.Broker(cfg)
        await b.start()
        ready.set()
        await asyncio.Event().wait()

    threading.Thread(target=lambda: loop.run_until_complete(run()), daemon=True).start()
    assert ready.wait(10)
    yield


def fake_printer(full_state):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fake-printer")
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    c.tls_set_context(ctx)
    asked = []

    def on_message(client, userdata, msg):
        if json.loads(msg.payload).get("pushing", {}).get("command") == "pushall":
            asked.append(1)
            client.publish(f"device/{SN}/report", json.dumps({"print": full_state}))

    c.on_message = on_message
    c.on_connect = lambda client, *a: client.subscribe(f"device/{SN}/request")
    c.connect("127.0.0.1", PORT)
    c.loop_start()
    return c, asked


def test_full_print_cycle(broker, monkeypatch):
    monkeypatch.setattr(mqtt_link, "PORT", PORT)
    start = int(time.time())
    full = {"gcode_state": "RUNNING", "gcode_start_time": str(start), "subtask_name": "E2E", "mc_percent": 1,
            "nozzle_temper": 245.0, "bed_temper": 70.0, "hms": [], "print_error": 0,
            "ams": {"tray_now": "254"}, "vt_tray": {"tray_type": "PETG", "tray_color": "00AE42FF"}}
    printer, asked = fake_printer(full)
    assert wait_for(lambda: printer.is_connected())
    db = Database(":memory:")
    hub = Hub(db, Config(printers=(Printer(name="E2E", serial=SN, host="127.0.0.1", access_code="12345678"),)))
    try:
        assert wait_for(lambda: hub.printers()[0]["online"]), hub.printers()[0]["error"]
        assert asked, "приложение не запросило pushall"
        live = hub.printers()[0]["live"]
        assert live["gcode_state"] == "RUNNING" and live["filament"] == "PETG"
        printer.publish(f"device/{SN}/report", json.dumps({"print": {"mc_percent": 60}}))
        assert wait_for(lambda: hub.printers()[0]["live"]["percent"] == 60)
        printer.publish(f"device/{SN}/report", json.dumps({"print": {"hms": [{"attr": 0x03000400, "code": 0x00020001}]}}))
        assert wait_for(lambda: [h["code"] for h in hub.printers()[0]["hms"]] == ["0300_0400_0002_0001"])
        printer.publish(f"device/{SN}/report", json.dumps({"print": {"gcode_state": "FINISH", "hms": []}}))
        assert wait_for(lambda: db.jobs(SN) and db.jobs(SN)[0]["status"] == "finished")
        job = db.jobs(SN)[0]
        assert job["name"] == "E2E" and job["filament"] == "PETG" and job["percent"] == 100
        assert db.open_hms(SN) == {}
    finally:
        hub.stop()
        printer.loop_stop()
        printer.disconnect()
