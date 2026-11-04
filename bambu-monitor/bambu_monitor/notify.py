"""Уведомления в Telegram: конец и сбой печати, пауза, HMS, обрыв связи, ТО.

Работают, даже когда браузер закрыт. Нужны токен бота (@BotFather) и id чата.
Отправка идёт в фоновом потоке (Outbox), чтобы не задерживать поток MQTT.
Токен — секрет: не попадает ни в тексты ошибок, ни в журнал.
"""

import json
import logging
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable

log = logging.getLogger(__name__)

API = "https://api.telegram.org"
TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,50}$")
CHAT_ID_RE = re.compile(r"^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$")
TEXT_LIMIT = 4000
CAPTION_LIMIT = 1000


def valid_token(token: str) -> bool:
    return bool(TOKEN_RE.match(token or ""))


def valid_chat_id(chat_id: str) -> bool:
    """Число (у групп с минусом) или @имя_канала."""
    return bool(CHAT_ID_RE.match(chat_id or ""))


def build_multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes,
                    content_type: str = "image/jpeg", boundary: str | None = None) -> tuple[bytes, str]:
    """Тело multipart/form-data и значение заголовка Content-Type."""
    boundary = boundary or uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
                     + value.encode("utf-8") + b"\r\n")
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
                 f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
                 + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _hide(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


def _call(request: urllib.request.Request, token: str, opener: Callable, timeout: float) -> None:
    try:
        with opener(request, timeout=timeout) as response:
            data = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            description = json.loads(exc.read() or b"{}").get("description") or exc.reason
        except (ValueError, OSError):
            description = exc.reason
        raise ConnectionError(_hide(f"Telegram: {description}", token)) from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or type(exc).__name__
        raise ConnectionError(_hide(f"Telegram недоступен: {reason}", token)) from None
    if not data.get("ok"):
        raise ConnectionError(_hide(f"Telegram: {data.get('description') or 'ошибка'}", token))


def send_message(token: str, chat_id: str, text: str, opener: Callable = urllib.request.urlopen,
                 timeout: float = 10.0) -> None:
    body = json.dumps({"chat_id": chat_id, "text": text[:TEXT_LIMIT],
                       "disable_web_page_preview": True}).encode("utf-8")
    request = urllib.request.Request(f"{API}/bot{token}/sendMessage", data=body,
                                     headers={"Content-Type": "application/json"})
    _call(request, token, opener, timeout)


def send_photo(token: str, chat_id: str, jpeg: bytes, caption: str = "",
               opener: Callable = urllib.request.urlopen, timeout: float = 20.0) -> None:
    body, content_type = build_multipart({"chat_id": chat_id, "caption": caption[:CAPTION_LIMIT]},
                                         "photo", "photo.jpg", jpeg)
    request = urllib.request.Request(f"{API}/bot{token}/sendPhoto", data=body,
                                     headers={"Content-Type": content_type})
    _call(request, token, opener, timeout)


class Outbox:
    """Очередь сообщений с фоновым потоком; send(text, extra) вызывается по одному, по порядку."""

    def __init__(self, send: Callable[[str, object], None], max_queue: int = 50,
                 min_interval: float = 1.0) -> None:
        self._send = send
        self._queue: queue.Queue = queue.Queue(maxsize=max_queue)
        self._min_interval = min_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def put(self, text: str, extra: object = None) -> bool:
        """False — очередь полна, сообщение отброшено."""
        try:
            self._queue.put_nowait((text, extra))
            return True
        except queue.Full:
            log.warning("Telegram: очередь полна, сообщение пропущено")
            return False

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="telegram", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def drain(self, timeout: float = 2.0) -> bool:
        """Дождаться, пока все сообщения обработаны (для тестов)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False

    def _run(self) -> None:
        last = -self._min_interval
        while not self._stop.is_set():
            try:
                text, extra = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                wait = self._min_interval - (time.monotonic() - last)
                if wait > 0 and self._stop.wait(wait):
                    return
                self._send(text, extra)
            except Exception as exc:  # noqa: BLE001 — сбой одного сообщения не останавливает очередь
                log.warning("Telegram: не отправлено: %s", exc)
            finally:
                last = time.monotonic()
                self._queue.task_done()
