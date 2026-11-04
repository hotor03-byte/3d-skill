"""Официальные тексты HMS-кодов и ошибок печати Bambu Lab (на русском, запасной — английский).

Словарь скачивается с e.bambulab.com (тот же, что использует Bambu Studio) в data/hms_ru.json
и обновляется раз в неделю. Без интернета работает последняя сохранённая копия.
"""

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)
URL = "https://e.bambulab.com/query.php?lang={lang}"
REFRESH = 7 * 86400
TIMEOUT = 30


def parse(raw: dict, lang: str) -> dict[str, str]:
    """{'0300040000020001': 'текст', '03008003': 'текст'} из ответа query.php."""
    data = raw.get("data") or {}
    result: dict[str, str] = {}
    for section in ("device_hms", "device_error"):
        for item in (data.get(section) or {}).get(lang) or []:
            code, text = str(item.get("ecode", "")).upper(), str(item.get("intro", "")).strip()
            if code and text:
                result[code] = text
    return result


class HmsTexts:
    def __init__(self, folder: Path, lang: str = "ru") -> None:
        self.lang = lang
        self.path = folder / f"hms_{lang}.json"
        self._texts: dict[str, str] = {}
        self._lock = threading.Lock()
        self._load_file()

    def _load_file(self) -> None:
        if not self.path.exists():
            return
        try:
            texts = parse(json.loads(self.path.read_text(encoding="utf-8")), self.lang)
        except (OSError, ValueError):
            log.warning("Словарь HMS повреждён: %s", self.path)
            return
        with self._lock:
            self._texts = texts

    def needs_refresh(self, now: float | None = None) -> bool:
        if not self.path.exists():
            return True
        return (now or time.time()) - self.path.stat().st_mtime > REFRESH

    def refresh(self) -> bool:
        """Скачать свежий словарь. Ошибки сети не роняют приложение."""
        req = urllib.request.Request(URL.format(lang=self.lang), headers={"User-Agent": "bambu-monitor/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 — фиксированный https
                raw = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            log.info("Словарь HMS не обновлён: %s", exc)
            return False
        texts = parse(raw, self.lang)
        if not texts:
            log.warning("Словарь HMS пришёл пустым — оставляю старый")
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:  # нет места / файл занят — тексты всё равно возьмём в память
            log.warning("Словарь HMS не сохранён на диск: %s", exc)
        with self._lock:
            self._texts = texts
        log.info("Словарь HMS обновлён: %d текстов", len(texts))
        return True

    def refresh_in_background(self) -> None:
        if self.needs_refresh():
            threading.Thread(target=self.refresh, daemon=True).start()

    def text(self, code: str) -> str:
        """Текст по коду вида 0300_0400_0002_0001 или 0300_8003; пусто, если неизвестен."""
        with self._lock:
            return self._texts.get(code.replace("_", "").upper(), "")

    def __len__(self) -> int:
        return len(self._texts)
