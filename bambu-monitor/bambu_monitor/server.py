"""Локальный веб-сервер: страница и JSON-API. Слушает только 127.0.0.1."""

import json
import logging
import socket
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .hub import Hub

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 64 * 1024


def _int(query: dict, key: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(query.get(key, [default])[0])))
    except (TypeError, ValueError):
        return default


def make_handler(hub: Hub) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "BambuMonitor/1.0"

        def log_message(self, fmt: str, *args) -> None:  # тише в консоли
            log.debug(fmt, *args)

        def _send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            self._send_rest(body, kind)

        def _send_rest(self, body: bytes, kind: str) -> None:
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status: int = 200) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _error(self, status: int, message: str) -> None:
            self._json({"error": message}, status)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("Слишком большой запрос")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("Ожидался объект JSON")
            return data

        def _same_origin(self) -> bool:
            # защита от запросов с чужих сайтов к локальному серверу
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            return origin is None or origin in (f"http://{host}",)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            q = parse_qs(url.query)
            serial = (q.get("printer") or [None])[0] or None
            try:
                if url.path in ("/", "/index.html"):
                    body = (STATIC / "index.html").read_bytes()
                    self._send(200, body, "text/html; charset=utf-8")
                elif url.path == "/api/printers":
                    self._json(hub.printers())
                elif url.path == "/api/stats":
                    self._json(hub.stats(serial, _int(q, "days", 30, 1, 3650)))
                elif url.path == "/api/maintenance" and serial:
                    self._json(hub.maintenance(serial))
                elif url.path == "/api/hms":
                    self._json(hub.hms_events(serial, _int(q, "days", 90, 1, 3650)))
                elif url.path == "/api/samples" and serial:
                    self._json(hub.samples(serial, _int(q, "hours", 6, 1, 720)))
                elif url.path == "/api/config":
                    self._json(config.public_view(hub.cfg))
                elif url.path == "/api/discover":
                    self._json(hub.discover(_int(q, "seconds", 6, 2, 20)))
                elif url.path == "/api/camera" and serial:
                    self._send(200, hub.camera(serial), "image/jpeg")
                elif url.path == "/api/jobs.csv":
                    body = "\ufeff" + hub.jobs_csv(serial, _int(q, "days", 30, 1, 3650))  # BOM — для Excel
                    self.send_response(200)
                    self.send_header("Content-Disposition", 'attachment; filename="jobs.csv"')
                    self._send_rest(body.encode("utf-8"), "text/csv; charset=utf-8")
                else:
                    self._error(HTTPStatus.NOT_FOUND, "Не найдено")
            except KeyError as exc:
                self._error(HTTPStatus.NOT_FOUND, str(exc.args[0] if exc.args else exc))
            except ValueError as exc:
                self._error(HTTPStatus.CONFLICT, str(exc))
            except ConnectionError as exc:
                self._error(HTTPStatus.BAD_GATEWAY, str(exc))
            except Exception:  # noqa: BLE001
                log.exception("GET %s", url.path)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Внутренняя ошибка, см. консоль")

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            try:
                body = self._body()  # тело читаем всегда, иначе Windows рвёт соединение
                if not self._same_origin():
                    self._error(HTTPStatus.FORBIDDEN, "Чужой источник запроса")
                    return
                if url.path == "/api/maintenance/done":
                    hub.mark_done(str(body.get("printer", "")), str(body.get("task_id", "")),
                                  str(body.get("note", "")))
                    self._json({"ok": True})
                elif url.path == "/api/maintenance/done_all":
                    hub.mark_all_done(str(body.get("printer", "")), str(body.get("note", "")))
                    self._json({"ok": True})
                elif url.path == "/api/config/printer":
                    hub.save_printer(body)
                    self._json({"ok": True})
                elif url.path == "/api/config/printer/delete":
                    hub.delete_printer(str(body.get("serial", "")))
                    self._json({"ok": True})
                elif url.path == "/api/config/settings":
                    hub.update_settings(body)
                    self._json({"ok": True})
                elif url.path == "/api/telegram/test":
                    hub.telegram_test()
                    self._json({"ok": True})
                elif url.path == "/api/cloud/import":
                    self._json(hub.cloud_import())
                else:
                    self._error(HTTPStatus.NOT_FOUND, "Не найдено")
            except (ValueError, KeyError) as exc:
                self._error(HTTPStatus.BAD_REQUEST, str(exc.args[0] if exc.args else exc))
            except PermissionError as exc:
                self._error(HTTPStatus.UNAUTHORIZED, str(exc))
            except ConnectionError as exc:
                self._error(HTTPStatus.BAD_GATEWAY, str(exc))
            except Exception:  # noqa: BLE001
                log.exception("POST %s", url.path)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Внутренняя ошибка, см. консоль")

    return Handler


class ExclusiveServer(ThreadingHTTPServer):
    # На Windows SO_REUSEADDR позволяет двум процессам занять один порт — запрещаем,
    # чтобы второй запуск понял, что приложение уже работает.
    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(hub: Hub, port: int) -> ThreadingHTTPServer:
    httpd = ExclusiveServer(("127.0.0.1", port), make_handler(hub))
    httpd.daemon_threads = True
    return httpd
