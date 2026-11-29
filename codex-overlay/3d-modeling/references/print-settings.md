# Настройки печати: поддержки, качество и любой разрешённый параметр

Рабочий маршрут навыка для Bambu Lab A1. Правила: [print-settings-core.md](print-settings-core.md). Подробности: [print-settings-ref.md](print-settings-ref.md).

Проверено 26.11.2026 на Bambu Studio 02.09.02.62. Базовый навык `C:/Users/user/.claude/skills/3d-print-bambu` не менялся: его `slice_check.py` используется как библиотека.

## Быстрый маршрут

1. Измерить STL: `geo_report.py`.
2. Подобрать настройки: `print_settings.py pick`.
3. Проверить JSON: `print_settings.py validate`.
4. Только если пользователь просит проверить нарезкой - `print_settings.py slice`.
5. Посмотреть Line Type и Speed в Studio. Слайсер и человек важнее эвристик.

Для фигурки и декора не запускать slice только ради веса и времени: `pick` их не считает.

## Python

Рекомендуемая среда с trimesh, numpy, scipy и manifold3d:

```text
C:/Users/user/.codex/toolkits/figurine-from-reference/.venv/Scripts/python.exe
```

Далее `python` означает этот исполняемый файл либо другую среду с теми же зависимостями. Запускать с `-X utf8`, чтобы русский текст не ломался в Windows.

## 1. Отчёт по геометрии

```bash
python -X utf8 geo_report.py model.stl
python -X utf8 geo_report.py model.stl --orient --out model_geo.json
python -X utf8 geo_report.py model.stl --threshold 30 --no-holes --samples 200
python -X utf8 geo_report.py model.stl --orient --write-rotated 1 model_rot1.stl
```

Коды возврата: 0 - проверки пройдены, 1 - preflight error, 2 - файл или аргументы.

Preflight ошибка блокирует `pick` и `slice`. В JSON настроек она попадает в `geo.preflight_ok` и `geo.preflight_issues`, а валидатор выдаёт правило `PRE1`.

В отчёте: габарит, объём, замкнутость, тела, минимальная стенка, площадь и области нависаний, высокая тонкая форма, отверстия, варианты ориентации. Нижние грани на столе исключены. Порог по умолчанию 30°, но `pick` берёт его из выбранного пресета.

`--write-rotated N STL` сохраняет выбранный вариант. После поворота геометрию нужно посчитать заново для нового файла.

## 2. Подбор настроек

```bash
python -X utf8 print_settings.py pick model.stl --class household
python -X utf8 print_settings.py pick model.stl --class strength --priority прочность
python -X utf8 print_settings.py pick model.stl --class decor --priority вид --supports on
python -X utf8 print_settings.py pick model.stl --request "корпус для платы, важен внешний вид"
python -X utf8 print_settings.py pick model.stl --material tpu --ams lite
python -X utf8 print_settings.py pick model.stl --material pla-cf --hardened-nozzle
python -X utf8 print_settings.py pick model.stl --rotate 1 --out settings.json
```

Классы: prototype, decor, visible, household, strength, panel, container, vase, flexible, text. Можно писать русское слово: `--class фигурка`. Если `--class` не задан, класс ищется в `--request`; если не найден, берётся household и добавляется допущение.

Приоритет: прочность, вид, точность, скорость. Без приоритета - середина таблицы, а не автоматический «максимум качества».

Материалы: pla, petg, petg-hf, tpu, abs, asa, pla-cf. Точное имя другого пресета - `--filament "Имя @BBL A1"`. Свой process - `--process`.

Поддержки: `--supports auto|on|off`. `on` включает даже без найденных нависаний, `off` запрещает, `auto` применяет геометрию. Для AMS: `--ams unknown|none|lite|hub`. Закалённое сопло: `--hardened-nozzle`.

Без STL:

```bash
python -X utf8 print_settings.py pick --request "ваза" --no-geo --out settings.json
```

Это даёт `confidence = low`. Поддержки и зазоры без измерений должны быть решены в предпросмотре.

Готовый отчёт можно переиспользовать:

```bash
python -X utf8 print_settings.py pick --geo model_geo.json --class household --out settings.json
```

`pick` пишет JSON даже при ошибках гейтов, но возвращает 1. В JSON есть `validation`, `support`, `overrides`, `filament_overrides`, `rules_applied`, `manual_steps`, `checks_in_preview`, `warnings`, `assumptions` и `confidence`.

## 3. Проверка настроек

```bash
python -X utf8 print_settings.py validate settings.json
python -X utf8 print_settings.py validate settings.json --json
```

Проверки:

- V1: обязательные поля;
- V2: ключ есть в белом списке;
- V3: тип, диапазон, enum и percent 0..100;
- V4: изменение совпало с базой - информация, не ошибка;
- V5: слой, спираль, поддержки, стенки и другие конфликты;
- PRE1: модель не прошла preflight; блокирует и `pick`, и `slice`;
- PG: материал, сопло, AMS, Top Z, расход, ретракт и другие гейты.

