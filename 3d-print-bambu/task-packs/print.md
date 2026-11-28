# Проверка STL и подготовка к печати

Подготовь `$baseRoot` и `$meshRun` по [общим правилам](core.md). Из корня модели передай точные имена STL.

```powershell
python -X utf8 "$baseRoot/scripts/check_fit.py" 'STL/part.stl'
python -X utf8 "$baseRoot/scripts/slice_check.py" 'STL/part.stl'
uv @meshRun python -X utf8 "$baseRoot/scripts/render_ref.py" 'STL/part.stl' --out 'tmp/assembly.png'
```

Для нескольких STL собери массив путей в PowerShell. Слайсер принимает список деталей для стола, а кратность можно задать в `plate_layout.py`, например `'STL/part.stl#4'`.

```powershell
$stls = @(Get-ChildItem -LiteralPath 'STL' -Filter '*.stl' -File | ForEach-Object FullName)
uv @meshRun python -X utf8 "$baseRoot/scripts/plate_layout.py" @stls --out 'tmp/plates'
uv @meshRun python -X utf8 "$baseRoot/scripts/render_ref.py" @stls --out 'tmp/assembly.png'
```

Для сборки с отдельной печатной ориентацией деталей укажи `--spec assembly.json`. Поля `rotate` и `move` задают положение в сборке. Проверь её габарит на PNG.

## Поддержки и измерения

- `check_fit.py` проверяет стол, запретную зону, замкнутость, нормали и площадь опоры. Код 1 требует исправления. Для отдельной проверки толщин и нависаний в Kimi используй установленный `dfam-check`.

  ```powershell
  $dfamRoot = Join-Path (Split-Path $baseRoot) 'dfam-check'
  uv run --offline --no-project --python 3.13 --with-requirements "$dfamRoot/requirements.txt" python -X utf8 "$dfamRoot/scripts/dfam_tool.py" measure 'STL/part.stl' --angle-limit 45
  ```

- Код 2 у `dfam_tool.py` означает частичный отчёт. Проверь список `partial_sections` до вывода о печатаемости.
- `slice_check.py` запускает локальный Bambu Studio CLI. Для `floating regions` или `cantilever` сделай снимок снизу через `render_ref.py --elev -30`. Исправь ориентацию или добавь поддержки и повтори проверку.
- В Codex после проверки установки используй `$codexRoot/references/print-settings.md` для `geo_report.py` и `print_settings.py`. Для подготовки GLB возможна отдельная ветвь `$codexRoot/references/print-preparation.md`, если есть соответствующее окружение.

## Настройки Bambu

- Подтверждённый профиль A1, 0,4 мм, PETG использует `0.20mm Standard @BBL A1`, `Bambu PETG Basic @BBL A1` и `Textured PEI Plate`. Сверь доступные пресеты перед нарезкой.
- В Bambu Studio 02.09.02.62 обнаружение тонких стенок доступно с Classic. Для тонких стенок и мостов около 1 мм проверь `wall_generator=classic` и `detect_thin_wall=1`. В Line Type удостоверься, что мост проходит как Wall. `inner_wall_line_width` ищи в «Процесс → Качество → Внутренняя стенка».
- Для миниатюр около 40 мм из PLA и сопла 0,2 мм открой [профиль A1](../reference/miniatures-a1-02-pla.md).

Отдай пути к STL и PNG, габариты, рекомендации по поддержкам и выявленные ограничения. Масса и время берутся из нарезки и сообщаются по запросу.
