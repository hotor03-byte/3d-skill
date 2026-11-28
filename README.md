# 3D-модели под печать: навыки Claude

Claude строит модели кодом (build123d) или по картинке (Three.js), проверяет, помещаются ли они на стол и
напечатаются ли, и отдаёт STL. Здесь — навык-обвязка `3d-print-bambu` и установка навыков, на которых он стоит.

Четвёртая часть схемы. Общий порядок — в [Claude_settings](https://github.com/hotor03-byte/Claude_settings).

| Навык | Откуда | Что делает |
|---|---|---|
| `3d-print-bambu` | этот репозиторий | маршрут, правила конструкции, проверка стола (`check_fit.py`), Three.js → STL; вызывается первым |
| `cad`, `dfam-check`, `bambu-labs`, `gcode`, `engineering-drawing`, `dxf`, `step-parts` и др. | [text-to-cad](https://github.com/earthtojake/text-to-cad) | модели скриптами build123d → STEP/STL; проверка печатаемости; открыть в Bambu Studio |
| `img2threejs` | [img2threejs](https://github.com/img2threejs/img2threejs) | модель по картинке кодом Three.js (фигурки, органика) |

## Память и история 3D-навыка

Курируемый снимок ClaudeMemory — инструкции, проекты, настройки Bambu Lab A1, история инструментов и 3D-журнал:
[docs/memory/README.md](docs/memory/README.md). Это документация, а не замена коду навыка.

## Почему это экономит лимиты
* Один навык задаёт маршрут и правила — Claude не выбирает инструмент заново и не переспрашивает принтер.
* Проверки (`check_fit.py`, `dfam-check`) — скрипты: их вывод — пара строк вместо «посмотреть глазами» по
  снимкам, а ошибки ловятся до печати, без лишних кругов «напечатал — переделай».
* «Подводные камни» в навыке — найденные на практике ошибки cadgen: Claude не тратит попытки на их повтор.
* Раскладка столов, референс сборки и нарезка — готовые скрипты (`plate_layout.py`, `render_ref.py`,
  `slice_check.py`): раньше Claude писал их заново в каждом проекте.
* Модель по фото — сначала «Разбор референса» (`ref_zoom.py`: куски фото с сеткой пикселей, таблица деталей,
  замеры, вопросы до модели), после — `compare_ref.py --stl`: модель наложена на фото (выравнивание по
  контрольным точкам снимает наклон снимка), вырезы сравниваются по форме в мм (острый угол виден), в конце —
  список «ИТОГ — ПРАВИТЬ». Ошибки, которые раньше находил пользователь, находит скрипт.
* Масса и время — из настоящей нарезки Bambu Studio, а не «≤ N г при 100 %» (кубик 20 мм: 3,5 г вместо 10,2 г).

## Установка (Windows, PowerShell)

Нужны Node.js, Python 3.13, Git, uv (шаг 1 в Claude_settings).

### 1. Папки uv
Claude Desktop из Магазина подменяет AppData, и uv там ломается. Выносим его папки в профиль (один раз):

```powershell
[Environment]::SetEnvironmentVariable('UV_PYTHON_INSTALL_DIR', "$HOME\.uv\python", 'User')
[Environment]::SetEnvironmentVariable('UV_CACHE_DIR', "$HOME\.uv\cache", 'User')
```

### 2. text-to-cad
```powershell
npx skills add earthtojake/text-to-cad#latest -g -a claude-code -y
uvx --from cadgen==0.7.26 cadgen telemetry off
```

Обновление — та же первая команда (навык `3d-print-bambu` она не трогает).

### 3. img2threejs
```powershell
git clone https://github.com/img2threejs/img2threejs.git $HOME\.claude\skills\img2threejs
```

Обновление: `git -C $HOME\.claude\skills\img2threejs pull`.

### 4. Навык 3d-print-bambu
```powershell
gh repo clone hotor03-byte/3d-skill $env:TEMP\3d-skill
Copy-Item -Recurse -Force "$env:TEMP\3d-skill\3d-print-bambu" "$HOME\.claude\skills\"
cd "$HOME\.claude\skills\3d-print-bambu"; npm install
```

`npm install` ставит `three` и `tsx` — нужны только для перевода моделей img2threejs в STL.
Пакеты Python для раскладки и референсов ставит `uv` сам при первом запуске (`scripts/requirements.txt`).
Для `slice_check.py` нужен установленный Bambu Studio; свои пресеты — переменные `BAMBU_PRINTER`,
`BAMBU_PROCESS`, `BAMBU_FILAMENT`, `BAMBU_BED`, цена пластика — `FILAMENT_PRICE` (₽/кг).

### 5. Свой принтер
Проверка стола берёт размеры из переменных пользователя. Задать один раз под свой принтер (числа — пример):

```powershell
[Environment]::SetEnvironmentVariable('PRINTER_BED', '250,250,250', 'User')   # рабочая область X,Y,Z, мм
[Environment]::SetEnvironmentVariable('PRINTER_ZONE', '0,0', 'User')          # запретная зона спереди-слева X,Y; нет — 0,0
[Environment]::SetEnvironmentVariable('FILAMENT_DENSITY', '1.24', 'User')     # PLA 1.24, PETG 1.27, ABS 1.04
```

Запретная зона — серая область на столе в Bambu Studio / слайсере. Без переменных берутся числа автора
схемы: 250×250×250, зона 18×28, PETG.

Те же сведения записать словами в заметку Obsidian `Проекты/3D-моделирование.md` → «Принтер и материал»
(сопло, AMS, слайсер) — их Claude читает, когда строит модель.

### 6. Перезапуск
Закрыть и открыть Claude Desktop (переменные и навыки подхватываются при старте). Если ставили ECC — снова
`python $HOME\.claude\scripts\skill-tiers.py --apply`, чтобы 3D-навыки были видимы полностью, а лишние — нет.

## Проверка
1. PowerShell — проверка стола на любом STL:
   ```powershell
   python -I "$HOME\.claude\skills\3d-print-bambu\scripts\check_fit.py" "<файл>.stl"
   ```
   Вывод: размеры, объём, масса, «проблем нет» или что не так.
2. Claude (вкладка Code): «сделай кубик 20 мм с отверстием 5 мм под печать». Claude должен начать с навыка
   `3d-print-bambu`, построить через `cad`, проверить и отдать STL.

## Bambu Monitor — слежение за принтерами
Отдельное приложение (папка `bambu-monitor/`), к Claude не привязано и лимитов не тратит. Работает в браузере
на `http://127.0.0.1:8765`, только на этом компьютере: живой статус принтеров Bambu Lab (A1, A1 mini, P1S, P1P,
X1C), статистика и себестоимость печати, ошибки HMS с текстом на русском, счётчики техобслуживания, кадр с
камеры, уведомления в Telegram. Команд принтеру не отправляет — только читает статус по локальной сети (MQTT).

Установка:
```powershell
Copy-Item -Recurse "$env:TEMP\3d-skill\bambu-monitor" "$HOME\Documents\3D\Bambu Monitor"
cd "$HOME\Documents\3D\Bambu Monitor"
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Дальше — `Запуск.bat` (или `Демо.bat`, чтобы посмотреть без принтера). Принтер добавляется во вкладке
«Настройки»: IP, серийный номер и код доступа с экрана принтера (или кнопка «Найти принтеры в сети»).
Чтобы собирал данные постоянно — `Автозапуск — включить.bat`. Подробно — `bambu-monitor/README.md`,
устройство кода — `bambu-monitor/docs/CODEMAP.md`.

Настройки, коды доступа и токены хранятся только в `bambu-monitor/data/` на своём компьютере — эта папка в git
не попадает. Проверка: `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`, затем
`.venv\Scripts\python.exe -m pytest -q` (107 тестов).

## Что внутри
```
3d-print-bambu/
  SKILL.md                     порядок работы (чек-лист), маршрут, команды, отдача
  reference/design-rules.md    стенки, нависания, зазоры PETG, текст, мультицвет, резка
  reference/pitfalls.md        найденные ошибки cadgen, CLI Bambu Studio, раскладки, рендера
  scripts/check_fit.py         стол, угол (точно по треугольникам), замкнутость, опора, масса (только стандартный Python)
  scripts/slice_check.py       нарезка в Bambu Studio без окна: время, граммы, поддержки, «висящие» места
  scripts/plate_layout.py      раскладка STL по столам: зазор, свободный угол после центровки, план PNG
  scripts/render_ref.py        референс «В сборе / Разнесено» PNG (z-buffer, подписи)
  scripts/compare_ref.py       модель по фото: лист «фото | модель» в одном масштабе, ширина силуэта по уровням
  examples/shell_from_photo.py образец оболочки по фото (маска): замеры силуэта, посадка на лицо, прорези, рельеф
  scripts/threejs_to_stl.mjs   модель img2threejs → STL (Y-вверх → Z-вверх, на стол, по центру)
  scripts/requirements.txt     numpy, scipy, shapely, trimesh, pillow, matplotlib (для uv run)
  package.json                 three, tsx для threejs_to_stl.mjs
bambu-monitor/                 приложение слежения за принтерами (Python, paho-mqtt)
docs/CODEMAP.md                карта кода: функции, связи, константы, тесты
docs/RESEARCH.md               исследование: аналоги, статьи, 40+ источников, что взято
tests/                         pytest: 35 тестов (в т.ч. настоящая нарезка и Three.js → STL)
```

## Тесты
```powershell
uv run --no-project --python 3.13 --with-requirements 3d-print-bambu/scripts/requirements.txt --with pytest python -m pytest --basetemp=.pytest_tmp
```
Тест нарезки пропускается без Bambu Studio, тест Three.js — без `npm install` в папке навыка.
