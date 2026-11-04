# Карта кода Bambu Monitor

Обновлено: 2026-11-03 (третья итерация: скорость, камера, Telegram, себестоимость). Python 3.13 + `paho-mqtt`, остальное — стандартная библиотека; интерфейс — один HTML-файл
с Chart.js из CDN. Номера строк — на дату обновления. После правок сверять через `grep -n`.

## Как идут данные

```
Принтер (MQTT TLS :8883, device/<SN>/report)
   │  полное состояние (pushall) + дельты
   ▼
mqtt_link.PrinterLink ── state.merge() ──► полное состояние принтера
   │ on_state(serial, state, now)
   ▼
hub.Hub.on_state ──► tracker.Tracker.update ──► state.snapshot()
   │                     ├─ _track_job    → db.jobs     (задания: running/finished/failed)
   │                     ├─ _track_hms    → db.hms      (коды HMS и ошибки печати)
   │                     └─ _track_sample → db.samples  (температуры, вентиляторы, Wi-Fi)
   ├─ _live[serial] (снимок для экрана)
   └─ _on_change → _tell → notify.Outbox (свой поток) → Telegram (+ кадр camera.capture :6000)
Сторож hub._watch_loop (раз в 60 с): обрыв связи > 10 мин, рост просроченных работ ТО → Telegram

Браузер ◄── server.py (127.0.0.1:8765, JSON) ◄── Hub.printers / stats / maintenance / hms_events
                                                  ├─ stats.py (часы, кг, загрузка, наработка для ТО)
                                                  ├─ maintenance.py (сроки 12 работ ТО)
                                                  └─ hms_texts.py (официальные тексты HMS, рус.)
Облако Bambu (необязательно) ── cloud.py ──► db.jobs (source='cloud', точный вес)
```

## Файлы

| Файл | Строк | Отвечает за |
|---|---|---|
| `run.py` | 77 | запуск: аргументы `--demo --no-browser --port --log-file`, выбор базы, занятый порт → открыть уже запущенное |
| `cloud_login.py` | 47 | вход в облако Bambu в терминале (e-mail, пароль скрыто, код из письма) → токен в config.json |
| `bambu_monitor/config.py` | 158 | `data/config.json`: `Printer`, `Config` (frozen), проверка ввода, `public_view` без секретов |
| `bambu_monitor/mqtt_link.py` | 139 | соединение с одним принтером: TLS без проверки сертификата, пользователь `bblp`, pushall раз в 10 мин, только чтение |
| `bambu_monitor/state.py` | 152 | слияние дельт `merge`, этап `STAGES_RU`/`stage_text` (stg_cur), лотки `all_trays`, `snapshot` |
| `bambu_monitor/tracker.py` | 164 | правила начала и конца заданий, HMS, замеры; задание и открытые HMS — в памяти, в базу только изменения |
| `bambu_monitor/db.py` | 181 | SQLite (WAL, synchronous=NORMAL): таблицы `jobs`, `samples`, `hms`, `maint`; все запросы под одной блокировкой |
| `bambu_monitor/stats.py` | 151 | `Prices`, `job_cost`, `idle_gaps`, `summary`, `daily_hours`, `filament_split`, `usage_since`, `maintenance_view` |
| `bambu_monitor/maintenance.py` | 219 | `Task`/`Usage`/`Status`, `task_status`, `DEFAULT_TASKS` (12 работ из вики A1). Написан помощником fl-code, проверен |
| `bambu_monitor/hub.py` | 396 | ядро: подключения, настройки, данные для экрана, ТО, события и Telegram, сторож, камера, CSV |
| `bambu_monitor/server.py` | 166 | HTTP-обработчик, маршруты API, защита от чужого Origin, эксклюзивный порт |
| `bambu_monitor/hms.py` | 50 | формат кода HMS из `attr`/`code`, ссылка на вики, запасные подсказки по префиксу |
| `bambu_monitor/hms_texts.py` | 89 | словарь `e.bambulab.com/query.php?lang=ru` → `data/hms_ru.json`, обновление раз в 7 дней |
| `bambu_monitor/discovery.py` | 89 | поиск принтеров по SSDP (239.255.255.250:2021/1990), коды моделей → имена |
| `bambu_monitor/cloud.py` | 100 | `GET /v1/user-service/my/tasks`, перевод задания облака в строку `jobs`, слияние с заданиями из LAN |
| `bambu_monitor/camera.py` | 194 | кадр JPEG с камеры A1/P1: TLS :6000, пакет авторизации 80 байт, заголовок кадра 16 байт (OpenBambuAPI video.md). Написан помощником fl-code, проверен |
| `bambu_monitor/notify.py` | 150 | Telegram: `send_message`, `send_photo` (multipart), `Outbox` — очередь с фоновым потоком; токен не попадает в ошибки и журнал |
| `bambu_monitor/demo.py` | 83 | демо: 2 принтера, история за 60 дней, «печать» с HMS на шагах 4–29 |
| `bambu_monitor/static/index.html` | 347 | весь интерфейс: 5 вкладок, графики, лотки AMS, фото с камеры, себестоимость, Telegram |

