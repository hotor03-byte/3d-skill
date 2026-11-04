# 3D-модели под печать: навыки Claude

Claude строит модели кодом (build123d) или по картинке (Three.js), проверяет, помещаются ли они на стол и
напечатаются ли, и отдаёт STL. Здесь — навык-обвязка `3d-print-bambu` и установка навыков, на которых он стоит.

Четвёртая часть схемы. Общий порядок — в [Claude_settings](https://github.com/hotor03-byte/Claude_settings).

| Навык | Откуда | Что делает |
|---|---|---|
| `3d-print-bambu` | этот репозиторий | маршрут, правила конструкции, проверка стола (`check_fit.py`), Three.js → STL; вызывается первым |
| `cad`, `dfam-check`, `bambu-labs`, `gcode`, `engineering-drawing`, `dxf`, `step-parts` и др. | [text-to-cad](https://github.com/earthtojake/text-to-cad) | модели скриптами build123d → STEP/STL; проверка печатаемости; открыть в Bambu Studio |
| `img2threejs` | [img2threejs](https://github.com/img2threejs/img2threejs) | модель по картинке кодом Three.js (фигурки, органика) |

## Почему это экономит лимиты
* Один навык задаёт маршрут и правила — Claude не выбирает инструмент заново и не переспрашивает принтер.
* Проверки (`check_fit.py`, `dfam-check`) — скрипты: их вывод — пара строк вместо «посмотреть глазами» по
  снимкам, а ошибки ловятся до печати, без лишних кругов «напечатал — переделай».
* «Подводные камни» в навыке — найденные на практике ошибки cadgen: Claude не тратит попытки на их повтор.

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

## Что внутри
```
3d-print-bambu/
  SKILL.md                    порядок работы, правила конструкции, проверка, подводные камни
  scripts/check_fit.py        стол, запретная зона, замкнутость сетки, масса (только стандартный Python)
  scripts/threejs_to_stl.mjs  модель img2threejs → STL (Y-вверх → Z-вверх, на стол, по центру)
  package.json                three, tsx для threejs_to_stl.mjs
```
