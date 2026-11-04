"""Сердце приложения: настройки, база, подключения к принтерам, живые снимки."""

import csv
import io
import logging
import threading
import time
from dataclasses import replace
from pathlib import Path

from . import camera, cloud, config, discovery, notify
from .db import Database
from .hms import hms_code, hms_hint, hms_url, print_error_code
from .hms_texts import HmsTexts
from .maintenance import DEFAULT_TASKS
from .mqtt_link import PrinterLink
from .state import ACTIVE_STATES, END_STATES
from .stats import Prices, daily_hours, filament_split, job_cost, maintenance_view, summary
from .tracker import Tracker

log = logging.getLogger(__name__)
OFFLINE_AFTER = 180.0  # с без сообщений — считаем, что принтер не на связи
MAINT_CACHE_TTL = 300.0  # с: счётчики ТО на карточках пересчитываются не чаще
CAMERA_CACHE = 10.0      # с: кадр камеры переиспользуется — слабый процессор A1 не нагружаем
OFFLINE_ALERT = 600.0    # с без связи — сообщение в Telegram
WATCH_EVERY = 60.0       # с между проверками связи и ТО
CSV_FIELDS = ("Начало", "Конец", "Принтер", "Файл", "Итог", "Часы", "Материал", "Вес, г",
              "Вес", "Себестоимость, ₽")
JOB_RU = {"running": "идёт", "finished": "готово", "failed": "сбой/отмена"}
TASK_IDS = frozenset(t.id for t in DEFAULT_TASKS)


