"""Состояние принтера из сообщений MQTT.

A1 и P1 присылают только изменившиеся поля (дельты), поэтому их надо накладывать
на последнее полное состояние (ответ на pushall).
"""

import re
from typing import Any

HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")

ACTIVE_STATES = ("PREPARE", "RUNNING", "PAUSE", "SLICING")
END_STATES = ("FINISH", "FAILED")
FAN_STEPS = 15  # вентиляторы Bambu отдают скорость 0..15
IDLE_STAGES = (-1, 255)

# Этапы печати (поле stg_cur). Номера — ha-bambulab, pybambu/const.py; оставлены этапы A1/P1.
STAGES_RU = {
    0: "Печать", 1: "Выравнивание стола", 2: "Нагрев стола", 3: "Компенсация вибраций",
    4: "Смена прутка", 5: "Пауза (M400)", 6: "Пауза: кончился пруток", 7: "Нагрев сопла",
    8: "Калибровка экструзии", 9: "Сканирование стола", 10: "Проверка первого слоя",
    11: "Определение типа стола", 13: "Парковка головы", 14: "Очистка сопла",
    15: "Проверка температуры экструдера", 16: "Пауза пользователем", 17: "Пауза: крышка",
    19: "Калибровка потока", 20: "Пауза: сбой температуры сопла",
    21: "Пауза: сбой температуры стола", 22: "Выгрузка прутка", 23: "Пауза: пропуск шагов",
    24: "Загрузка прутка", 25: "Калибровка шума моторов", 26: "Пауза: потеря связи с AMS",
    27: "Пауза: медленный вентилятор хотэнда", 30: "Пауза из G-кода",
    32: "Пауза: пруток налип на сопло", 33: "Пауза: ошибка резака",
    34: "Пауза: ошибка первого слоя", 35: "Пауза: засор сопла",
}


def stage_text(stage: int, gcode_state: str) -> str:
    """Этап по-русски; пусто в простое."""
    if stage in IDLE_STAGES or gcode_state in ("IDLE", "FINISH", "FAILED"):
        return ""
    return STAGES_RU.get(stage, f"этап {stage}")


def merge(base: dict, delta: dict) -> dict:
    """Новый словарь: delta поверх base, вложенные словари сливаются, остальное заменяется."""
    result = dict(base)
    for key, value in delta.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fan_percent(value: Any) -> int:
    return round(_num(value) / FAN_STEPS * 100)


def wifi_dbm(value: Any) -> int | None:
    text = str(value or "").lower().replace("dbm", "").strip()
    try:
        return int(text)
    except ValueError:
        return None


def current_tray(state: dict) -> dict:
    """Лоток, из которого сейчас идёт пруток: AMS / AMS lite или внешняя катушка."""
    ams = state.get("ams") or {}
    try:
        now = int(ams.get("tray_now", 255))
    except (TypeError, ValueError):
        now = 255
    if now == 254:
        return state.get("vt_tray") or {}
    if now >= 254:
        return {}
    unit, slot = divmod(now, 4)
    for box in ams.get("ams") or []:
        if str(box.get("id")) == str(unit):
            for tray in box.get("tray") or []:
                if str(tray.get("id")) == str(slot):
                    return tray
    return {}


def _color(tray: dict) -> str:
    color = str(tray.get("tray_color") or "")[:6]
    return f"#{color}" if HEX6.match(color) else ""


def all_trays(state: dict) -> list[dict]:
    """Все лотки AMS / AMS lite и внешняя катушка: что заправлено и сколько осталось."""
    ams = state.get("ams") or {}
    now = str(ams.get("tray_now", "255"))
    trays = []
    for box in ams.get("ams") or []:
        for tray in box.get("tray") or []:
            if not isinstance(tray, dict):
                continue
            try:
                unit, slot = int(box.get("id", 0)), int(tray.get("id", 0))
            except (TypeError, ValueError):
                continue
            trays.append({
                "slot": f"{unit + 1}-{slot + 1}" if unit else str(slot + 1),
                "type": str(tray.get("tray_type") or ""),
                "color": _color(tray),
                "remain": int(_num(tray.get("remain"), -1)),  # -1: неизвестно (катушка без RFID)
                "active": now == str(unit * 4 + slot),
            })
    ext = state.get("vt_tray") or {}
    if ext.get("tray_type"):
        trays.append({"slot": "внешн.", "type": str(ext.get("tray_type")), "color": _color(ext),
                      "remain": int(_num(ext.get("remain"), -1)), "active": now == "254"})
    return trays


def snapshot(state: dict) -> dict:
    """Короткий снимок для экрана и базы."""
    tray = current_tray(state)
    gcode_state = str(state.get("gcode_state") or "UNKNOWN")
    stage = int(_num(state.get("stg_cur"), -1))
    return {
        "gcode_state": gcode_state,
        "stage": stage,
        "stage_text": stage_text(stage, gcode_state),
        "file": state.get("subtask_name") or state.get("gcode_file") or "",
        "start_time": int(_num(state.get("gcode_start_time"))),
        "percent": int(_num(state.get("mc_percent"))),
        "remaining_min": int(_num(state.get("mc_remaining_time"))),
        "layer": int(_num(state.get("layer_num"))),
        "total_layers": int(_num(state.get("total_layer_num"))),
        "nozzle": round(_num(state.get("nozzle_temper")), 1),
        "nozzle_target": round(_num(state.get("nozzle_target_temper")), 1),
        "bed": round(_num(state.get("bed_temper")), 1),
        "bed_target": round(_num(state.get("bed_target_temper")), 1),
        "part_fan": fan_percent(state.get("cooling_fan_speed")),
        "hotend_fan": fan_percent(state.get("heatbreak_fan_speed")),
        "speed_level": int(_num(state.get("spd_lvl"), 2)),
        "wifi": wifi_dbm(state.get("wifi_signal")),
        "nozzle_diameter": str(state.get("nozzle_diameter") or ""),
        "nozzle_type": str(state.get("nozzle_type") or ""),
        "filament": str(tray.get("tray_type") or ""),
        "filament_color": _color(tray),
        "trays": all_trays(state),
        "print_error": int(_num(state.get("print_error"))),
        "hms": [dict(item) for item in state.get("hms") or [] if isinstance(item, dict)],
    }
