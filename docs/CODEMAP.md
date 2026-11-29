# Карта кода навыка 3d-print-bambu

<!-- generated: skill-health release -->
| Набор | Запущено | Пропущено |
| --- | ---: | ---: |
| common | 168 | 0 |
| printable | 13 | 0 |
| figkit | 57 | 0 |

| Канонический скрипт | Строк |
| --- | ---: |
| asset_manifest.py | 201 |
| bd_kit.py | 119 |
| blender_kit.py | 552 |
| blender_run.py | 128 |
| blender_views.py | 38 |
| check_fit.py | 298 |
| compare_ref.py | 686 |
| detail_sheet.py | 87 |
| efficiency.py | 341 |
| format_preflight.py | 391 |
| gcode_lens.py | 403 |
| head_graft.py | 141 |
| image_to_mesh.py | 244 |
| mesh_graft.py | 122 |
| plate_layout.py | 350 |
| print_experiment.py | 286 |
| ref_zoom.py | 223 |
| reference_coverage.py | 226 |
| render_ref.py | 273 |
| sand3d_examples.py | 147 |
| sdf_kit.py | 509 |
| sections.py | 289 |
| sharp_frames.py | 293 |
| skill_health.py | 1109 |
| slice_check.py | 503 |
| test_skill_health.py | 510 |
| thicken_thin.py | 79 |
| views_sheet.py | 133 |

Обязательный старт - 8 файлов, 49675 байт, 14962 tokens_est.
<!-- end: skill-health release -->

Обновлено 2026-11-29. Здесь карта общего набора для Codex и Kimi. [Быстрый старт](../3d-print-bambu/START.md), [проверка среды](../3d-print-bambu/task-packs/maintenance.md) и [уроки сессии](../3d-print-bambu/reference/session-learning.md). Codex берёт дополнительные файлы из [канонической накладки](../codex-overlay/README.md) и использует установленные `3d-modeling/scripts` и `3d-modeling/references`, Kimi - собственную копию BASE.

## Проверка установок

В Codex команда scripts/skill_health.py release --json проверяет маршруты, индекс, синхронизацию, тесты, стартовый объём и таблицу в обеих картах CODEMAP. Параметр --write-codemap обновляет таблицы из свежего прогона. Kimi проверяется отдельно командами doctor --strict --probe --json и test --figkit --json. Правила допустимых отличий между копиями описаны в [copy-manifest.json](copy-manifest.json). Резервный base-full.bak.md и исторический отчёт startup-baseline-2026-11-27.json остаются локальными файлами обслуживания.

## Проверка на готовых примерах

Отдельный обязательный прогон перед выпуском запускает обе установки:

    python -X utf8 3d-print-bambu/scripts/skill_health.py golden --json

Для отдельной установки добавь --agent codex или --agent kimi. Записываются первые успешные проверки, коды и длительность каждого запуска, хэш комплекта и фиксированное начальное значение генератора. При таймауте сценарий повторяется один раз в новой папке.

Из корня репозитория запусти один и тот же набор для каждой установки отдельной командой. В PowerShell задай `$baseRoot` на физический BASE для Codex или каталог `.kimi-code/skills/3d-print-bambu` для Kimi. Укажи соответствующее значение `--agent`.

    uv run --offline --no-project --python 3.13 --with-requirements "$baseRoot/scripts/requirements.txt" --with rtree --with build123d --with duckdb python -B -X utf8 tests/golden_3d.py --agent codex --out "$env:TEMP/3d-skill-golden"

Сценарии: размерная деталь, посадка с PNG, фигурка с плоской базой, купон Classic/Arachne, раскладка с запретной зоной, GLB → STL → нарезка. Отчёт и артефакты сохраняются в отдельной папке каждого прогона. Отчёт фиксирует коды результатов, время, версии и хэши. Проверяется исполнение скриптов установленного навыка в локальной среде. Выбор навыка самим агентом и физическая проба проверяются отдельно.

Для внешних файлов действует [порядок происхождения и лицензий](../3d-print-bambu/reference/asset-provenance.md). Сценарии создают исходные модели локально.

## Как навыки работают в паре

```
запрос «сделай/проверь/разложи модель»
        │
        ▼
3D-контекст.md → SKILL.md (loader) → START.md (router) → task-packs/core.md + один pack
        │
        ▼
cad (build123d → STEP/STL)                                                   ── механика, размеры, чертёж
        │                         │      план — sand3d_examples.py, гладкие тела — bd_kit.py,
        │                         │      как писать — reference/model-code-rules.md
        │                         ├──► image_to_mesh.py (Hunyuan3D-2 / --mesh) ── фигурка по картинке или сетка Rodin/Meshy
        │                         ├──► sdf_kit.py (+ mesh_graft.py)           ── органика с размерами по видео:
        │                         │      форма — SDF, фактура — кусок нейросетевой сетки (гибрид)
        │                         ├──► img2threejs ─► threejs_to_stl.mjs      ── запасной путь для фигурок
        │                         └──► blender_run.py ─► src/*_blender.py (blender_kit) ── черты лица точными
        │                                телами: глаза, рот, зубы, брови, пряди; координаты — sections.py
        ▼
до модели:  sharp_frames.py (резкие кадры видео) ─► ref_zoom.py (сетка пикселей, обводки)
STL ─► check_fit.py ─► (снимок cadgen) ─► dfam-check ─► slice_check.py (Bambu Studio CLI)
        │
        ├─► compare_ref.py  ─► «фото | модель | наложение»: силуэт, вырезы, точки, ракурс, ИТОГ
        ├─► detail_sheet.py ─► «крупный кадр | снимок модели» по деталям (морда, шерсть, лапы)
        ├─► plate_layout.py ─► STL по столам + план PNG + JSON
        └─► render_ref.py   ─► PNG «В сборе / Разнесено»
        ▼
отдача STL и PNG, метрики по запросу, урок сессии при наличии
```