class Hub:
    def __init__(self, db: Database, cfg: config.Config, connect: bool = True,
                 config_path: Path | None = None, hms_texts: HmsTexts | None = None) -> None:
        self.db = db
        self.cfg = cfg
        self.config_path = config_path  # None — основной data/config.json
        self.hms_texts = hms_texts
        self.tracker = Tracker(db, cfg.grams_per_hour)
        self._links: dict[str, PrinterLink] = {}
        self._live: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._discover_lock = threading.Lock()
        self._maint_cache: dict[str, tuple[float, int, int]] = {}
        self._camera_cache: dict[str, tuple[float, bytes]] = {}
        self._camera_locks: dict[str, threading.Lock] = {}
        self._ended_at: dict[str, float] = {}      # когда принтер закончил (ждёт снятия детали)
        self._offline_since: dict[str, float] = {}
        self._offline_told: set[str] = set()
        self._due_seen: dict[str, int] = {}
        self._outbox = notify.Outbox(self._telegram_send)
        self._outbox.start()
        self._watch_stop = threading.Event()
        self._connect = connect
        if connect:
            for printer in cfg.printers:
                self._start_link(printer)
            threading.Thread(target=self._watch_loop, name="watch", daemon=True).start()

    # --- подключения ---
    def _start_link(self, printer: config.Printer) -> None:
        link = PrinterLink(printer, self.on_state)
        self._links[printer.serial] = link
        link.start()

    def _stop_link(self, serial: str) -> None:
        link = self._links.pop(serial, None)
        if link:
            link.stop()
        with self._lock:
            self._live.pop(serial, None)

    def on_state(self, serial: str, state: dict, now: float) -> None:
        snap = self.tracker.update(serial, state, now)
        with self._lock:
            prev = self._live.get(serial)
            self._live[serial] = {**snap, "updated": now}
        self._on_change(serial, prev, snap, now)

    def stop(self) -> None:
        self._watch_stop.set()
        self._outbox.stop()
        for serial in list(self._links):
            self._stop_link(serial)

    # --- события и Telegram ---
    def _name(self, serial: str) -> str:
        return next((p.name for p in self.cfg.printers if p.serial == serial), serial)

    @staticmethod
    def _codes(snap: dict) -> set[str]:
        codes = set()
        for item in snap.get("hms") or []:
            try:
                codes.add(hms_code(item.get("attr", 0), item.get("code", 0)))
            except (TypeError, ValueError):
                continue
        error = print_error_code(snap.get("print_error"))
        return codes | {error} if error else codes

    def _on_change(self, serial: str, prev: dict | None, snap: dict, now: float) -> None:
        state = snap["gcode_state"]
        old = prev.get("gcode_state") if prev else None
        if state in END_STATES:
            if old != state:
                self._ended_at[serial] = now
        else:
            self._ended_at.pop(serial, None)
        if prev is None:
            return  # первое сообщение после запуска — не повод для уведомления
        name, file = self._name(serial), snap["file"] or "без имени"
        if old != state:
            if state == "FINISH":
                self._tell(f"✅ {name}: печать готова — {file}. Снимите деталь.", serial)
            elif state == "FAILED":
                self._tell(f"❌ {name}: печать прервана — {file}", serial)
            elif state == "PAUSE":
                reason = snap["stage_text"] or "причина не указана"
                self._tell(f"⏸ {name}: пауза — {reason} ({file})", serial)
            elif state == "IDLE" and old in ACTIVE_STATES:
                self._tell(f"⏹ {name}: печать отменена — {file}")
        model = next((p.model for p in self.cfg.printers if p.serial == serial), "A1")
        for code in sorted(self._codes(snap) - self._codes(prev)):
            self._tell(f"⚠️ {name}: HMS {code} — {self._hms_info(code, model)['text']}")

    def _tell(self, text: str, photo_of: str | None = None) -> None:
        if self.cfg.telegram_token and self.cfg.telegram_chat_id:
            self._outbox.put(text, photo_of)

    def _telegram_send(self, text: str, photo_of: object) -> None:
        """Выполняется в потоке Outbox: снимок камеры и сеть не задерживают MQTT."""
        token, chat = self.cfg.telegram_token, self.cfg.telegram_chat_id
        if not token or not chat:
            return
        photo = None
        if isinstance(photo_of, str):
            try:
                photo = self.camera(photo_of)
            except (ConnectionError, ValueError, KeyError) as exc:
                log.info("Фото к уведомлению не получено: %s", exc)
        if photo:
            notify.send_photo(token, chat, photo, text)
        else:
            notify.send_message(token, chat, text)

    def telegram_test(self) -> None:
        if not self.cfg.telegram_token or not self.cfg.telegram_chat_id:
            raise ValueError("Сначала сохраните токен бота и id чата")
        notify.send_message(self.cfg.telegram_token, self.cfg.telegram_chat_id,
                            "✅ Bambu Monitor: связь есть, уведомления будут приходить сюда.")

    def _watch_loop(self) -> None:
        while not self._watch_stop.wait(WATCH_EVERY):
            try:
                self.watch_once(time.time())
            except Exception:  # noqa: BLE001 — сторож не должен умирать
                log.exception("Сторож связи и ТО")

    def watch_once(self, now: float) -> None:
        """Обрыв связи дольше OFFLINE_ALERT и новые просроченные работы ТО — в Telegram."""
        for p in self.cfg.printers:
            self._watch_link(p, now)
            due, _ = self._maint_counts(p, now)
            if due > self._due_seen.get(p.serial, due):
                self._tell(f"🔧 {p.name}: пора ТО — просрочено работ: {due}. Вкладка «Обслуживание».")
            self._due_seen[p.serial] = due

    def _watch_link(self, p: config.Printer, now: float) -> None:
        link = self._links.get(p.serial)
        if link is None:
            return
        if link.connected:
            self._offline_since.pop(p.serial, None)
            if p.serial in self._offline_told:
                self._offline_told.discard(p.serial)
                self._tell(f"🔌 {p.name}: снова на связи")
            return
        if not link.last_message:
            return  # ни разу не был на связи — об этом говорит карточка, не Telegram
        since = self._offline_since.setdefault(p.serial, now)
        if now - since >= OFFLINE_ALERT and p.serial not in self._offline_told:
            self._offline_told.add(p.serial)
            self._tell(f"📴 {p.name}: нет связи {int((now - since) // 60)} мин "
                       f"({link.last_error or 'принтер не отвечает'})")

    # --- камера ---
    def camera(self, serial: str) -> bytes:
        printer = self._printer(serial)
        if not self._connect:
            raise ConnectionError("В демо-режиме камеры нет")
        if not printer.access_code:
            raise ValueError("Не задан код доступа")
        lock = self._camera_locks.setdefault(serial, threading.Lock())
        with lock:  # одно подключение к камере за раз
            cached = self._camera_cache.get(serial)
            if cached and time.time() - cached[0] < CAMERA_CACHE:
                return cached[1]
            jpeg = camera.capture(printer.host, printer.access_code)
            self._camera_cache[serial] = (time.time(), jpeg)
            return jpeg

    # --- настройки ---
    def _save_config(self) -> None:
        config.save(self.cfg, self.config_path)

    def _printer(self, serial: str) -> config.Printer:
        printer = next((p for p in self.cfg.printers if p.serial == serial), None)
        if printer is None:
            raise KeyError("Нет такого принтера")
        return printer

    def save_printer(self, raw: dict) -> None:
        printer = config.validate_printer(raw)
        self.cfg = config.upsert_printer(self.cfg, printer)
        self._save_config()
        self._maint_cache.pop(printer.serial, None)
        self._stop_link(printer.serial)  # переподключаем только изменённый принтер
        if self._connect:
            self._start_link(self._printer(printer.serial))

    def delete_printer(self, serial: str) -> None:
        self.cfg = config.remove_printer(self.cfg, serial)
        self._save_config()
        self._stop_link(serial)

    def update_settings(self, raw: dict) -> None:
        token = str(raw.get("telegram_token") or "").strip()
        if token and not notify.valid_token(token):
            raise ValueError("Токен бота не похож на настоящий (вид: 123456789:AA…)")
        chat = str(raw.get("telegram_chat_id") or "").strip()
        if chat and not notify.valid_chat_id(chat):
            raise ValueError("Id чата — число (у групп с минусом) или @имя_канала")
        self.cfg = config.validate_settings(self.cfg, raw)
        self.tracker.grams_per_hour = self.cfg.grams_per_hour
        self._maint_cache.clear()
        self._save_config()

    def set_grams_per_hour(self, value: float) -> None:
        if not 1 <= value <= 500:
            raise ValueError("Расход должен быть от 1 до 500 г/ч")
        self.cfg = replace(self.cfg, grams_per_hour=value)
        self.tracker.grams_per_hour = value
        self._maint_cache.clear()
        self._save_config()

    def discover(self, seconds: float) -> list[dict]:
        # один поиск за раз: сокеты на портах 2021/1990 общие
        if not self._discover_lock.acquire(blocking=False):
            raise ValueError("Поиск уже идёт — подождите несколько секунд")
        try:
            found = discovery.discover(seconds)
        finally:
            self._discover_lock.release()
        known = {p.serial for p in self.cfg.printers}
        return [{**p, "known": p["serial"] in known} for p in found]

    # --- HMS ---
    def _hms_info(self, code: str, model: str) -> dict:
        text = self.hms_texts.text(code) if self.hms_texts else ""
        return {"text": text or hms_hint(code), "url": hms_url(code, model)}

    # --- данные для экрана ---
    def printers(self) -> list[dict]:
        now = time.time()
        result = []
        for p in self.cfg.printers:
            link = self._links.get(p.serial)
            with self._lock:
                live = dict(self._live.get(p.serial, {}))
            # с подключением — по живому MQTT-соединению (простаивающий принтер может молчать),
            # без него (демо) — по свежести данных
            fresh = now - live.get("updated", 0) < OFFLINE_AFTER
            online = bool(live) and (link.connected if link else fresh)
            hms = [{"code": row["code"], "kind": row["kind"], "since": row["first_seen"],
                    **self._hms_info(row["code"], p.model)}
                   for row in self.db.open_hms(p.serial).values()]
            due, soon = self._maint_counts(p, now)
            result.append({
                "name": p.name, "serial": p.serial, "model": p.model, "host": p.host,
                "online": online,
                "error": link.last_error if link else "",
                "live": live,
                "hms": hms,
                "finished_at": self._ended_at.get(p.serial),
                "maint_due": due,
                "maint_soon": soon,
            })
        return result

    def _maint_counts(self, printer: config.Printer, now: float) -> tuple[int, int]:
        """Сколько работ ТО просрочено и скоро; кэш на MAINT_CACHE_TTL — история не пересчитывается каждые 5 с."""
        cached = self._maint_cache.get(printer.serial)
        if cached and now - cached[0] < MAINT_CACHE_TTL:
            return cached[1], cached[2]
        maint = maintenance_view(self.db.jobs(printer.serial), self.db.last_maint(printer.serial), now,
                                 self.cfg.grams_per_hour, printer.hours_before)
        due = sum(1 for m in maint if m["state"] == "due")
        soon = sum(1 for m in maint if m["state"] == "soon")
        self._maint_cache[printer.serial] = (now, due, soon)
        return due, soon

    def _hours_before(self, serial: str | None) -> float:
        return sum(p.hours_before for p in self.cfg.printers if serial in (None, p.serial))

    def stats(self, serial: str | None, days: int) -> dict:
        now = time.time()
        since = now - days * 86400
        all_jobs = self.db.jobs(serial)
        period = [j for j in all_jobs if j["started"] >= since]
        gph = self.cfg.grams_per_hour
        names = {p.serial: p.name for p in self.cfg.printers}
        printer_count = 1 if serial else max(1, len(self.cfg.printers))
        prices = Prices.from_config(self.cfg)
        period_summary = summary(period, now, gph, prices=prices)
        return {
            "total": summary(all_jobs, now, gph, self._hours_before(serial), prices),
            "period": {**period_summary,
                       "utilization": round(period_summary["hours"] / (days * 24 * printer_count) * 100, 1)},
            "days": days,
            "daily": daily_hours(period, now, since),
            "filament": filament_split(period, now, gph),
            "names": names,
            "jobs": [{**j, "printer": names.get(j["serial"], j["serial"]),
                      "cost_rub": round(job_cost(j, gph, now, prices))} for j in all_jobs[:200]],
        }

    def jobs_csv(self, serial: str | None, days: int) -> str:
        """Задания за период для Excel: разделитель «;», дробная часть через запятую."""
        now = time.time()
        names = {p.serial: p.name for p in self.cfg.printers}
        prices, gph = Prices.from_config(self.cfg), self.cfg.grams_per_hour
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
        writer.writerow(CSV_FIELDS)
        for j in self.db.jobs(serial, now - days * 86400):
            end = j["ended"] or (now if j["status"] == "running" else j["last_seen"]) or j["started"]
            writer.writerow((
                _fmt_time(j["started"]), _fmt_time(j["ended"]), names.get(j["serial"], j["serial"]),
                j["name"] or "", JOB_RU.get(j["status"], j["status"]),
                _fmt_num((end - j["started"]) / 3600, 2), j["filament"] or "",
                _fmt_num(j["weight_g"] or 0, 0), "облако" if j["weight_src"] == "cloud" else "оценка",
                _fmt_num(job_cost(j, gph, now, prices), 0),
            ))
        return out.getvalue()

    def maintenance(self, serial: str) -> dict:
        printer = self._printer(serial)
        now = time.time()
        return {
            "tasks": maintenance_view(self.db.jobs(serial), self.db.last_maint(serial), now,
                                      self.cfg.grams_per_hour, printer.hours_before),
            "log": self.db.maint_log(serial),
        }

    def mark_done(self, serial: str, task_id: str, note: str = "") -> None:
        self._printer(serial)
        if task_id not in TASK_IDS:
            raise KeyError("Нет такой работы")
        self.db.add_maint(serial, task_id, time.time(), note)
        self._maint_cache.pop(serial, None)

    def mark_all_done(self, serial: str, note: str = "") -> None:
        """Стартовая отметка: принтер только что полностью обслужен."""
        self._printer(serial)
        now = time.time()
        for task_id in sorted(TASK_IDS):
            self.db.add_maint(serial, task_id, now, note or "стартовая отметка: всё обслужено")
        self._maint_cache.pop(serial, None)

    def hms_events(self, serial: str | None, days: int) -> list[dict]:
        models = {p.serial: p.model for p in self.cfg.printers}
        names = {p.serial: p.name for p in self.cfg.printers}
        rows = self.db.hms_events(serial, time.time() - days * 86400)
        return [{**r, "printer": names.get(r["serial"], r["serial"]),
                 **self._hms_info(r["code"], models.get(r["serial"], "A1"))} for r in rows]

    def samples(self, serial: str, hours: float) -> list[dict]:
        return self.db.samples(serial, time.time() - hours * 3600)

    def cloud_import(self) -> dict:
        if not self.cfg.cloud_token:
            raise PermissionError("Нет токена облака — запустите cloud_login.py")
        tasks = cloud.fetch_tasks(self.cfg.cloud_token, self.cfg.cloud_region)
        result = cloud.import_tasks(self.db, tasks)
        self.tracker.forget()  # задания в базе изменились снаружи
        self._maint_cache.clear()
        return result


def _fmt_time(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""


def _fmt_num(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".replace(".", ",")