Код возврата 0 - можно слайсить, 1 - ошибки, 2 - файл или аргументы. `validate` не запускает Studio.

## 4. Реальная нарезка

```bash
python -X utf8 print_settings.py slice settings.json --keep sliced
python -X utf8 print_settings.py slice settings.json --baseline --keep compare
python -X utf8 print_settings.py slice settings.json --model model.stl --no-iterate
```

Что происходит:

1. Настройки повторно проверяются. При ошибках слайсер не запускается, если не указан `--force`.
2. Запускается установленный Bambu Studio с реальными связанными machine/process/filament-пресетами.
3. Читаются время, масса, длина, поддержки и предупреждения.
4. Если поддержки выключены и слайсер пишет `cantilever` или `floating`, выполняется второй прогон с поддержками. Он не перезаписывает исходный выбор молча: появляется `suggested_supports`.
5. `--baseline` добавляет прогон чистого пресета без правок.
6. `--keep` сохраняет первый `sliced.gcode.3mf` и G-code в корне папки, повтор с поддержками - в `suggested_supports/`, baseline - в `baseline/`. По `project_settings.config` проверяется, какие override-ключи реально применились.
7. Блок `slicer` записывается обратно в settings.json.

Если слайсер завершился ошибкой или ожидаемый override не применился, `slice` возвращает 1. Успешный запуск Studio сам по себе не считается доказательством применения настроек.

Важно: `--support-filament` записывает намерение, но автоматическое назначение support-филамента на interface остаётся ручным шагом в Studio. Это сделано явно, потому что для него нужен отдельный слот и промывка.

Не слайсить фигурку/декор только для веса или времени без просьбы пользователя.

## 5. Пресеты и ключи

```bash
python -X utf8 print_settings.py presets
python -X utf8 print_settings.py presets --filament "Bambu PETG Basic @BBL A1"
python -X utf8 print_settings.py keys
python -X utf8 print_settings.py keys support
python -X utf8 print_settings.py keys scarf
```

`presets` показывает слой, стенки, оболочки, заполнение, порог, Top Z и скорости из установленного Studio. `keys` показывает 104 разрешённых ключа с типами и диапазонами. Источник истины - `print_keys.json`, а не текст этой справки.

## 6. Пример полного цикла

```bash
python -X utf8 geo_report.py bracket.stl --orient --out bracket_geo.json
python -X utf8 print_settings.py pick --geo bracket_geo.json --class household --out bracket_settings.json
python -X utf8 print_settings.py validate bracket_settings.json
python -X utf8 print_settings.py slice bracket_settings.json --keep bracket_sliced
```

Для широкой полки ожидается normal(auto) + snug, для консоли - поддержка, для короткого моста - без опоры. Это ожидания правил, а не обещание: посмотреть Line Type и при необходимости поправить один параметр.

## 7. Известные ограничения

- Геометрия приближённая: лучи и сечения используют выборку, закрепление областей определяется эвристикой. Между выборками возможен узкий дефект.
- STL хранит треугольники. У круглого отверстия площадь «потолка» зависит от сетки; площадь граней не равна площади идеальной кривой.
- Ориентация предлагает варианты по 6 осям и плоским нормалям. Она не знает нагрузку, посадку и видимую сторону.
- `--rotate` сохраняет файл, но не пересчитывает настройки внутри того же запуска. Повторить `pick` на повёрнутом STL.
- В модели не распознаются автоматически текст, движущиеся части, нагрузка и точные зазоры. Для них используются запрос, класс, CAD и `spec_check.py`.
- `support_filament` пока не назначается автоматически в слот Studio.
- В установленном Studio CLI не загружает два битых пресета: `Bambu Support For PLA-PETG @BBL A1` и `Bambu Support For PA PET @BBL A1`. Не использовать их через `--filament`; Support for PA/PET на A1 всё равно не нужен. Для универсального support-материала проверить профиль Support for PLA/PETG в своём Studio.
- Смена Studio или профилей требует повторной проверки `presets`, `keys` и тестов.
- Слайсер - единственный судья времени, массы, промывки и фактических опор.

## 8. Тесты

```bash
python -X utf8 test_geo_report.py
python -X utf8 test_print_settings.py
python -X utf8 test_validate.py
python -X utf8 test_spec_check.py
python -X utf8 test_strength_check.py
```

`test_print_settings.py` без Studio пропускает тесты, которым нужны пресеты и нарезка. Геометрические тесты строят реальные сетки manifold3d, а не сравнивают выдуманные JSON.

## 9. Как встроен маршрут

- [SKILL.md](../SKILL.md): строка выбора инструмента.
- [CODEMAP.md](../CODEMAP.md): карта новых файлов.
- [print-settings-core.md](print-settings-core.md): детерминированные правила GR/PG.
- [print-settings-ref.md](print-settings-ref.md): качество, опоры, материалы, дефекты, рецепты.
- [geo_report.py](../scripts/geo_report.py), [print_settings.py](../scripts/print_settings.py), [print_keys.json](../scripts/print_keys.json): исполнители.