## Миниатюры PLA, A1 0,2 мм (2026-11-22)

`3d-print-bambu/reference/miniatures-a1-02-pla.md` содержит стартовые настройки для фигурок 40 мм, критерии проверки и первичные источники. Маршрут находится в `task-packs/print.md`. Геометрия и физическая печать не проверялись; исполняемый код не изменён.

## Файлы

| Файл | Зависимости | Назначение |
| --- | --- | --- |
| `3d-print-bambu/SKILL.md` | — | короткий loader: компактный контекст → START.md → core.md + один pack |
| `3d-print-bambu/START.md` | — | общий router, матрица агентов, completion gates, контракт `3d-tool-result/v1`, telemetry, stable/dynamic/checkpoint |
| `3d-print-bambu/task-packs/core.md` | — | всегда загружаемые правила, окружение, проверки, выдача, границы и порядок контекста |
| `3d-print-bambu/task-packs/reference.md` | — | фото/видео, замеры, перспектива и reference-инструменты |
| `3d-print-bambu/task-packs/cad.md` | — | размерный CAD, спецификации, build123d и посадки |
| `3d-print-bambu/task-packs/figurine.md` | — | фигурки, органика, SDF, figkit и Blender |
| `3d-print-bambu/task-packs/print.md` | — | STL, печатаемость, раскладка, slicer, профиль A1/PETG и проверенные зависимости Classic/Arachne |
| `3d-print-bambu/task-packs/maintenance.md` | — | тесты, карты, telemetry, общий runner/hash-sync, контекст и безопасное обновление |
| `3d-print-bambu/reference/session-learning.md` | — | как сохранить один проверенный приём, переиспользовать его и оценить эффект |
| `3d-print-bambu/reference/design-rules.md` | — | стенки, нависания, зазоры PETG, текст, AMS, резка |
| `3d-print-bambu/reference/model-code-rules.md` | — | как писать скрипт build123d (8 правил sand3d): оглавление, деталь — функция, размер один раз, сетки/зеркала, словарь sand3d → build123d |
| `3d-print-bambu/reference/pitfalls.md` | — | ошибки cadgen, CLI Bambu Studio, раскладки, рендера, органики по видео, шерсти и гибрида, Blender без окна, пересадки головы |
| `3d-print-bambu/reference/vision.md` | — | как лучше видеть картинку и модель: 10 правил, разбор `watch` (не ставить, 2 идеи взяты), Blender MCP (не нужен), 26 источников |
| `3d-print-bambu/reference/blender.md` | — | правка фигурки в Blender без окна: порядок, образец (глаза Юлия), шпаргалка `blender_kit`, таблица «без окна против MCP», ловушки |
| `scripts/check_fit.py` | только stdlib | стол и объём до округления, замкнутость, опора, масса при 100 %, ошибки по каждому STL |
| `scripts/slice_check.py` | stdlib + Bambu Studio | нарезка без окна: сверка свежего 3MF и JSON по id стола, наличие G-code, явные поддержки и выход за стол |
| `scripts/plate_layout.py` | numpy, scipy, shapely, trimesh, pillow | укладка STL по столам |
| `scripts/render_ref.py` | numpy, trimesh, matplotlib | референс сборки (двусторонний z-buffer), общий масштаб «В сборе / Разнесено», `rotate`/`move` детали |
| `scripts/compare_ref.py` | numpy, scipy, pillow, trimesh | сравнение с фото: ортопроекция STL, наложение, вырезы, точки, ракурс, `--ref-clean`, итог |
| `scripts/ref_zoom.py` | pillow | куски фото ×k с сеткой в исходных пикселях, своя обводка поверх |
| `scripts/sharp_frames.py` | numpy, opencv; yt-dlp для `--url` | самые резкие кадры видео по краям предмета (в куске `--crop`), `--bright` для тёмного пластика, `--views` — разные ракурсы, `--url` — видео по ссылке |
| `scripts/detail_sheet.py` | pillow | лист «крупный кадр \| снимок модели» по деталям |
| `scripts/image_to_mesh.py` | gradio_client, trimesh, manifold3d | картинка → STL через Hunyuan3D-2 (Hugging Face) или готовая сетка `--mesh`; чистка, масштаб, подставка |
| `scripts/bd_kit.py` | numpy, build123d | сечения-суперэллипсы, loft по сечениям, тело по трём видам |
| `scripts/sand3d_examples.py` | duckdb | поиск программ похожих предметов в датасетах sand3d (Hugging Face), запись .py и картинок |
| `scripts/sdf_kit.py` | numpy, scikit-image, trimesh | органика SDF: примитивы, поле с плавным слиянием, гравировка, лапа, вырезание силуэтов, шерсть |
| `scripts/mesh_graft.py` | numpy, scipy, trimesh, scikit-image | вклейка куска нейросетевой сетки в поле SDF (гибрид) |
| `scripts/views_sheet.py` | numpy, trimesh, pillow, render_ref | лист «свет \| карта нормалей» по видам в общем масштабе, `--box` — область крупно, `--ref` — картинка первой ячейкой |
| `scripts/blender_views.py` | Blender, blender_kit | CLI листа видов: `load` + `snap` из blender_kit |
| `scripts/blender_kit.py` | Blender (bpy, bmesh, mathutils, numpy внутри Blender) | набор правки фигурки: загрузка/сохранение, резаки, булевы с проверкой объёма, shrink/smooth/remesh, глаза, снимок matcap |
| `scripts/blender_run.py` | только stdlib | запуск скрипта в Blender без окна: поиск Blender, `--python-exit-code 1`, путь к blender_kit, stderr UTF-8, отсев шума |
| `scripts/sections.py` | numpy, trimesh, matplotlib | сечения STL с сеткой в мм и пределы контуров (`--json`); написан fl-code, доделан Claude |
| `scripts/head_graft.py` | numpy, scipy, trimesh, manifold3d | детальная голова на тело: ICP с масштабом, тело − коробка + голова с нахлёстом |
| `scripts/thicken_thin.py` | numpy, scipy, trimesh, scikit-image | утолщение тонкого (открытие шаром) и пересборка вокселями 0,15 мм |
| `examples/shell_from_photo.py` | numpy, scipy, shapely, trimesh, manifold3d | образец оболочки по фото (маска) |
| `scripts/threejs_to_stl.mjs` | node, three, tsx | фабрика img2threejs → STL |
| `scripts/requirements.txt` | — | пакеты для `uv run --with-requirements` |
| `scripts/efficiency.py` | только stdlib | `measure` файлов, `record`/`summary` telemetry; стоимость только по явным usage/ценам, без prompts/commands/env |
| `scripts/skill_health.py` | только stdlib | инвентаризация doctor/audit, тесты и `doctor --strict --probe` для реальных офлайн-импортов, Blender и локальной нарезки Bambu |
| `scripts/test_skill_health.py` | только stdlib | unittest: capability, API, ссылки, копии, индекс, компактный startup, shared runner/hash/shim, контекст, разделение Python-сред |
| `package.json` | — | three, tsx для threejs_to_stl |
| `tests/` | pytest | регрессионные и интеграционные тесты BASE; Bambu, Blender и Node проверяются при наличии |

