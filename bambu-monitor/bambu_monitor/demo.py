"""Демо-режим: два выдуманных принтера и история за 60 дней — посмотреть приложение без принтера."""

import random
import threading
import time

from .config import Config, Printer
from .db import Database
from .state import merge

DEMO_PRINTERS = (
    Printer(name="Демо A1 №1", serial="DEMO00A1000001", host="0.0.0.0", model="A1"),
    Printer(name="Демо A1 №2", serial="DEMO00A1000002", host="0.0.0.0", model="A1"),
)
NAMES = ("Кронштейн_PETG", "Шайба_D200", "Почтовый_ящик", "Корпус_RPi", "Ёлочная_игрушка", "Накладка_кнопки")


def demo_config() -> Config:
    return Config(printers=DEMO_PRINTERS, grams_per_hour=25.0)


def seed_history(db: Database, now: float, days: int = 60, rng: random.Random | None = None) -> None:
    rng = rng or random.Random(42)
    for printer in DEMO_PRINTERS:
        t = now - days * 86400
        while t < now - 6 * 3600:
            hours = rng.uniform(0.5, 9)
            failed = rng.random() < 0.08
            end = t + hours * 3600 * (rng.uniform(0.1, 0.8) if failed else 1)
            db.save_job({
                "id": f"{printer.serial}:{int(t)}", "serial": printer.serial,
                "name": rng.choice(NAMES), "started": t, "ended": end, "last_seen": end,
                "status": "failed" if failed else "finished", "percent": 40 if failed else 100,
                "layers": 0, "total_layers": 0,
                "filament": rng.choice(("PETG", "PETG", "PETG", "PLA")),
                "weight_g": round((end - t) / 3600 * rng.uniform(15, 35), 1),
                "weight_src": "estimate", "source": "lan",
            })
            t = end + rng.uniform(0.3, 20) * 3600
        db.add_maint(printer.serial, "fans", now - 3 * 86400, "демо")
        db.add_maint(printer.serial, "x_rail", now - 25 * 86400, "демо")
        db.add_maint(printer.serial, "y_rail", now - 40 * 86400, "демо")


def _report(step: int, start: float, length: int) -> dict:
    percent = min(100, int(step / length * 100))
    running = step < length
    return {
        "gcode_state": "RUNNING" if running else "FINISH",
        "subtask_name": "Демо_деталь_PETG",
        "gcode_start_time": str(int(start)),
        "mc_percent": percent,
        "mc_remaining_time": max(0, (length - step) // 6),
        "layer_num": step, "total_layer_num": length,
        "nozzle_temper": 240 + random.uniform(-1.5, 1.5) if running else 40.0,
        "nozzle_target_temper": 240 if running else 0,
        "bed_temper": 70 + random.uniform(-0.5, 0.5) if running else 35.0,
        "bed_target_temper": 70 if running else 0,
        "cooling_fan_speed": "6" if running else "0",
        "heatbreak_fan_speed": "15" if running else "0",
        "wifi_signal": f"-{random.randint(40, 60)}dBm",
        "nozzle_diameter": "0.4",
        "hms": [{"attr": 0x03000300, "code": 0x00020002}] if 3 < step < 30 else [],
        "stg_cur": (2 if step < 2 else 0) if running else -1,
        "ams": {"tray_now": "0", "ams": [{"id": "0", "tray": [
            {"id": "0", "tray_type": "PETG", "tray_color": "FF6A13FF", "remain": 80 - step // 4},
            {"id": "1", "tray_type": "PETG", "tray_color": "000000FF", "remain": 35},
            {"id": "2", "tray_type": "PLA", "tray_color": "FFFFFFFF", "remain": -1},
            {"id": "3"}]}]},
    }


def run_live(on_state, stop: threading.Event, tick: float = 5.0, length: int = 120) -> None:
    """Первый демо-принтер «печатает» задание из length шагов, потом начинает новое."""
    serial = DEMO_PRINTERS[0].serial
    state: dict = {}
    while not stop.is_set():
        start = time.time()
        for step in range(length + 3):
            if stop.wait(tick):
                return
            state = merge(state, _report(step, start, length))
            on_state(serial, state, time.time())