## Ключевые места

### mqtt_link.py
- `26 pushall_message` — JSON запроса полного состояния.
- `47 PrinterLink._make_client` — TLS-контекст и логин `bblp` + код доступа.
- `99 _on_connect` → подписка на report и pushall; `111 _on_connect_fail` — принтер не отвечает; `116 _on_disconnect`.
- `122 _on_message` — берёт только ключ `print`, сливает дельту, зовёт `on_state`. Исключения ловит, чтобы не рвать соединение.

### state.py
- `12 ACTIVE_STATES` (PREPARE, RUNNING, PAUSE, SLICING), `13 END_STATES` (FINISH, FAILED).
- `47 current_tray`: `tray_now` 254 — внешняя катушка (`vt_tray`), 255 — нет, иначе `ams_id*4+slot`.
- `67 snapshot` — все поля, которые идут на экран и в базу. Новое поле с принтера добавлять сюда.

### tracker.py — логика заданий
- Константы: `SAME_JOB_WINDOW` 600 с, `STALE_GAP` 900 с, `SAMPLE_ACTIVE` 60 с, `SAMPLE_IDLE` 600 с, `JOB_SAVE_EVERY` 60 с.
- Кэш: `_jobs` (открытое задание), `_closed` (id закрытого), `_hms` (открытые HMS). `_store` (73) пишет задание,
  только если изменились статус/процент/имя/материал или прошло 60 с. Базу изменили снаружи → `forget()`.
  Замер: час печати (3600 сообщений) — 28,8 с → 0,04 с.
- `45 _track_job`: активное состояние → `_job_active`; FINISH/FAILED → закрыть; IDLE при открытом задании → «сбой/отмена».
- `58 _job_active`: id задания = `<SN>:<gcode_start_time>`. Старт отличается больше чем на 10 мин → прошлое задание закрывается по `last_seen` (приложение пропустило конец).
- Конец после долгого молчания (> 15 мин) ставится по `last_seen`, а не по «сейчас».
- `86 _track_hms`: новый код → строка в `hms`; пропал → `cleared`.

### hub.py
- `34 __init__(db, cfg, connect, config_path, hms_texts)`: `config_path=None` — основной config. Демо пишет в `data/demo_config.json`.
  Запускает `Outbox` Telegram; при `connect=True` — сторож `_watch_loop`.
- `102 _on_change`: FINISH/FAILED (с фото), PAUSE (с причиной из `stage_text`), отмена, новый HMS → `_tell`. Первое сообщение после запуска молчит.
- `131 _telegram_send` — в потоке Outbox: кадр камеры, иначе текст. `160 watch_once` / `169 _watch_link` — связь и ТО.
- `188 camera`: кэш 10 с и замок на принтер (одно подключение к камере); в демо — ConnectionError.
- `213 save_printer` переподключает только изменённый принтер. `227 update_settings` — цены и Telegram.
- `264 printers`: `online` = живое MQTT-соединение; `finished_at` — с какого момента ждёт снятия детали.
  `291 _maint_counts` — счётчики ТО с кэшем 5 мин (сброс при отметке, настройках, импорте облака).
- `306 stats`: `utilization`, себестоимость (`Prices.from_config`). `328 jobs_csv` — Excel: «;», запятая, BOM.
- `363 mark_all_done` — стартовая отметка всех 12 работ.

### stats.py
- `21 job_kg`: вес из облака или оценка `часы × grams_per_hour`.
- `27 usage_since`: часы и кг после отметки, задание делится пропорционально времени.
- `78 maintenance_view`: без отметки → наработка с начала учёта + `hours_before` принтера.