## check_fit.py
| Функция | Что делает |
| --- | --- |
| `env_floats(name, default)` | числа из `PRINTER_BED`, `PRINTER_ZONE`, `FILAMENT_DENSITY`; ошибка → `SystemExit` с текстом |
| `read_stl(path)` | двоичный (через `struct.iter_unpack`) или текстовый STL → список треугольников |
| `mesh_facts(tris)` | габарит, объём (знак → вывернутые нормали), открытые рёбра, вырожденные треугольники, площадь опоры (грани на z_min с нормалью вниз) |
| `zone_hit(w, d)` | грубо: задевает ли отцентрованный габарит угол |
| `_tri_hits_rect`, `zone_hit_exact(tris, rotate90)` | точно: пересекает ли хоть один треугольник угол после центровки (разделяющие оси) |
| `placement(size, tris)` | варианты «как есть» / «90°», выбор подходящего |
| `base_warning(facts)` | мало опоры у высокой детали → кайма |
| `check(path)` → dict | всё вместе: `problems` (мешают печати) и `warnings` |
| `summary`, `main` | вывод; коды 0 / 1 / 2 |

## slice_check.py
| Функция | Что делает |
| --- | --- |
| `find_slicer()` | `BAMBU_STUDIO`, `Program Files\Bambu Studio`, macOS, PATH |
| `preset_roots()` | `BAMBU_PRESETS`, `%APPDATA%\BambuStudio\user\*`, `system\BBL` |
| `load_preset(kind, name, roots)` | разворачивает цепочку `inherits` (свои пресеты важнее системных); нет пресета — подсказка похожих имён |
| `apply_overrides(process, infill, sets)` | новая копия пресета печати с заполнением и `ключ=значение` |
| `grams_from_length`, `parse_gcode_header`, `parse_slice_info` | масса по длине нити; шапка G-code; поддержки/вне стола/предупреждения из 3MF |
| `summarize(workdir, filament, price)` | сводка по столам из `result.json` + 3MF + G-code |
| `slice_files(...)` | временная папка → полный пресет → `bambu-studio --arrange 1 --curr-bed-type … --slice 0 --export-3mf` → сводка; `--keep` копирует `.gcode.3mf` |
| `text_report`, `hms`, `main` | вывод; коды 0 / 1 / 2 |

## plate_layout.py
| Элемент | Что делает |
| --- | --- |
| `Part`, `Placed`, `Plate` | деталь (сетка + след), поставленная деталь (угол, сдвиг, след), стол (растр занятости) |
| `footprint(mesh)` | след на XY: объединение проекций треугольников (shapely) |
| `load_parts(specs)` | `файл.stl#N` → N деталей |
| `raster(poly, res)`, `disk` | растр следа 0,5 мм/пиксель; ядро зазора |
| `Layout._try` | все позиции через свёртку (FFT) с расширенной на зазор занятостью; оценка — площадь общего габарита; первая позиция, где угол свободен после центровки |
| `Layout._corner_free` | проверка угла без копии растра (кэш по границам) |
| `Layout._repack` | переложить стол заново вместе с новой деталью (прижим к двум углам) |
| `Layout.add` | дозаложить → переложить → новый стол → «не влезает» |
| `verify(plate, gap)` | точная проверка геометрией: края, зона, зазоры, заполнение |
| `plate_mesh`, `draw_plan`, `main` | STL стола (центр в 0), план PNG, JSON; коды 0 / 1 / 2 |

Холст вдвое больше стола: раскладка растёт в любую сторону, габарит ограничен столом минус `EDGE_MARGIN`.

