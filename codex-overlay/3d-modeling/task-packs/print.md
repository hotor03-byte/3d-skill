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

- Для сверки уже нарезанного файла открой [диагностику G-code](../../../../.claude/skills/3d-print-bambu/reference/gcode-lens.md). Она читает команды до конца файла по правилам предпросмотра Bambu Studio.
- Перед физической пробой заполни [план замеров](../../../../.claude/skills/3d-print-bambu/reference/print-experiment.md). Привяжи его к STL, G-code и паспорту нарезки. Замеры внеси отдельно после пробы.

- Перед обработкой внешнего STL, GLB, 3MF или STEP сделай [осмотр входного файла](../../../../.claude/skills/3d-print-bambu/reference/format-preflight.md). Уточни масштаб STL по исходным данным или целевому габариту.

- `check_fit.py` проверяет стол, запретную зону, замкнутость, нормали и площадь опоры. Код 1 требует исправления. Для отдельной проверки толщин и нависаний в Codex используй geo_report.py. Команда ниже относится к Kimi с установленным dfam-check.

  ```powershell
  $dfamRoot = Join-Path (Split-Path $baseRoot) 'dfam-check'
  uv run --offline --no-project --python 3.13 --with-requirements "$dfamRoot/requirements.txt" python -X utf8 "$dfamRoot/scripts/dfam_tool.py" measure 'STL/part.stl' --angle-limit 45
  ```

- Код 2 у `dfam_tool.py` означает частичный отчёт. Проверь список `partial_sections` до вывода о печатаемости.
- `slice_check.py` запускает локальный Bambu Studio CLI. Для `floating regions` или `cantilever` сделай снимок снизу через `render_ref.py --elev -30`. Исправь ориентацию или добавь поддержки и повтори проверку.
- В Codex после проверки установки используй `$codexRoot/references/print-settings.md` для `geo_report.py` и `print_settings.py`. Для подготовки GLB возможна отдельная ветвь `$codexRoot/references/print-preparation.md`, если есть соответствующее окружение.

Для STL стандартные лимиты - 128 МиБ и 1 млн треугольников. При работе с известной локальной моделью их можно изменить переменными SKILL3D_MAX_STL_MIB и SKILL3D_MAX_TRIANGLES. Для 3MF сверяются число записей, пути и распакованный размер. Лимиты относятся к этим инструментам.

## Настройки Bambu

- При повторяемой нарезке сохрани [паспорт профиля](../../../../.claude/skills/3d-print-bambu/reference/slice-profile.md) через `slice_check.py --keep`. Укажи фактическую пластину, сопло, AMS и катушку, если известны.

- Подтверждённый профиль A1, 0,4 мм, PETG использует `0.20mm Standard @BBL A1`, `Bambu PETG Basic @BBL A1` и `Textured PEI Plate`. Сверь доступные пресеты перед нарезкой.
- Для тонкого места измерь толщину и протяжённость, отметь положение и тип: стенка, мост или нависание. В одной версии Bambu Studio и с одним профилем сравни Classic с Detect thin wall и Arachne. В Line Type проверь нужные слои, ширину линий, непрерывность, перекрытия и шов. Поддержки и слои интерфейса проверь отдельно. Цифровая проверка не подтверждает физическую прочность.
- Для сохранения обеих нарезок и отчёта используй [команду thin-wall](../references/print-settings-core.md#сравнение-тонкого-участка).
- Для миниатюр около 40 мм из PLA и сопла 0,2 мм открой [профиль A1](../../../../.claude/skills/3d-print-bambu/reference/miniatures-a1-02-pla.md).

Отдай пути к STL и PNG, габариты, рекомендации по поддержкам и выявленные ограничения. Масса и время берутся из нарезки и сообщаются по запросу.
