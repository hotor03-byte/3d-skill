"""Подключение к принтеру Bambu Lab по локальной сети (MQTT over TLS, порт 8883).

Только чтение: подписка на device/<серийный>/report и запрос полного состояния (pushall).
Команды управления не отправляются — так работает и в облачном режиме принтера.
"""

import json
import logging
import ssl
import threading
import time
from typing import Callable

import paho.mqtt.client as mqtt

from .config import Printer
from .state import merge

log = logging.getLogger(__name__)

PORT = 8883
USERNAME = "bblp"
PUSHALL_EVERY = 600.0  # с; чаще не надо — A1/P1 слабые


def pushall_message(sequence: int) -> str:
    return json.dumps({"pushing": {"sequence_id": str(sequence), "command": "pushall",
                                   "version": 1, "push_target": 1}})


class PrinterLink:
    """Один принтер: держит соединение, сливает дельты в полное состояние."""

    def __init__(self, printer: Printer, on_state: Callable[[str, dict, float], None]) -> None:
        self.printer = printer
        self._on_state = on_state
        self._state: dict = {}
        self._lock = threading.Lock()
        self._sequence = 0
        self._stop = threading.Event()
        self.connected = False
        self.last_message = 0.0
        self.last_error = ""
        self._client = self._make_client()
        self._timer: threading.Thread | None = None

    def _make_client(self) -> mqtt.Client:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id=f"bambu-monitor-{self.printer.serial[-6:]}")
        client.username_pw_set(USERNAME, self.printer.access_code)
        # У принтера самоподписанный сертификат; соединение остаётся шифрованным,
        # но подлинность не проверяется — работаем только в своей локальной сети.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        client.tls_set_context(context)
        client.reconnect_delay_set(min_delay=5, max_delay=120)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_connect_fail = self._on_connect_fail
        client.on_message = self._on_message
        return client

    @property
    def report_topic(self) -> str:
        return f"device/{self.printer.serial}/report"

    @property
    def request_topic(self) -> str:
        return f"device/{self.printer.serial}/request"

    def start(self) -> None:
        if not self.printer.access_code:
            self.last_error = "не задан код доступа"
            return
        self._client.connect_async(self.printer.host, PORT, keepalive=60)
        self._client.loop_start()
        self._timer = threading.Thread(target=self._pushall_loop, daemon=True)
        self._timer.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._client.disconnect()
            self._client.loop_stop()
        except Exception:  # noqa: BLE001 — при остановке ошибки не важны
            log.debug("stop %s", self.printer.serial, exc_info=True)

    def request_pushall(self) -> None:
        if not self.connected:
            return
        self._sequence += 1
        self._client.publish(self.request_topic, pushall_message(self._sequence))

    def _pushall_loop(self) -> None:
        while not self._stop.wait(PUSHALL_EVERY):
            self.request_pushall()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            self.connected = False
            self.last_error = f"отказ подключения: {reason_code} (проверьте код доступа)"
            log.warning("%s: %s", self.printer.name, self.last_error)
            return
        self.connected = True
        self.last_error = ""
        client.subscribe(self.report_topic)
        self.request_pushall()
        log.info("%s: подключено", self.printer.name)

    def _on_connect_fail(self, client, userdata) -> None:
        self.connected = False
        self.last_error = f"принтер {self.printer.host} не отвечает (включён? тот же Wi-Fi? верный IP?)"
        log.warning("%s: %s", self.printer.name, self.last_error)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        self.connected = False
        if not self._stop.is_set():
            self.last_error = f"нет связи: {reason_code}"
            log.warning("%s: %s", self.printer.name, self.last_error)

    def _on_message(self, client, userdata, message) -> None:
        try:
            payload = json.loads(message.payload.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            log.debug("%s: не JSON", self.printer.name)
            return
        report = payload.get("print")
        if not isinstance(report, dict):
            return
        now = time.time()
        with self._lock:
            self._state = merge(self._state, report)
            state = self._state
        self.last_message = now
        try:
            self._on_state(self.printer.serial, state, now)
        except Exception:  # noqa: BLE001 — сбой обработки не должен рвать соединение
            log.exception("%s: ошибка обработки состояния", self.printer.name)