## render_ref.py
| Элемент | Что делает |
| --- | --- |
| `Camera` | ортогональная проекция (как `view_init` matplotlib), глубина в пикселях |
| `_raster_triangle`, `render`, `_outline` | z-buffer без back-face culling, двусторонняя нормаль для света, контур по скачку глубины |
| `auto_explode(meshes, factor)` | ступени вверх по высоте + разнос в стороны от центра |
| `load_views`, `sheet`, `from_spec`, `main` | два вида на листе, единый `span` камер обеих панелей, подписи на «Разнесено», JSON-описание сборки |

## compare_ref.py
| Элемент | Что делает |
| --- | --- |
| `object_mask(img, tol, mode)` → (силуэт, с вырезами) | auto — отличие от цвета рамки; dark/light — порог `auto_level` (середина «предмет … фон»), блики светлее фона тоже предмет; размыкание убирает стрелки; широкое замыкание только для внешнего силуэта, вырезы без сглаживания |
| `stl_raster(path, view, h, turn)` | ортопроекция STL (PIL-полигоны, 256 тыс. треугольников за 0,3 с), оси `--stl-view`, поворот вокруг вертикали |
| `find_turn` | ракурс снимка: поворот с наибольшим IoU силуэтов (5°, затем 1°) |
| `profile(m)` | отношение ширина/высота, ширина и центр силуэта на уровнях 10…90 % высоты |
| `read_points`, `umeyama`, `align` | контрольные точки; подобие «сдвиг + масштаб + поворот» по точкам (≥ 2), иначе по рамке силуэта |
| `place`, `holes`, `traced`, `contour_gap`, `iou` | модель на кадре фото (аффинное преобразование); вырезы фото (фон или обводка JSON); Хаусдорф контура выреза |
| `problems`, `mirror_pairs`, `print_report` | «ИТОГ — ПРАВИТЬ» по порогам `TOL_*`; несимметричное фото (снимок под углом) |
| `panel`, `draw_overlay`, `details`, `main` | лист «фото \| модель \| наложение» + крупные куски; `--json` |

## ref_zoom.py
`parse_box` / `clip_box` → `zoom(img, box, k, step, traces, closed)`: LANCZOS ×k, линии на кратных `step`, каждая
пятая красная с подписью, ломаные из JSON поверх. Написан помощником fl-code (gpt-oss/qwen), исправлены сетка
не от кратных координат, код 2 при ошибке рамки, `--closed`.

## sharp_frames.py
`edge_sharpness` (резкость по краям предмета, не по фону; с `--crop` — только в куске) → `rank` (лучшие кадры
окна, медиана для отсечки; `step` — каждый step-й кадр через `grab`; `thumbs` — миниатюры) → `enhance`
(увеличение с нерезкой маской; `--bright` — CLAHE + гамма) → `save` (`imencode().tofile`: OpenCV не пишет в путь
с кириллицей). По мотивам навыка watch (10.11.2026): `thumb` (серый 16×16) → `distinct` (жадно по убыванию
резкости, берётся кадр, отличный от всех взятых > `VIEW_DIFF`; итог по времени) — `--views N`;
`yt_dlp_cmd` (yt-dlp или `uvx yt-dlp`) → `download` (`b[height<=1080]/b` одним файлом, путь из `--print
after_move:filepath`, хвост stderr и таймаут → RuntimeError) — `--url`. Правку сделал aider-edit (gpt-oss-120b),
Claude добавил забытые ключи CLI, переписал тесты, убрал лишнее.

## detail_sheet.py
`parse_row("Имя=кадр.jpg,модель.png")` → `build(rows)`: строки одинаковой высоты, подписи; только pillow.

## image_to_mesh.py
`generate` (пространства Hugging Face по очереди, параметры **по именам** — у Hunyuan3D-2.1 нет caption) или
`--mesh` (готовая сетка, `up_axis`: GLB/OBJ — Y-вверх, STL/3MF/PLY — Z-вверх, `--up` вручную) →
`clean` (склейка, самый крупный кусок, заделка дыр, упрощение) → `place` (Y-вверх → Z, лицом к −Y = вид картинки,
масштаб по высоте; `up="z"` — без поворота) → `add_base` (подставка, manifold3d) → `finalize` (float32 + manifold — замкнута и после STL).

## sdf_kit.py
| Элемент | Что делает |
| --- | --- |
| `capsule`, `sphere`, `ellipsoid`, `frame`, `fluted`, `halfspace` | примитивы (f, lo, hi); `ry` — сплющить по Y; полуоси эллипсоида — вдоль оси, по Z, по Y |
| `Field` (`add`, `sub`, `mesh`) | решётка SDF, считается только в рамке примитива; плавное объединение/вычитание `k`; `mesh` — marching cubes, ошибки: несколько кусков (с центрами), пустота внутри, касание края поля |
| `catmull`, `tube` | сплайн по точкам и «трубка» переменного радиуса (туловище, хвост, шея) |
| `surface_y`, `engrave_line` | наружная поверхность по Y (снаружи внутрь); бороздка заданной глубины по ней (рот, складки) |
| `paw` | лапа-«тапочка»: пятка, подошва, пальцы веером |
| `polygon_sdf_2d`, `carved` | «вырезание силуэтов»: профиль сбоку ∩ ширина сверху, рёбра скруглены (морда) |
| `wool_ball` | старый помпон: ядро + пряди-капсулы (мало фактуры, пудель v5) |
| `band`, `band_path` | лента-прядь: капсула, сплющенная по нормали поверхности; лента по точкам с нормалями |
| `cut_groove` | борозда между прядями тремя ступенями наружу (без пустот под широкой лентой) |
| `yarn_ball` | помпон-клубок: ядро + ленты-меридианы с подкруткой, борозды до ядра, «узел» на полюсах |
| `knot_ball` | помпон-узел на лапе: косые валики-петли вокруг оси, бугристый контур |

