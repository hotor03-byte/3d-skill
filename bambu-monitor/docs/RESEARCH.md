# Исследование: как улучшить Bambu Monitor (2026-11-03)

Разбор 25 источников: протокол принтеров, похожие проекты, производительность, экономика фермы.

## Что сделано по итогам (третья итерация)
| Находка | Что сделали |
|---|---|
| A1 шлёт дельты каждые 1–2 с [12]; SQLite в режиме по умолчанию даёт ~1 тыс. фиксаций/с, WAL+NORMAL — ~64 тыс. [8] | WAL + `synchronous=NORMAL`; трекер держит задание и HMS в памяти и пишет только изменения. Час печати: 28,8 с → 0,04 с |
| Камера A1/P1 — TLS-порт 6000, пакет авторизации 80 байт, кадры JPEG 1280×720 [1][2][15] | Кнопка «Фото с камеры» и фото в Telegram при конце печати |
| Нужен «LAN Mode Liveview», режим «только LAN» не нужен [15][16] | Подсказка в ошибке камеры и в README |
| У P1/A1 мало MQTT-подключений: 2–3 клиента, Handy и Studio тоже занимают [10][11] | Одно MQTT-подключение на принтер, камера — по запросу с кэшем 10 с и замком |
| Этапы печати `stg_cur` (0…77) описаны в ha-bambulab [5] | Этап по-русски на карточке; причина паузы в уведомлении |
| Фермы (Bambuddy, PrintBuddy) показывают AMS, архив, ТО, уведомления [3][4][6] | Все лотки AMS с цветом и остатком |
| Уведомления браузера работают только при открытой вкладке; фермы шлют в мессенджеры [13][14] | Telegram: готово (с фото), сбой, отмена, пауза, HMS, нет связи 10 мин, пора ТО |
| Себестоимость печати = филамент + электричество + амортизация + доля сбоев [17][18][19] | Цены в «Настройках»; себестоимость за период, ₽/ч, потери на сбоях, ₽ у задания; выгрузка CSV для Excel |
| OEE: простой между заданиями (снятие детали, уборка) — главная потеря доступности фермы [20][21] | «Ждёт снятия детали N мин» на карточке; медиана пауз между заданиями в статистике |
| Прошивка 2025 с «Authorization Control»: сторонним программам остаётся чтение статуса [22][23] | Приложение по-прежнему только читает — совместимо |

## Что можно добавить дальше (не сделано)
1. **ИИ-поиск «спагетти» по кадрам камеры** — у A1 нет встроенного NPU; можно подключить самостоятельно размещённый Obico ML API [24][25]. Нужен компьютер с запасом CPU/GPU, ложные срабатывания на тёмном пластике.
2. **Учёт катушек (Spoolman)** — остаток по каждой катушке с вычетом веса заданий [7][9]. Полезно при 5 принтерах и закупках.
3. **Метрики для Grafana / Home Assistant** (Prometheus-эндпоинт `/metrics`) — как у Bambuddy [3].
4. **Push вместо опроса** (Server-Sent Events) — страница обновлялась бы мгновенно [26]. Сейчас опрос раз в 5 с дешёвый и останавливается на скрытой вкладке.
5. **Таймлапс / архив кадров** по каждому заданию (кадр раз в N слоёв) — показать клиенту на Авито процесс печати.
6. **Аномалии температур** — сопло отстаёт от цели > 10 °C дольше 2 мин при печати (носок, термистор, нагреватель) — по уже собираемым замерам.
7. **ИИ-помощник по сбоям** на локальной модели (отложено пользователем 03.11).

## Источники
1. OpenBambuAPI, video.md (протокол камеры) — https://github.com/Doridian/OpenBambuAPI/blob/main/video.md
2. bambu-connect, клиент камеры — https://deepwiki.com/mattcar15/bambu-connect/3.4-camera-client
3. Bambuddy (ферма, Spoolman, Prometheus, Obico) — https://github.com/maziggy/bambuddy
4. Обзор Bambuddy — https://itsfoss.com/news/bambuddy-self-hosted-bambu-lab-alternative.md
5. ha-bambulab, pybambu/const.py (этапы, скорости, HMS) — https://github.com/greghesp/ha-bambulab
6. PrintBuddy, Farm Command Center — https://github.com/vmhomelab/printbuddy/wiki/Farm-Command-Center
7. SimplyPrint, учёт катушек AMS — https://simplyprint.io/features/filament-management/nfc/bambu-lab
8. Тест SQLite WAL/NORMAL в Python — https://levelup.gitconnected.com/sqlite-in-default-mode-starved-my-readers-and-wal-mode-had-its-own-trap-2f02d8b3dc82
9. Форум Bambu: учёт филамента — https://forum.bambulab.com/t/tracking-filament/186508
10. Форум Bambu: ограничения MQTT — https://forum.bambulab.com/t/bambu-lab-mqtt-limitations/83440
11. Форум Bambu: максимум подключений в LAN — https://forum.bambulab.com/t/does-lan-mode-have-a-maximum-number-of-connections/26983
12. Home Assistant: Bambu MQTT (дельты, частота) — https://community.home-assistant.io/t/bambu-lab-x1-x1c-mqtt/489510
13. OctoPrint-Telegram (что шлют фермы) — https://github.com/Trikos/OctoPrint-Telegram
14. Telegram Bot API — https://core.telegram.org/bots/api
15. SimplyPrint: камера Bambu, порты 6000 / 322 — https://help.simplyprint.io/en/article/bambu-lab-integration-webcam-setup-and-usage-guide-u8nmfm/
16. Форум Bambu: камера A1 — https://forum.bambulab.com/t/are-they-ever-going-to-fix-the-camera-on-the-a1-series/86675
17. Snapmaker: расчёт стоимости печати — https://www.snapmaker.com/blog/how-to-calculate-your-3d-printing-costs/
18. Цены на печать: машинное время и сбои — https://beancount.io/blog/2026/09/08/pricing-3d-printed-products-machine-time-failed-prints-post-processing-guide
19. PrintCost (открытый калькулятор) — https://github.com/8bits1beard-io/PrintCost
20. Formlabs: OEE в 3D-печати — https://dental.formlabs.com/white-papers/calculating-oee-throughput-scale/
21. OEE 3D-принтера (Atlantis Press, 2024) — https://atlantis-press.com/proceedings/icae-24/126007026
22. SimplyPrint: открытость Bambu, Authorization Control — https://simplyprint.io/uk/compatibility/bambu-lab
23. Вики Bambu: Third-party Integration — https://wiki.bambulab.com/en/software/third-party-integration
24. Вики Bambu: Spaghetti detection — https://wiki.bambulab.com/en/knowledge-sharing/Spaghetti_detection
25. Obico — https://www.obico.io/blog/tags/3-d-printing/
26. SSE на ThreadingHTTPServer — https://gist.github.com/YoRyan/6b4d629cca7422d15f93754938168fb7
