"""Запуск Bambu Monitor: python run.py [--demo] [--no-browser] [--port 8765]."""

import argparse
import logging
import threading
import time
import webbrowser

from bambu_monitor import config, demo
from bambu_monitor.db import Database
from bambu_monitor.hms_texts import HmsTexts
from bambu_monitor.hub import Hub
from bambu_monitor.server import serve

PRUNE_EVERY = 24 * 3600


def main() -> None:
    parser = argparse.ArgumentParser(description="Мониторинг принтеров Bambu Lab")
    parser.add_argument("--demo", action="store_true", help="выдуманные принтеры, без подключения")
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--log-file", help="писать журнал в файл (для запуска без окна)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        filename=args.log_file, encoding="utf-8")
    texts = HmsTexts(config.DATA_DIR)
    texts.refresh_in_background()

    stop = threading.Event()
    if args.demo:
        db_path = config.DATA_DIR / "demo.db"
        db_path.unlink(missing_ok=True)
        db = Database(db_path)
        demo.seed_history(db, time.time())
        hub = Hub(db, demo.demo_config(), connect=False,
                  config_path=config.DATA_DIR / "demo_config.json", hms_texts=texts)
        threading.Thread(target=demo.run_live, args=(hub.on_state, stop), daemon=True).start()
    else:
        cfg = config.load()
        db = Database(config.DATA_DIR / "monitor.db")
        hub = Hub(db, cfg, hms_texts=texts)
        if not cfg.printers:
            logging.info("Принтеров нет — добавьте их во вкладке «Настройки»")

    port = args.port or hub.cfg.port
    url = f"http://127.0.0.1:{port}/"
    try:
        httpd = serve(hub, port)
    except OSError:
        # порт занят — скорее всего приложение уже запущено (например, автозапуском)
        logging.warning("Порт %s занят — открываю уже запущенное приложение", port)
        hub.stop()
        if not args.no_browser:
            webbrowser.open(url)
        return
    logging.info("Bambu Monitor: %s  (Ctrl+C — выход)", url)
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()

    def prune() -> None:
        while not stop.wait(PRUNE_EVERY):
            db.prune_samples()

    threading.Thread(target=prune, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        hub.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()