## mesh_graft.py
| Элемент | Что делает |
| --- | --- |
| `similarity_2d`, `place_xz` | подобие XZ по двум парам точек; Y тем же масштабом, середина на 0; `grow` — сдвиг целей наружу под будущее ужатие |
| `sdf_grid` | поле расстояний сетки: знак по заполненной вокселизации, величина у поверхности — KD-дерево по 1,5 млн точек |
| `sharpen` | усиление рельефа полосой частот (мелкий шум не раздувается) |
| `smooth_max` | плавное пересечение (край маски без полки) |
| `grid_sampler`, `polygon_mask_px` | трилинейная выборка решётки; маска-многоугольник в пикселях кадра |

## bd_kit.py
| Элемент | Что делает |
| --- | --- |
| `superellipse_pts(w, d, n, taper, count)` | контур (count, 2): n 2 — эллипс, 4 — скруглённый квадрат; taper сужает +Y |
| `station(z, w, d, x, y, n, taper)` | сечение (count, 3) на высоте z со сдвигом |
| `loft_stations(*stations, ruled)` | тело через сечения; z строго растут; гладкий loft выгибается за сечения (ваза 80 → 87,4 мм) |
| `body_stations`, `loft_body(plan, top, bottom, n, step)` | тело вдоль Y по трём видам: план (y, ширина), верх и низ сбоку (y, z); `np.interp` |
| `_wire`, `_loft` | Spline periodic / Polyline → Wire; вывернутое тело (объём < 0) — сечения в обратном порядке |

## sand3d_examples.py
| Элемент | Что делает |
| --- | --- |
| `DATASETS`, `source(dataset, split)` | `hf://datasets/Sandflow/sand3d-<objaverse\|cad>/data/<…>/<split>-*.parquet` |
| `build_query` | SQL: слова и категория — только параметрами `?`; порядок — совпадение по `entry`, f_score ↓, длина программы ↑ |
| `search`, `families`, `fetch_renders` | запросы DuckDB (удалённо, только нужные колонки; картинки — отдельным запросом по id) |
| `save` | `<№>_<entry>.py` с шапкой (датасет, id, f_score, CC BY 4.0) и `.png` |
| `main` | коды 0 / 1 (ничего) / 2 (датасет недоступен); проверено 09.11: 4 миски за 29 с |

Образец: `Documents/3D/Вешалка/src/nn_hair.py` — точки самого кока, ужатие 1 мм, усиление 3,0, зеркало стороны,
растяжка ушей, маска по кадру 206.

## views_sheet.py
| Функция | Что делает |
| --- | --- |
| `label_font` | шрифт с кириллицей (arial / DejaVu), иначе квадраты |
| `crop_box(mesh, box)` | грани с центром в коробке; пусто → `SystemExit` |
| `render_view(mesh, elev, azim, size, mode, span=None)` | `light` — серый со светом и контуром, `normals` — видимая двусторонняя нормаль в осях камеры как RGB; общий `span` сохраняет масштаб |
| `build_sheet(...)` | два ряда (свет, нормали) и все азимуты с одним `span`, референс первой ячейкой; предупреждение > 1568 px |

## blender_views.py
`parse` (аргументы после `--`) → `bk.load` → `bk.snap`. Азимут как у render_ref (−90 — со стороны −Y). Запуск через
blender_run.py или напрямую `blender -b --python` (сам добавляет свою папку в `sys.path`).

## blender_run.py
| Функция | Что делает |
| --- | --- |
| `find_blender(explicit)` | `--blender`, `BLENDER`, PATH, `Program Files\Blender Foundation\Blender*` (новейшая по номеру), macOS |
| `command(blender, script, args)` | `-b --factory-startup --python-exit-code 1 --python-expr "<sys.path + stderr utf-8>" --python script -- args` |
| `parse(argv)` | свои ключи (`--timeout`, `--blender`, `--verbose`) только до имени скрипта, остальное — скрипту |
| `run(...)`, `main` | запуск, отсев шума `NOISE`; коды: Blender, 2 — нет Blender/скрипта, 124 — таймаут |

## blender_kit.py (внутри Blender)
| Элемент | Что делает |
| --- | --- |
| `KitError`, `log`, `args` | ошибка набора; печать с префиксом `BK`; аргументы после `--` |
| `reset`, `load`, `_import`, `save` | чистая сцена; STL/OBJ/PLY/GLB одним объектом в мировых координатах; STL только объекта + `stats` |
| `verts`, `in_box`, `bounds`, `volume`, `count_islands`, `stats` | вершины numpy (`foreach_get`), габарит в коробке, объём bmesh, куски обходом рёбер, сводка |
| `_finish`, `prism`, `box`, `sphere`, `cylinder`, `tube`, `_catmull` | тела-резаки через bmesh с `matrix=`, нормали пересчитаны, объём ≤ 0 → ошибка; трубка — кривая с bevel по Катмулл-Рому, радиус по точкам, `remove_doubles` |
| `copy`, `mirror`, `remove` | копия; зеркало по плоскости с разворотом граней; удаление с сеткой |
| `_apply`, `boolean`, `cut`, `add` | модификатор через `new_from_object` (без bpy.ops); объём до/после, пусто / не в ту сторону / без изменений → `KitError` (`allow_noop`) |
| `shrink`, `smooth`, `remesh`, `decimate` | ужатие вдоль оси к центру/краю; `smooth_laplacian_vert` по коробке с закреплённым дном; VOXEL remesh; decimate |
| `eye`, `eyes` | яблоко + веко-колпачок (шар ∩ наклонная коробка) + зрачок-ямка по взгляду; пара со сведением к носу |
| `_setup_render`, `_render_tile`, `snap` | Workbench MATCAP + cavity + контур, ортокамера, кадры во временной папке, лист PNG; прочие объекты скрыты |

