"""Коды HMS (Health Management System) принтеров Bambu Lab: формат, ссылка на вики, подсказка."""

WIKI_SLUG = {"A1": "a1", "A1 mini": "a1-mini", "P1S": "p1", "P1P": "p1", "X1C": "x1"}

# Подсказки по началу кода (модуль_узел). Точный текст — на странице вики по ссылке.
HINTS = {
    "0300_01": "Стол: нагрев или датчик температуры — проверить кабель стола",
    "0300_02": "Сопло: температура — проверить силиконовый носок и разъём термистора",
    "0300_03": "Вентилятор хотэнда медленный или стоит — почистить",
    "0300_04": "Вентилятор обдува детали медленный или стоит — почистить",
    "0300_06": "Мотор A (ось) — разъём или мотор",
    "0300_07": "Мотор B (ось) — разъём или мотор",
    "0300_08": "Мотор Z — разъём или мотор",
    "0300_0A": "Датчик силы стола 1 — что-то касается стола",
    "0300_0B": "Датчик силы стола 2 — что-то касается стола",
    "0300_0C": "Датчик силы стола 3 — что-то касается стола",
    "0300_0D": "Стол лежит неровно, мусор под столом или грязное сопло при выравнивании",
    "0500": "Связь, камера или карта памяти",
    "0700": "Система подачи AMS",
    "1200": "Система подачи AMS lite",
}


def hms_code(attr: int, code: int) -> str:
    """Собрать код вида 0300_0100_0001_0003 из полей attr и code сообщения MQTT."""
    attr, code = int(attr), int(code)
    return f"{attr >> 16:04X}_{attr & 0xFFFF:04X}_{code >> 16:04X}_{code & 0xFFFF:04X}"


def print_error_code(value: int | str | None) -> str | None:
    """Код ошибки печати (поле print_error) в виде 0300_8003; 0 — нет ошибки."""
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return f"{number >> 16:04X}_{number & 0xFFFF:04X}"


def hms_url(code: str, model: str = "A1") -> str:
    """
    Формирует URL на вики Bambu Lab для данного кода HMS и модели принтера.

    - Код приводится к верхнему регистру и обрезаются пробелы.
    - Модель сравнивается без учёта регистра, пробелов и дефисов.
      Поддерживаются варианты: "A1 Mini", "a1-mini", "A1MINI" → slug "a1-mini",
      "X1C" → "x1", "P1S"/"P1P" → "p1".
    - Неизвестная модель → slug "a1".
    - URL имеет вид:
      ``https://wiki.bambulab.com/en/<slug>/troubleshooting/hmscode/<CODE>``,
      где ``<CODE>`` – нормализованный код без пробелов.
    """
    # Нормализуем код
    code_clean = (code or "").strip().upper()

    # Нормализуем модель
    model_norm = (model or "").replace("-", "").replace(" ", "").lower()

    # Ищем подходящий ключ в WIKI_SLUG
    matched_key = None
    for key in WIKI_SLUG:
        key_norm = key.replace("-", "").replace(" ", "").lower()
        if key_norm == model_norm:
            matched_key = key
            break

    slug = WIKI_SLUG.get(matched_key, "a1")
    return f"https://wiki.bambulab.com/en/{slug}/troubleshooting/hmscode/{code_clean}"


def hms_hint(code: str | None) -> str:
    """
    Возвращает подсказку по коду HMS.

    Код сравнивается без учёта регистра и пробелов по краям.
    Пустая строка или ``None`` → общая подсказка.
    """
    default = "Расшифровка — по ссылке на вики Bambu Lab"
    if not code:
        return default
    code_clean = code.strip().upper()
    for prefix in sorted(HINTS, key=len, reverse=True):
        if code_clean.startswith(prefix):
            return HINTS[prefix]
    return default
