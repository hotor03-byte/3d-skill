"""Тесты bambu_monitor.hms: нормализация кода HMS и модели принтера."""

import pytest
from bambu_monitor.hms import hms_hint, hms_url

# ---------- hms_hint tests ----------
@pytest.mark.parametrize(
    "input_code,expected",
    [
        (" 0300_0a00_0001_0001 ", "Датчик силы стола 1 — что-то касается стола"),
        ("0300_0A00_0001_0001", "Датчик силы стола 1 — что-то касается стола"),
        ("0500_1234_5678_9ABC", "Связь, камера или карта памяти"),
        ("", "Расшифровка — по ссылке на вики Bambu Lab"),
        (None, "Расшифровка — по ссылке на вики Bambu Lab"),
    ],
)
def test_hms_hint(input_code, expected):
    assert hms_hint(input_code) == expected


# ---------- hms_url tests ----------
@pytest.mark.parametrize(
    "code,model,expected_slug,expected_code",
    [
        # корректный ввод (не меняем)
        ("0300_0100_0001_0003", "A1", "a1", "0300_0100_0001_0003"),
        # пробелы и регистр в коде
        (" 0300_0100_0001_0003 ", "A1", "a1", "0300_0100_0001_0003"),
        ("0300_0a00_0001_0001", "A1", "a1", "0300_0A00_0001_0001"),
        # разные варианты модели A1 Mini
        ("0300_0100_0001_0003", "A1 Mini", "a1-mini", "0300_0100_0001_0003"),
        ("0300_0100_0001_0003", "a1-mini", "a1-mini", "0300_0100_0001_0003"),
        ("0300_0100_0001_0003", "A1MINI", "a1-mini", "0300_0100_0001_0003"),
        # модель X1C
        ("0300_0100_0001_0003", "x1c", "x1", "0300_0100_0001_0003"),
        # модель P1S
        ("0300_0100_0001_0003", "p1s", "p1", "0300_0100_0001_0003"),
        # неизвестная модель
        ("0300_0100_0001_0003", "unknown", "a1", "0300_0100_0001_0003"),
        # модель None
        ("0300_0100_0001_0003", None, "a1", "0300_0100_0001_0003"),
    ],
)
def test_hms_url(code, model, expected_slug, expected_code):
    url = hms_url(code, model)
    parts = url.split("/")
    # Последний элемент – код
    assert parts[-1] == expected_code
    # slug — четвёртый с конца: …/<slug>/troubleshooting/hmscode/<CODE>
    assert parts[-4] == expected_slug
