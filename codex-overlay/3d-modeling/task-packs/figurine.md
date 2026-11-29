# Фигурки и органические формы

При наличии картинки или видео сначала [разбери референс](reference.md). Зафиксируй характерные пропорции и признаки по крупным кадрам. Поставь центр тяжести над опорой и измеряй тонкие места сечениями.

## Выбор инструмента

- Внешнюю сетку начни с [осмотра входного файла](../../../../.claude/skills/3d-print-bambu/reference/format-preflight.md). Сохрани исходную сетку с материалами, а печатный STL запиши отдельно.

| Задача | Рабочий маршрут |
| --- | --- |
| Лепка по размерам, органические формы | `$baseRoot/scripts/sdf_kit.py`, для соединения с фрагментом сетки `mesh_graft.py` |
| Сложная SDF-лепка, рельеф, упрощение или проверка сетки | Установленный figkit, см. ниже |
| Правка лица, волос или готовой сетки | [Blender без окна](../../../../.claude/skills/3d-print-bambu/reference/blender.md), координаты через `sections.py` |
| Приведение готовой GLB/OBJ/STL к размеру | `uv @meshRun python -X utf8 "$baseRoot/scripts/image_to_mesh.py" --mesh 'tmp/raw.glb' --out 'STL/part.stl' --height-mm 100` |
| Готовая фабрика Three.js | Запускай threejs_to_stl.mjs при наличии фабрики и локальных three/tsx. Наличие отдельного img2threejs смотри в doctor → optional_routes. Для построения по фото с нуля используй локальный Blender или figkit по строкам выше. |

Для фото без готовой сетки сетевые генераторы используй по согласованию. Укажи, какие скрытые стороны восстановлены по предположению. После чистки проверь, сохранились ли тонкие детали и предметы в руках. При необходимости утолсти их локально через `thicken_thin.py` и проверь плоское дно.

## Figkit

В Kimi открой `$baseRoot/reference/figkit.md`, если справочник установлен. В Codex путь к нему описан в `$codexRoot/references/figurine-work.md`. Если справки нет, проверь наличие локальных `$figkitRoot` и `$figkitPython`.

```powershell
$figkitRoot = "$env:USERPROFILE/.codex/toolkits/figurine-from-reference/5.2.0"
$figkitPython = "$env:USERPROFILE/.codex/toolkits/figurine-from-reference/.venv/Scripts/python.exe"
& $figkitPython -X utf8 -I "$figkitRoot/tools/skill.py" doctor --import-check
```

По результату `doctor` выбери раздел в `$figkitRoot/INDEX.tsv`. Перед большой решёткой оцени память через `figkit/grid_budget.py`. Первый прогон шаблона `figkit/example_figure.py` делай с `--height 100 --H 0.3`. Извлечение кадров доступно через общий `sharp_frames.py`, работа с `bpy` через Blender.

## Проверки

- Осмотри фигуру с четырёх сторон через `render_ref.py` или `views_sheet.py`, сравни важные признаки с фото по [разделу референса](reference.md). «Слабо/нет» требует правки либо другого варианта.
- Проверь STL и поддержки по [разделу печати](print.md). В отчёте укажи места поддержек и оставшиеся отличия.
