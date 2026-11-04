"""Настройки приложения: data/config.json (лежит только на этом компьютере)."""

import json
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "config.json"
MODELS = ("A1", "A1 mini", "P1S", "P1P", "X1C")


@dataclass(frozen=True)
class Printer:
    name: str
    serial: str
    host: str
    access_code: str = ""
    model: str = "A1"
    hours_before: float = 0.0  # наработка до начала учёта, ч


@dataclass(frozen=True)
class Config:
    printers: tuple[Printer, ...] = ()
    grams_per_hour: float = 25.0  # оценка расхода, если вес задания неизвестен
    port: int = 8765
    cloud_token: str = ""
    cloud_region: str = "global"
    # себестоимость (₽): филамент за кг, электричество за кВт·ч, средняя мощность A1 при печати,
    # износ и амортизация за час печати
    filament_rub_kg: float = 1500.0
    kwh_rub: float = 6.5
    printer_watts: float = 95.0
    wear_rub_hour: float = 6.0
    telegram_token: str = ""   # секрет, в браузер не отдаётся
    telegram_chat_id: str = ""
    extra: dict = field(default_factory=dict)


# поле настройки → (подпись для ошибки, мин., макс.)
NUMERIC_SETTINGS = {
    "grams_per_hour": ("Расход, г/ч", 1, 500),
    "filament_rub_kg": ("Цена филамента, ₽/кг", 0, 100000),
    "kwh_rub": ("Цена электричества, ₽/кВт·ч", 0, 1000),
    "printer_watts": ("Мощность принтера, Вт", 0, 2000),
    "wear_rub_hour": ("Износ, ₽/ч", 0, 10000),
}


_lock = threading.Lock()


def validate_printer(raw: dict) -> Printer:
    name = str(raw.get("name", "")).strip()
    serial = str(raw.get("serial", "")).strip().upper()
    host = str(raw.get("host", "")).strip()
    model = str(raw.get("model", "A1")).strip()
    if not name or not serial or not host:
        raise ValueError("Нужны имя, серийный номер и IP-адрес принтера")
    if not serial.isalnum() or len(serial) > 32:
        raise ValueError("Серийный номер: только латинские буквы и цифры")
    if model not in MODELS:
        raise ValueError(f"Модель должна быть одной из: {', '.join(MODELS)}")
    try:
        hours_before = max(0.0, float(raw.get("hours_before") or 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Наработка до учёта — число часов") from exc
    return Printer(
        name=name[:60],
        serial=serial,
        host=host[:100],
        access_code=str(raw.get("access_code", "")).strip(),
        model=model,
        hours_before=hours_before,
    )


def load(path: Path | None = None) -> Config:
    path = path or CONFIG_PATH
    if not path.exists():
        return Config()
    raw = json.loads(path.read_text(encoding="utf-8"))
    printers = tuple(validate_printer(item) for item in raw.get("printers", []))
    return Config(
        printers=printers,
        grams_per_hour=float(raw.get("grams_per_hour", 25.0)),
        port=int(raw.get("port", 8765)),
        cloud_token=str(raw.get("cloud_token", "")),
        cloud_region=str(raw.get("cloud_region", "global")),
        telegram_token=str(raw.get("telegram_token", "")),
        telegram_chat_id=str(raw.get("telegram_chat_id", "")),
        **{key: float(raw[key]) for key in NUMERIC_SETTINGS
           if key != "grams_per_hour" and key in raw},
    )


def save(config: Config, path: Path | None = None) -> None:
    path = path or CONFIG_PATH
    data = asdict(config)
    data.pop("extra", None)
    data["printers"] = [asdict(p) for p in config.printers]
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def upsert_printer(config: Config, printer: Printer) -> Config:
    """Добавить или заменить принтер по серийному номеру. Пустой код доступа — оставить прежний."""
    old = next((p for p in config.printers if p.serial == printer.serial), None)
    if old and not printer.access_code:
        printer = replace(printer, access_code=old.access_code)
    others = tuple(p for p in config.printers if p.serial != printer.serial)
    return replace(config, printers=others + (printer,))


def remove_printer(config: Config, serial: str) -> Config:
    return replace(config, printers=tuple(p for p in config.printers if p.serial != serial))


def validate_settings(config: Config, raw: dict) -> Config:
    """Новые общие настройки из формы; отсутствующие поля не меняются, пустой токен — оставить прежний."""
    changes: dict = {}
    for key, (label, low, high) in NUMERIC_SETTINGS.items():
        if key not in raw or raw[key] in ("", None):
            continue
        try:
            value = float(raw[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label}: нужно число") from exc
        if not low <= value <= high:
            raise ValueError(f"{label}: от {low} до {high}")
        changes[key] = value
    token = str(raw.get("telegram_token") or "").strip()
    if token:
        changes["telegram_token"] = token
    if raw.get("telegram_clear"):
        changes["telegram_token"] = ""
    if "telegram_chat_id" in raw:
        changes["telegram_chat_id"] = str(raw["telegram_chat_id"] or "").strip()[:64]
    return replace(config, **changes)


def public_view(config: Config) -> dict:
    """Настройки для браузера — без кода доступа и токенов."""
    return {
        "printers": [
            {**asdict(p), "access_code": "", "has_access_code": bool(p.access_code)}
            for p in config.printers
        ],
        **{key: getattr(config, key) for key in NUMERIC_SETTINGS},
        "has_cloud_token": bool(config.cloud_token),
        "has_telegram_token": bool(config.telegram_token),
        "telegram_chat_id": config.telegram_chat_id,
        "models": list(MODELS),
    }