### server.py — API
GET: `/` · `/api/printers` · `/api/stats?printer=&days=` · `/api/maintenance?printer=` · `/api/hms?printer=&days=` ·
`/api/samples?printer=&hours=` · `/api/config` · `/api/discover?seconds=` · `/api/camera?printer=` (image/jpeg) ·
`/api/jobs.csv?printer=&days=`
POST (JSON, проверка Origin): `/api/maintenance/done` · `/api/maintenance/done_all` · `/api/config/printer` ·
`/api/config/printer/delete` · `/api/config/settings` (цены, г/ч, Telegram) · `/api/telegram/test` · `/api/cloud/import`
Ошибки: `ValueError`/`KeyError` → 400 (в GET: 409/404), `PermissionError` → 401, `ConnectionError` → 502.

### static/index.html (JS)
`139 api` · `150 loadNow` · `171 loadStats` · `194 loadTemps` · `203 loadMaint` · `220 loadHms` · `226 loadCfg` ·
`254 notifyChanges` (уведомления о конце, сбое, обрыве связи, новом HMS) · `266` поиск в сети · `283 run` (флаг `busy`, без наложения обновлений).
Всё, что пришло с сервера, вставляется через `esc()`. Цвет прутка проверяется как `#RRGGBB`.

## Данные (`data/`, не в git)
- `config.json` — принтеры с кодами доступа, токен облака и токен бота Telegram (секреты!), цены; `demo_config.json` — настройки демо.
- `monitor.db` — рабочая база; `demo.db` — пересоздаётся при каждом запуске демо.
- `hms_ru.json` — кэш словаря HMS; `monitor.log` — журнал при автозапуске.

## Тесты (`tests/`, 92 шт., `.venv\Scripts\python.exe -m pytest`)
| Файл | Что проверяет |
|---|---|
| `test_core.py` | merge/snapshot, HMS-коды, жизненный цикл заданий, HMS в трекере, замеры, статистика, импорт облака |
| `test_maintenance.py` | пороги ok/soon/due, тексты «осталось / просрочено» |
| `test_mqtt.py` | разбор сообщений `PrinterLink`, подключение и отказ |
| `test_server.py` | API, скрытие кода доступа, Origin, эксклюзивный порт |
| `test_improvements.py` | словарь HMS, SSDP-разбор, демо не трогает основной config, «отметить всё», загрузка, один поиск за раз |
| `test_camera.py` | протокол камеры на поддельном сокете (помощник fl-code) |
| `test_notify.py` | Telegram: запросы, ошибки без токена, Outbox |
| `test_iteration3.py` | трекер пишет только изменения, этап и лотки, себестоимость, простой, события Telegram, сторож, кэш камеры, CSV |
| `test_e2e_camera.py` | камера через настоящий TLS (openssl) и поддельную камеру |
| `test_e2e_mqtt.py` | полный цикл через настоящий TLS-брокер amqtt и поддельный принтер (нужны `requirements-dev.txt` и openssl) |

## Частые правки — куда идти
| Задача | Где |
|---|---|
| Изменить интервал ТО / добавить работу | `maintenance.py` → `DEFAULT_TASKS` (+ тест на количество в `test_maintenance.py`) |
| Новое поле с принтера на экран | `state.snapshot` → `hub.printers` (уже отдаёт весь `live`) → `index.html` `loadNow` |
| Новая модель принтера | `config.MODELS`, `hms.WIKI_SLUG`, `discovery.MODEL_CODES` |
| Иначе определять конец задания | `tracker._track_job` / `_job_active` + тесты в `test_core.py` |
| Новый график или плитка | `hub.stats` → `index.html` `loadStats` |
| Новое событие в Telegram | `hub._on_change` или `hub.watch_once` → `_tell(текст, serial_для_фото)` |
| Цены / себестоимость | `config.NUMERIC_SETTINGS` + `stats.Prices` / `job_cost` |
| Новый маршрут API | `server.make_handler` (do_GET / do_POST) + `test_server.py` |

## Известные ограничения
- Вес без облака — оценка по часам.
- Облачный API неофициальный; двухфакторный вход не поддержан; на живом аккаунте не проверялся.
- Пока приложение выключено, задания не пишутся (только из облака задним числом).
- Камера: нужен «LAN Mode Liveview» на принтере; на живом A1 не проверялась (только поддельная камера по протоколу OpenBambuAPI).
- Telegram на живом боте не проверялся (только подделка); api.telegram.org должен быть доступен из сети мастерской.
- Поиск принтеров требует одной сети и разрешения Python в брандмауэре Windows (частные сети).
