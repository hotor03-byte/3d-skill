---
name: 3d-print-bambu
description: Обязательный порядок для ЛЮБОЙ 3D-модели пользователя под печать (деталь, корпус, контейнер, фигурка, макет, раскладка STL на стол, расчёт массы и времени печати, модель по описанию, чертежу, фото или референсу). Связывает навыки cad (text-to-cad, build123d → STL) и img2threejs (модель по картинке) с принтером пользователя (переменные PRINTER_BED, PRINTER_ZONE, BAMBU_* и заметка Obsidian «Проекты/3D-моделирование»); проверяет стол, печатаемость, режет в Bambu Studio, раскладывает столы, рисует референс сборки, отдаёт STL. Используй первым, до cad и img2threejs.
license: MIT
---

# 3D-модели под печать (адаптация text-to-cad + img2threejs)

Навык-обвязка. Геометрию строят навыки `cad` (text-to-cad) и `img2threejs`; этот навык выбирает маршрут, задаёт
принтер пользователя, проверяет результат скриптами и отдаёт STL. Отвечать по-русски и просто.

## Порядок работы (скопировать в план и отмечать)

```
- [ ] 1. Заметка Obsidian «Проекты/3D-моделирование» (+ заметка части, если модель уже делалась)
- [ ] 2. Маршрут (таблица ниже); ориентация на столе решена ДО моделирования
- [ ] 3. Модель → STL; правила конструкции — reference/design-rules.md
- [ ] 4. check_fit.py — стол, угол, замкнутость, опора (код 1 → исправить источник)
- [ ] 5. Снимок + самопроверка по вопросам (ниже); dfam-check при нависаниях/тонких стенках
- [ ] 6. slice_check.py — точные время, граммы, поддержки, «висящие» места
- [ ] 7. Несколько деталей → plate_layout.py; к каждой модели → render_ref.py «В сборе / Разнесено»
- [ ] 8. Отдача (ниже) и запись в Obsidian
```

## Принтер и окружение

- Параметры принтера — в заметке Obsidian `Проекты/3D-моделирование.md`. Числа для скриптов — переменные
  `PRINTER_BED` (X,Y,Z мм), `PRINTER_ZONE` (запретная зона спереди-слева X,Y; нет — `0,0`), `FILAMENT_DENSITY`
  (г/см³), `BAMBU_PRINTER`, `BAMBU_PROCESS`, `BAMBU_FILAMENT`, `BAMBU_BED`, `FILAMENT_PRICE` (₽/кг). Не заданы —
  250×250×250, зона 18×28, PETG, «Bambu Lab A1 0.4 nozzle», «0.20mm Standard @BBL A1», «Bambu PETG Basic @BBL A1»,
  «Textured PEI Plate». Пусто в заметке и переменных — один раз спросить принтер, пластик, сопло; записать.
- Пользователю отдавать **STL** (если не просил иное). STEP — исходник для себя.
- Windows: `python3` — заглушка Магазина, писать `python`. Команды (Bash):

  ```bash
  export UV_PYTHON_INSTALL_DIR="$USERPROFILE\\.uv\\python" UV_CACHE_DIR="$USERPROFILE\\.uv\\cache" DO_NOT_TRACK=1
  export CADGEN_DAEMON=0 PYTHONUTF8=1
  CADGEN="uvx --no-config --managed-python --python 3.13 --from cadgen==0.7.26 cadgen"
  CADPY="uvx --no-config --managed-python --python 3.13 --from cadgen==0.7.26 python"
  MESHPY="uv run --no-project --python 3.13 --with-requirements $USERPROFILE/.claude/skills/3d-print-bambu/scripts/requirements.txt python -I"
  S="$USERPROFILE/.claude/skills/3d-print-bambu/scripts"
  ```

  Где навык `cad` пишет `cadgen …` / `python model.py` — `$CADGEN …` / `$CADPY model.py`. Нет `uv` в PATH —
  `%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe`.