## sections.py
`section_loops(mesh, axis, at)` (trimesh `section` → петли в осях картинки) → `extents` → `draw` (ячейки по 3 в
ряд, ≤ 1568 px, сетка на кратных `step`, каждая 5-я темнее) → `main` (печать или `--json`, коды 0 / 2).

## head_graft.py
| Функция | Что делает |
| --- | --- |
| `to_m`, `to_t` | trimesh ↔ manifold3d |
| `in_box`, `rot_z` | точки в коробке, поворот вокруг Z (4×4) |
| `similarity(src, dst)` | подобие по Умеяме (масштаб, поворот, сдвиг) |
| `icp(src, dst, T0, keep)` | ICP с масштабом и отбрасыванием дальних пар (квантиль `keep`) |
| `main` | срез плеч `--head-zmin`, перебор `--turns`, лучший по ошибке, поправка `--shift`; тело − коробка + голова ∩ (коробка + `--overlap` вниз) |

## thicken_thin.py
| Функция | Что делает |
| --- | --- |
| `ball(r)` | шар-ядро в вокселях |
| `thin_mask(vol, r_open)` | тонкое = объём минус открытие шаром, без шума (< 30 вокселей) |
| `thicken(mesh, pitch, min_mm, sigma)` | объём ∪ раздутое тонкое → гаусс → marching cubes → самый большой кусок |

## threejs_to_stl.mjs
`parseArgs` → `pickFactory` (default или `create*`) → `collectTriangles` (мировые координаты, InstancedMesh) →
`normalize` (Y-вверх → Z, масштаб `--height-mm`, на стол, по центру) → `writeBinaryStl`.

## Тесты (`tests/`)
| Файл | Тестов | Что проверяет |
| --- | --- | --- |
| `test_check_fit.py` | 13 | куб двоичный/текст, угол, высота, дыра, вывернутые нормали, опора, мусор, JSON, переменные, стол с пустым углом |
| `test_slice_check.py` | 10 | цепочка inherits, свои пресеты важнее, подсказки, зацикливание, замены, граммы, разбор, нет слайсера, **настоящая нарезка** (если есть Bambu Studio) |
| `test_plate_layout.py` | 6 | один стол с зазором, два стола, свободный угол, «не влезает», диагональ `--step 15`, ошибки ввода |
| `test_render_ref.py` | 11 | z-buffer прячет дальнюю деталь, разнос, PNG, spec, нет файла, крышка в сборку (`rotate`/`move`), поворот вокруг центра; пропорции куба/цилиндра/асимметрии, смешанный winding без дыр, общий масштаб панелей |
| `test_compare_ref.py` | 4 | одинаковая форма → разница ≈ 0; модель 1 : 1 против фото 0,8 : 1; тёмный предмет со стрелкой и вырезом; `--ref-clean` |
| `test_compare_ref_overlay.py` | 18 | оси вида, STL с окном, вырезы, точки, подгонка, трещина у края, наклон по точкам, скруглённый угол, обводка, несимметричное фото, ракурс; пропорции контрольной геометрии |
| `test_ref_zoom.py` | 9 | рамка, обрезка, сетка на кратных координатах, обводка (открытая/замкнутая), файлы, код 2 |
| `test_sdf_kit.py` | 21 | плавное слияние, кусок отдельно, край поля, surface_y над щелью, гравировка, помпон, лапа, пустота от выреза, carved, лента сплющена по нормали, клубок с бороздами ≥ 1 мм, узел бугристый, борозда без пустоты |
| `test_mesh_graft.py` | 7 | подобие по 2 точкам, Y по масштабу и в центре, `grow`, поле сферы ±0,2 мм, усиление углубляет ложбину и не трогает плоскость, smooth_max, знак маски |
| `test_image_to_mesh.py` | 5 | `up_axis` по расширению, GLB Y-вверх → Z и масштаб, STL Z-вверх с подставкой, нет файла / два источника, плоская сетка |
| `test_bd_kit.py` | 15 | суперэллипс (эллипс, площадь, n=10, taper, ошибки), сечение, цилиндр и конус по объёму, строгий рост z, тело по видам, выпуклость, ruled, виды без перекрытия |
| `test_sand3d_examples.py` | 6 | пути датасетов, порядок выдачи, f_score/категория/любое слово, слова только параметрами, файлы и картинка, коды main |
| `test_threejs_to_stl.py` | 1 | Y-вверх → Z, масштаб, замкнутость (если есть node и npm-пакеты) |
| `test_views_sheet.py` | 7 | грань к камере синяя в нормалях, вырезка коробкой, пустая коробка, два ряда + референс, CLI; пропорции и общий масштаб ракурсов, смешанный winding без дыр |
| `test_thicken_thin.py` | 3 | пластина 0,5 мм → ≥ 1 мм, тело ~10 мм не меняется; толстое без тонких вокселей; CLI |
| `test_head_graft.py` | 3 | подобие по точкам, ICP находит масштаб 0,6 и сдвиг, пересадка — один цельный кусок на месте |
| `test_blender_views.py` | 1 | лист из Blender 2 вида, шар не фон (пропуск без Blender) |
| `test_blender_kit.py` | 9 | ключи blender_run, строка запуска, нет скрипта → 2, ошибка скрипта ≠ 0 и русский текст цел; один запуск Blender: призма любого обхода режет, промах → KitError, глаз/трубка/зеркало/shrink, smooth не трогает дно, итог — один замкнутый кусок, снимок 192×96; blender_views с относительным путём и без временных кадров |
| `test_sharp_frames.py` | 8 | миниатюра, из почти одинаковых — более резкий и по времени, резкость 0 не берётся, синтетическое видео «круг слева/справа» → 2 ракурса без `sharp_*`, ровно одно из `--video`/`--url` и `--step 0` → 2, yt-dlp/uvx, путь из последней строки, хвост stderr и таймаут |
| `test_sections.py` | 8 | куб и шар (пределы), пусто → empty, PNG ≤ 1568 и перенос рядов, ось/файл → 2, JSON |

