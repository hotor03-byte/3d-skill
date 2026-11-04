import json
from types import SimpleNamespace

from bambu_monitor.config import Printer
from bambu_monitor.mqtt_link import PrinterLink


class Code:
    def __init__(self, failure): self.is_failure = failure
    def __str__(self): return "Not authorized" if self.is_failure else "Success"


def make_link(seen):
    p = Printer(name="A1", serial="03919A0001", host="127.0.0.1", access_code="12345678")
    return PrinterLink(p, lambda serial, state, now: seen.append((serial, state)))


def msg(obj):
    return SimpleNamespace(payload=json.dumps(obj).encode())


def test_deltas_merge_into_full_state():
    seen = []
    link = make_link(seen)
    link._on_message(None, None, msg({"print": {"gcode_state": "RUNNING", "mc_percent": 5, "nozzle_temper": 240}}))
    link._on_message(None, None, msg({"print": {"mc_percent": 6}}))
    link._on_message(None, None, msg({"mc_print": {"command": "push_info"}}))  # не print — пропуск
    link._on_message(None, None, SimpleNamespace(payload=b"not json"))
    assert len(seen) == 2
    assert seen[-1][1] == {"gcode_state": "RUNNING", "mc_percent": 6, "nozzle_temper": 240}
    assert link.report_topic == "device/03919A0001/report"


def test_connect_failure_and_success():
    link = make_link([])
    published = []
    client = SimpleNamespace(subscribe=lambda t: published.append(("sub", t)))
    link._on_connect(client, None, None, Code(True), None)
    assert not link.connected and "код доступа" in link.last_error
    link._client = SimpleNamespace(publish=lambda t, p: published.append((t, json.loads(p))))
    link._on_connect(client, None, None, Code(False), None)
    assert link.connected and published[0] == ("sub", "device/03919A0001/report")
    assert published[1][0] == "device/03919A0001/request"
    assert published[1][1]["pushing"]["command"] == "pushall"


def test_no_access_code_does_not_connect():
    p = Printer(name="A1", serial="X1", host="127.0.0.1")
    link = PrinterLink(p, lambda *a: None)
    link.start()
    assert link.last_error == "не задан код доступа"