- Папка проекта: `Документы\3D\<проект>\` с `src/`, `STEP/`, `STL/`, `tmp/` (если пользователь не назвал другую).

## Маршрут

| Что пришло | Чем строить |
| --- | --- |
| Словами, размеры, чертёж, механика (корпус, крышка, кронштейн, контейнер, шестерня) | `cad`: скрипт build123d `src/<имя>.py` с `@step` и `@stl` |
| Картинка механического предмета | `img2threejs` только для разбора (пропорции, детали; размеры — от пользователя или по известному размеру), строить в `cad` |
| Картинка органики: фигурка, персонаж, животное | `img2threejs` полностью, затем `threejs_to_stl.mjs` |
| Готовые STL (проверка, раскладка, масса, время) | сразу шаги 4–8 |
| Файл SketchUp `.skp` | пакет `openskp` → STL, затем шаги 4–8 |

img2threejs под печать: цвет, PBR, свет, риг, анимацию отмечать `skipped` («модель для 3D-печати»); детали тоньше
0,8 мм укрупнять или убирать. Перевод (в папке модели `npm i three`):
`node "$S/threejs_to_stl.mjs" --factory src/createObjectModel.ts --out STL/<имя>.stl --height-mm <высота>`
(Y-вверх → Z-вверх, на стол, по центру, все сетки в одну).

Резьба, гайки, винты, гнёзда под крепёж — не рисовать вручную: `bd_warehouse` (`fastener`, `thread`), запуск
`uvx --no-config --managed-python --python 3.13 --from cadgen==0.7.26 --with bd_warehouse python <скрипт>`
(проверено: `HexNut("M6-1", "iso4032", simple=True)`). Резьбу мельче M6 печатать не стоит — гнездо под гайку или вплавляемую втулку.

## Проверки (скрипты — запускать, не читать)

| Скрипт | Запуск | Что даёт |
| --- | --- | --- |
| `check_fit.py` | `python -I "$S/check_fit.py" STL/*.stl` | габарит на столе, точная проверка угла по треугольникам, замкнутость, вывернутые нормали, площадь опоры, масса при 100 % (верхняя оценка). Код 1 — проблема |
| `slice_check.py` | `python -I "$S/slice_check.py" STL/<имя>.stl [--infill 20%] [--price 1200] [--keep tmp/slice]` | нарезка Bambu Studio без окна: время, граммы, метры, поддержки, «висящие» места, деталь вне стола. Нужен Bambu Studio |
| `plate_layout.py` | `$MESHPY "$S/plate_layout.py" a.stl "b.stl#4" --out STL/столы [--step 15]` | столы с зазором 5 мм и свободным углом (после центровки), план PNG, JSON |
| `render_ref.py` | `$MESHPY "$S/render_ref.py" STL/*.stl --out tmp/ref.png --title "…"` или `--spec ref.json` | PNG «В сборе» с габаритом + «Разнесено» с подписями (z-buffer) |
| `dfam-check` | `uv run --no-project --python 3.13 --with-requirements "$SK/dfam-check/requirements.txt" python "$SK/dfam-check/scripts/dfam_tool.py" measure STL/<имя>.stl --angle-limit 45` (`SK` — папка навыков) | толщины стенок, нависания; `orientations` — выбор ориентации |

Самопроверка по снимку (`$CADGEN stl snapshot STL/<имя>.stl tmp/<имя>.png`, картинку читать уменьшенной): до отдачи
ответить себе на 3–5 вопросов из задания — «есть ли все отверстия и их число?», «габарит совпадает с заданным?»,
«плоская сторона снизу?», «стенки не тоньше 1,2 мм?», «пазы/шипы на месте и с зазором?». Нет — исправить и
повторить. Подход CADCodeVerify (ICLR 2025): вопросы-проверки по картинке заметно снижают ошибки геометрии.

Предупреждение slice_check «floating regions / cantilever» — деталь висит в воздухе: переложить, добавить опору
или включить поддержки; сказать пользователю.

## Отдача

- STL файлами; коротко: размеры, **масса и время из slice_check** (заполнение, слой), стоимость пластика, если
  известна цена; ориентация, нужны ли поддержки, что проверить пробной печатью. Референс сборки PNG — всегда.
- Несколько деталей — STL по столам из `plate_layout.py` + план PNG. Разные цвета — разные столы (запуск по цвету).
- Открыть в Bambu Studio по просьбе: `Start-Process "<путь>.stl"`; нарезанный `--keep` файл `.gcode.3mf` — через
  навык `bambu-labs`. Печать не запускать и не говорить, что она началась.
- Записать в Obsidian: заметка части `Проекты/3D-моделирование/<Часть>.md` (размеры, решения, версии), строка в
  `Журнал/<дата>.md` («Правила памяти.md»). Тексты (описание товара, инструкция) можно отдать FreeLLMAPI.

## Справки (читать по необходимости)

- [reference/design-rules.md](reference/design-rules.md) — стенки, нависания, зазоры, отверстия, текст, мультицвет, резка
- [reference/pitfalls.md](reference/pitfalls.md) — найденные ошибки cadgen, экспорта STL, слайсера, рендера