Запуск (Windows, из корня репозитория):
```bash
uv run --offline --no-project --python 3.13 --with-requirements 3d-print-bambu/scripts/requirements.txt --with pytest --with rtree --with build123d --with duckdb python -m pytest tests 3d-print-bambu/scripts/test_skill_health.py --basetemp=<папка во временных>
```
Без `build123d` / `duckdb` их тесты пропускаются (importorskip).

## Импорт, замеры, нарезка и референсы

- `3d-print-bambu/scripts/format_preflight.py` - единицы, состав и ограничения STL, GLB/glTF, 3MF и STEP до обработки. Штатные маршруты импорта используют его из `image_to_mesh.py` и Codex `prepare_for_print.py`.
- `codex-overlay/3d-modeling/scripts/spec_check.py --before <parts-before.json>` - две версии STL против одного задания, дельты, выход за допуски и явно неполные замеры.
- `3d-print-bambu/scripts/slice_check.py --keep <папка>` и `print_settings.py slice/thin-wall` - `process_profile.json` с профилем, версией Studio, хэшами и отдельно указанным физическим оборудованием.
- `3d-print-bambu/scripts/reference_coverage.py <coverage.json> --out <папка>` - разметка ракурсов на PNG и список деталей без открытого вида.
- [Проверка выбора раздела](skill-routing.md) - 12 вымышленных запросов и локальная оценка ответов Codex и Kimi Code.

## Диагностика G-code и физические замеры

- `3d-print-bambu/scripts/gcode_lens.py` - анализ готового G-code до конца файла по закреплённому профилю предпросмотра Bambu Studio. Режимы движения, температурные команды, роли и частичный статус.
- `3d-print-bambu/scripts/print_experiment.py` - план и запись физического замера, связанные с моделью, G-code и паспортом нарезки по SHA-256. Отчёт учитывает допуск и неопределённость.
- [Сводная проверка выпуска](release-evidence.md) объединяет тесты репозитория, выпуск Codex и сквозные проверки обеих установок.

## Диагностика и аудит

`3d-print-bambu/scripts/skill_health.py` - один переносимый вход во все установки:

```bash
python -X utf8 3d-print-bambu/scripts/skill_health.py doctor --json
python -X utf8 3d-print-bambu/scripts/skill_health.py audit --json
python -X utf8 3d-print-bambu/scripts/skill_health.py test --figkit --json
python -X utf8 -m unittest discover -s 3d-print-bambu/scripts -p test_skill_health.py -v
```

`doctor` и `audit` read-only; `test` создаёт временные файлы. Audit проверяет карту
`memory/ClaudeMemory/Проекты/3D-моделирование/3D-навык - карта для всех агентов.md`, компактные стартовые
инструкции, SKILL/START/task-packs, вики-ссылки, индекс рецептов, копии, общий runner/shim и cache-aware
маркеры. Различия копий не синхронизируются автоматически. Для Codex общий suite идёт через figkit venv,
MCP/Blender - через printable venv; BASE использует offline uv. `scripts/efficiency.py measure/record/summary`
даёт локальные измерения и privacy-safe telemetry без prompts, commands, env и содержимого файлов.

## Референсы: геометрический аудит 28.11.2026

- Контрольные объекты: куб 120×40×80, цилиндр R30×H90, асимметричная деталь и куб с половиной
  перевёрнутых граней. Артефакты до/после: `C:/Users/user/Documents/3D/reference-geometry-audit`.
- Ортографическая математика `Camera` и `compare_ref.stl_raster` сохраняет пропорции: максимальная
  относительная погрешность растра 0,32 %. Исправлены не оси, а конвейер: culling создавал белые дыры,
  независимый auto-fit менял масштаб панелей сборки и ракурсов листа.
- `render_ref` и `views_sheet` теперь рисуют все грани через z-buffer, разворачивают нормаль к камере
  только для цвета и используют один `span`. IoU перевёрнутого куба с корректным: 0,79 → 1,00.
- Целевой reference suite — 37 passed отдельно против исходника и установленного общего BASE.
  Полные наборы: исходник — 183 passed + 5 subtests и 57 figkit; Kimi — 166 passed и 57 figkit;
  Codex — 147 общих + 10 MCP/Blender + 57 figkit. У общего BASE нет собственного `tests/`,
  поэтому его рендеры проверены целевым suite, а полный suite — на идентичных исходниках.
  Codex использует общий BASE по физическому пути `C:/Users/user/.claude/skills/3d-print-bambu`,
  поэтому отдельной копии рендеров для синхронизации нет. GPT Work отдельной локальной копии не имеет:
  он читает общий vault и карту, а локальное исполнение передаёт Kimi/Codex. Claude исключён из
  актуального списка агентов; каталог `.claude` сохранён как расположение общей библиотеки.
  `skill_health.py audit`: doctors, карта, вики-ссылки, копии health-скрипта и runner OK; FAIL только
  из-за ранее накопленного recipe index (367/2442 против текущих 393/2683). Индекс не пересобирался;
  12 различий копий и 54 частично отсутствующих файла остаются ожидаемым предупреждением.

