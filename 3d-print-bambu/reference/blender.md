# Blender без окна: правка фигурок (10.11.2026)

Нейросеть image-to-3D даёт форму, но мелкие черты лица выходят кашей. Их надёжнее доделать в Blender точными
телами: глаза, веки, зрачки, рот, зубы, брови, пряди. Так сделаны Юлий v3 (улыбка) и v4 (глаза), после чего
фигурки стали узнаваемы. Blender 5.2 LTS стоит в `C:\Program Files\Blender Foundation\Blender 5.2\`.

## Порядок

Подготовь `$baseRoot` и `$meshRun` по [общим правилам](../task-packs/core.md). Запускай из папки модели.

1. Измерь координаты по сечениям. Например, для головы на высоте 86–90 мм:

   ```powershell
   uv @meshRun python -X utf8 "$baseRoot/scripts/sections.py" 'STL/part.stl' --axis z --at 86,88,90 --out 'tmp/sections.png'
   ```

   На листе есть сетка в мм и границы контуров. Сделай также сечение по `--axis x` через нужную область. Для крупного плана передай `--box` скрипту `blender_views.py`.
2. Подготовь `src/edit_blender.py` с вызовами `blender_kit` по образцу ниже. Размеры задай в начале с указанием, откуда взяты значения.
3. Запусти обработку и сделай лист видов. Blender ищется автоматически. Если установлен в другом месте, передай `--blender` перед путём скрипта.

   ```powershell
   python -X utf8 "$baseRoot/scripts/blender_run.py" 'src/edit_blender.py' 'STL/part.stl' 'STL/edited.stl'
   python -X utf8 "$baseRoot/scripts/blender_run.py" "$baseRoot/scripts/blender_views.py" 'STL/edited.stl' 'tmp/blender-views.png' --azims=-90,0,90,180
   ```

4. Проверь код запуска, изменения объёма и сохранённый STL. Сверь форму по PNG и прогони `check_fit.py`, для модели по фото также `compare_ref.py` и `detail_sheet.py`.

## Образец (глаза Юлия v4 — 8 строк вместо 81)

```python
import blender_kit as bk

src, out = bk.args()[:2]
body = bk.load(src)
# центр между глазами и лоб — по сечениям tmp/сеч_z.png (голова на z 88: x 17,2…24,2; лоб y ≈ −5)
bk.eyes(body, mid=(20.7, -4.6, 88.6), spread=2.05, r=2.2, look=(0, -1, -0.2), lid=0.35, pupil_r=0.8)
bk.snap(out + '.png', [body], azims=(-90, -60), box=(14, 28, -12, 2, 82, 95))
bk.save(body, out)
```

## Шпаргалка `blender_kit`

| Что | Функция |
| --- | --- |
| файл ↔ объект | `load(path)` (STL/OBJ/PLY/GLB, несколько сеток GLB сливаются), `save(ob, path)` → грани, габарит, объём, открытые рёбра, число кусков |
| мерить | `bounds(ob, box)` — габарит вершин в коробке, `volume(ob)`, `stats(ob)`, `verts(ob)` |
| тела-резаки | `prism(name, pts, axis, span)` — профиль 2D, вытянутый по оси (рот-полумесяц сквозь морду); `box`, `sphere`, `cylinder` (и конус), `tube(name, pts, r)` — трубка по точкам, r можно списком (прядь к кончику тоньше, бровь, валик века, борозда) |
| копии | `copy`, `mirror(ob, 'x', at)` — вторая бровь/прядь; `remove` |
| булевы | `cut(body, *резаки)`, `add(body, *тела)`, `boolean(a, b, 'intersect')` — по одному, с проверкой объёма; `allow_noop=True`, если «не задел» ожидаемо |
| форма | `shrink(ob, 'x', мм, keep='centre'\|'min'\|'max')` — утопить зубы за губы; `smooth(ob, box=…, pin_below_z=…)` — сгладить кусок, дно подставки на месте; `remesh(ob, 0.1)` + `decimate(ob, 0.3)` — слить касания в один замкнутый кусок |
| черты лица | `eye(body, centre, r, look, lid, lid_cut, lid_tilt, pupil_r, pupil_depth)`, `eyes(body, mid, spread, r, …)` |
| проверка | `snap(png, [ob], azims, elev, size, box)` — глина-matcap + затенение впадин, только эти объекты |

Морда смотрит к −Y, верх +Z (как после `image_to_mesh.py`). Ошибки набора — `bk.KitError` с причиной по-русски.

## Почему без Blender MCP (решение 10.11.2026)

Проверено на Юлии: Blender без окна делает всё, ради чего ставят MCP, и не хуже.

| | Без окна (`blender_run` + `blender_kit`) | Blender MCP (ahujasid) |
| --- | --- | --- |
| скорость шага | старт 1,5 с, STL 333 тыс. граней — 0,07 с | без перезапуска, выигрыш ~2 с на шаг |
| посмотреть результат | `bk.snap` — matcap + cavity, крупно по коробке | `look` — снимок вьюпорта |
| повторяемость | скрипт в `src/` проекта: перезапуск с новыми числами, история в git | команды в живой сцене, состояние теряется |
| ошибки | код выхода, проверка объёма каждой булевой | тихие промахи булевых так же возможны |
| контекст Claude | ничего на каждом ходу | описания инструментов MCP в каждом запросе |
| безопасность | только свои скрипты | сокет без пароля исполняет любой Python; сторонний пакет `uvx` |

MCP имеет смысл, только если пользователь сам лепит в окне Blender и хочет, чтобы Claude видел сцену и
продолжал с того же места. Тогда ставить с его согласия: `claude mcp add blender uvx mcp-for-blender`, аддон,
кнопка Start MCP Server, `BLENDER_MCP_SAFE_MODE=1`, сохранить файл перед вызовом.

## Ловушки (подробно — `pitfalls.md`, «Blender без окна»)

- Без `--python-exit-code 1` Blender при исключении в скрипте возвращает 0 — `blender_run.py` ставит флаг сам.
- Относительный путь Blender пишет от корня диска (`C:\лист.png`) — набор делает пути абсолютными.
- stderr Blender в Windows — cp1251: русский текст исключения приходил кракозябрами; `blender_run` переводит в UTF-8.
- Булевы: резаки по одному; объём резака > 0; Displace по нормалям выворачивает тонкое (лучше `shrink`).
