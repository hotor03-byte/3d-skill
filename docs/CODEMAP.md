# Карта кода навыка 3d-print-bambu

Обновлено: 2026-11-04. Навык — обвязка над `cad` (text-to-cad) и `img2threejs`: маршрут, принтер пользователя,
проверки скриптами, отдача STL. Чужие навыки не правятся.

## Как навыки работают в паре

```
запрос «сделай/проверь/разложи модель»
        │
        ▼
3d-print-bambu/SKILL.md ── маршрут ──► cad (build123d → STEP/STL)          ── механика, размеры, чертёж
        │                         └──► img2threejs (Three.js) ─► threejs_to_stl.mjs ── органика по картинке
        ▼
STL ─► check_fit.py ─► (снимок cadgen + самопроверка) ─► dfam-check ─► slice_check.py (Bambu Studio CLI)
        │
        ├─► plate_layout.py ─► STL по столам + план PNG + JSON
        ├─► render_ref.py   ─► PNG «В сборе / Разнесено»
        └─► compare_ref.py  ─► лист «фото | модель» + ширина силуэта по уровням (модель по фото)
        ▼
отдача STL + цифры (время, граммы, ₽) + запись в Obsidian
```

## Файлы

| Файл | Строк | Зависимости | Назначение |
| --- | --- | --- | --- |
| `3d-print-bambu/SKILL.md` | ~100 | — | порядок работы (чек-лист), маршрут, команды, отдача |
| `3d-print-bambu/reference/design-rules.md` | ~50 | — | стенки, нависания, зазоры PETG, текст, AMS, резка |
| `3d-print-bambu/reference/pitfalls.md` | ~45 | — | ошибки cadgen, CLI Bambu Studio, раскладки, рендера |
| `scripts/check_fit.py` | 254 | только stdlib | стол, угол, замкнутость, опора, масса при 100 % |
| `scripts/slice_check.py` | 295 | stdlib + Bambu Studio | нарезка без окна: время, граммы, поддержки, предупреждения |
| `scripts/plate_layout.py` | 350 | numpy, scipy, shapely, trimesh, pillow | укладка STL по столам |
| `scripts/render_ref.py` | 242 | numpy, trimesh, matplotlib | референс сборки (z-buffer) |
| `scripts/compare_ref.py` | ~170 | numpy, scipy, pillow | сравнение с фото: силуэт, ширина по уровням, лист |
| `examples/shell_from_photo.py` | ~400 | numpy, scipy, shapely, trimesh, manifold3d | образец оболочки по фото (маска) |
| `scripts/threejs_to_stl.mjs` | 135 | node, three, tsx | фабрика img2threejs → STL |
| `scripts/requirements.txt` | 6 | — | пакеты для `uv run --with-requirements` |
| `package.json` | — | — | three, tsx для threejs_to_stl |
| `tests/` | — | pytest | 38 тестов, см. ниже |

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
| `_raster_triangle`, `render`, `_outline` | z-buffer, плоский свет, контур по скачку глубины |
| `auto_explode(meshes, factor)` | ступени вверх по высоте + разнос в стороны от центра |
| `load_views`, `sheet`, `from_spec`, `main` | два вида на листе, подписи на «Разнесено», JSON-описание сборки |

## compare_ref.py
| Элемент | Что делает |
| --- | --- |
| `silhouette(img, tol, mode)` | маска предмета: auto — отличие от цвета рамки, dark/light — порог яркости; размыкание убирает стрелки размеров, самая большая область, дыры закрыты |
| `profile(m)` | отношение ширина/высота, ширина и центр силуэта на уровнях 10…90 % высоты |
| `panel`, `main` | кадр с красным контуром и синей сеткой; лист «фото \| модели»; `diff_width` и `diff_aspect` к фото; `--json` |

## threejs_to_stl.mjs
`parseArgs` → `pickFactory` (default или `create*`) → `collectTriangles` (мировые координаты, InstancedMesh) →
`normalize` (Y-вверх → Z, масштаб `--height-mm`, на стол, по центру) → `writeBinaryStl`.

## Тесты (`tests/`)
| Файл | Тестов | Что проверяет |
| --- | --- | --- |
| `test_check_fit.py` | 13 | куб двоичный/текст, угол, высота, дыра, вывернутые нормали, опора, мусор, JSON, переменные, стол с пустым углом |
| `test_slice_check.py` | 10 | цепочка inherits, свои пресеты важнее, подсказки, зацикливание, замены, граммы, разбор, нет слайсера, **настоящая нарезка** (если есть Bambu Studio) |
| `test_plate_layout.py` | 6 | один стол с зазором, два стола, свободный угол, «не влезает», диагональ `--step 15`, ошибки ввода |
| `test_render_ref.py` | 5 | z-buffer прячет дальнюю деталь, разнос, PNG, spec, нет файла |
| `test_compare_ref.py` | 3 | одинаковая форма → разница ≈ 0; модель 1 : 1 против фото 0,8 : 1 → замечена; тёмный предмет со стрелкой и вырезом |
| `test_threejs_to_stl.py` | 1 | Y-вверх → Z, масштаб, замкнутость (если есть node и npm-пакеты) |

Запуск (Windows, из корня репозитория):
```bash
uv run --no-project --python 3.13 --with-requirements 3d-print-bambu/scripts/requirements.txt --with pytest python -m pytest --basetemp=.pytest_tmp
```

## Константы, которые стоит знать
| Где | Константа | Значение | Почему |
| --- | --- | --- | --- |
| check_fit | `EDGE_MARGIN` | 2 мм | кайма в 1–2 линии |
| check_fit | `TALL_RATIO`, `MIN_BASE_SHARE`, `MIN_BASE_MM2` | 3, 10 %, 25 мм² | высокая деталь на малом пятне отрывается |
| plate_layout | `RES`, `EDGE_MARGIN` | 0,5 мм, 3 мм | точность растра; итог перепроверяется геометрией |
| slice_check | `SLICE_TIMEOUT_S` | 900 с | крупный стол режется 1–2 мин |
| render_ref | `EXPLODE_SHARE` | 0,35 | шаг разноса от габарита |