## P1: экономичность повторной работы

- Stable prefix: системные правила → capability manifest → общие schemas → `3D-контекст.md` → START/core → профиль проекта и CONTEXT. Dynamic tail: task spec → выбранные snippets → свежие compact results. Полные результаты сохраняются на диске; checkpoint на границе этапа содержит входы, outputs, проверки, ошибку и следующую команду.
- Codex `find_recipe.py`: бюджет по JSON артефактам, top-k, snippets с диапазонами строк, дедупликация, приоритет проекта/недавних/проверенных рецептов, incremental index по mtime/size + SHA-256. Индекс P1: 367 файлов / 2440 записей.
- Общий `C:/Users/user/.local/bin/run_stage.py` обслуживает Codex и Kimi. Semantic key включает dependency/runtime manifest и outputs зависимостей; `timeout_seconds` operational. `depends_on` даёт топологический порядок и обнаружение циклов. На момент P1 cross-process lock одного stage отсутствовал; текущее состояние - в P2 ниже.
- Startup P1: Claude 18 055, Kimi 16 546, Codex 17 334 `tokens_est`; к P0 +463/+559/+500. Проверки: BASE 173 + 5 subtests, Kimi 160, Codex 133 + 10 + 57 OK.

Проверка P0 27.11.2026: канонический BASE - 172 passed + 5 subtests за 55,42 с; Codex - 120 общих,
10 MCP/Blender и 57 figkit OK; Kimi - 160 passed за 81,97 с. Предупреждения только DeprecationWarning
NumPy/skimage. Обязательный startup: Claude 17 592, Kimi 15 987, Codex 16 834 `tokens_est`; один pack добавляет
1 014-1 398. Против прежних оценок Kimi -64,31 %, Codex -41,08 %. Состав и числа -

## P2: стабилизация runner и диагностики

- `run_stage.py` блокирует один stage через `.lock`, проверяет весь граф до запуска и принимает только
  прямую или транзитивную зависимость потребителя от производителя output. Повторные outputs и коллизии
  с JSON/state/log/lock/outputs-транзакцией отклоняются.
- `.outputs` хранит резервные копии и manifest. Ошибка команды, validator или входов восстанавливает
  прежние outputs и удаляет новые частичные файлы; после жёсткого прерывания откат выполняется при
  следующем запуске. Успешные outputs публикуются атомарной заменой без проверки timestamp на Windows.
- Служебные ошибки `CalledProcessError` и timeout не содержат argv/env. `skill_health.py audit` остаётся
  read-only, включая импорт `find_recipe.py`; timeout/malformed JSON doctor нормализуются, а обязательные
  пути проверяются как файлы. Регрессии: 19 stage-тестов и 17 health-тестов.

## Константы, которые стоит знать
| Где | Константа | Значение | Почему |
| --- | --- | --- | --- |
| check_fit | `EDGE_MARGIN` | 2 мм | кайма в 1–2 линии |
| check_fit | `TALL_RATIO`, `MIN_BASE_SHARE`, `MIN_BASE_MM2` | 3, 10 %, 25 мм² | высокая деталь на малом пятне отрывается |
| plate_layout | `RES`, `EDGE_MARGIN` | 0,5 мм, 3 мм | точность растра; итог перепроверяется геометрией |
| slice_check | `SLICE_TIMEOUT_S` | 900 с | крупный стол режется 1–2 мин |
| render_ref | `EXPLODE_SHARE` | 0,35 | шаг разноса от габарита |
| sdf_kit | шаг `Field` | 0,25 мм | бороздка от 0,6 мм видна и печатается соплом 0,4 |
| sdf_kit | `cut_groove` ступени | 0 / 1,1 / 2,2 мм | борозда всегда выходит на поверхность |
| mesh_graft | `sharpen` σ, amount, fine | 0,9 мм, 3,0, 0,3 мм | рельеф ×4 в полосе прядей, шум не растёт |
| mesh_graft | ужатие `grow` (в проекте) | 1,0 мм | Hunyuan3D раздувает контур на 1–1,5 мм |
| views_sheet, blender_views | `MAX_SIDE` | 1568 px | при передаче большой лист может быть уменьшен |
| thicken_thin | `PITCH_MM`, `MIN_MM`, `SIGMA_VOX` | 0,15 мм, 1,2 мм, 0,8 | мельче слоя 0,2; две линии сопла 0,4 с запасом; ступеньки вокселей |
| head_graft | `--overlap`, `--keep` | 3 мм, 0,8 | шея головы заходит в шею тела; 20 % дальних пар — выбросы (плечи, грива) |
| blender_run | `TIMEOUT_S` | 600 с | правка фигурки — секунды, remesh 0,1 мм — до минуты |
| blender_kit | порог «объём не изменился» | max(0,001 мм³, 1e-6·V) | зрачок-ямка 0,5 мм ≈ 0,6 мм³ — уже заметно |
| blender_kit | `eye`: lid, lid_cut, lid_tilt, зрачок | 0,35 мм, 0,25·R, 0,35 рад, 0,36·R | Юлий v4: тяжёлые верхние веки, взгляд вперёд-вниз |
