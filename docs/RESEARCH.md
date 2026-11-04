# Исследование: как улучшить навык 3D-печати (2026-11-04)

Цель — меньше переделок и меньше токенов Claude на каждую модель: всё повторяемое — в скрипты, Claude только
решает и проверяет. Ниже — что нашлось, что взято, что отложено.

## 1. Аналоги
| Проект | Что умеет | Вывод для нас |
| --- | --- | --- |
| [text-to-cad](https://github.com/earthtojake/text-to-cad) (наша база) | навыки cad, dfam-check, gcode, bambu-labs; build123d → STEP/STL | оставить базой, не править (обновления не ломают) |
| [build123d-mcp](https://github.com/pzfreo/build123d-mcp), [PyPI](https://pypi.org/project/build123d-mcp/0.3.80/) | постоянная CAD-сессия, `validate()`, `last_error`, рендер, проверка печатаемости | «строить по одному элементу и проверять» — уже в cad; MCP-сервер не нужен (лишние ~описания инструментов в контексте) |
| [build123d-claude-plugin](https://github.com/fingerskier/build123d-claude-plugin) | 7 MCP-инструментов, рендер, экспорт, песочница | то же; песочница без сети — идея на будущее |
| [cad-skill (CadQuery)](https://github.com/flowful-ai/cad-skill) | запуск с JSON-ошибками, 6 видов превью, `--strict` на незамкнутую сетку, Gridfinity, STL→3MF | наш check_fit делает то же; Gridfinity — при заказах органайзеров |
| [openscad_claude_skill](https://github.com/andreahaku/openscad_claude_skill) | OpenSCAD, SKILL.md ~760 строк | наоборот — держать SKILL.md коротким |
| [openscad-mcp-server](https://pypi.org/project/openscad-mcp-server/), [mcp-openscad-render-loop](https://mcp.so/servers/mcp-openscad-render-loop) | рендер с 8 сторон, метрики STL | подтверждает: картинка + метрики — основной цикл проверки |
| [bambu-slicer skill](https://skillselion.com/skills/aojdevstudio/agentic-utilities/bambu-slicer), [bambu-studio-mcp](https://glama.ai/mcp/servers/BananaRama123/bambu-studio-mcp/tree), [orca-mcp](https://pypi.org/project/orca-mcp/) | нарезка CLI, вес/время из 3MF | **взято**: slice_check.py (без MCP-сервера) |
| [3DP MCP](https://mcpmarket.com/server/3dp), [MCP 3D Printer Server](https://glama.ai/mcp/servers/DMontgomery40/mcp-3D-printer-server) | генераторы, упаковка стола, управление принтером | упаковку сделали свою (plate_layout); управление принтером — в Bambu Monitor |
| [Zoo Text-to-CAD](https://3dprint.com/306632/zoo-aims-to-disrupt-manufacturing-with-text-to-cad-and-other-hardware-design-tools/), [обзор API](https://www.getleo.ai/blog/best-text-to-cad-api-tools) | облачный text-to-CAD, 40 бесплатных вызовов | платно, хуже управляется размерами; не берём |
| [Meshy / TRELLIS 2 / Hunyuan3D](https://www.meshy.ai/zh/compare/meshy-vs-trellis-2), [обзор 2026](https://www.scriptbyai.com/best-free-ai-image-to-3d-generators/) | картинка → сетка | для органики альтернатива img2threejs, но сетки надо чинить; ключей нет — отложено |

## 2. Исследования
- [CADCodeVerify, ICLR 2025](https://arxiv.org/abs/2410.05340v1): модель задаёт себе вопросы-проверки по рендеру и
  исправляет код; меньше ошибок геометрии и больше компилирующихся программ. **Взято** в SKILL.md (самопроверка
  3–5 вопросами по снимку).
- [sparrow / jagua-rs](https://github.com/JeroenGar/sparrow/wiki), [статья](https://arxiv.org/abs/2509.13329v1),
  [spyrrow](https://awesome.ecosyste.ms/projects/github.com%2Fpauldl-rs%2Fspyrrow): лучшая укладка 2D, но решает
  «полосу», а не «столы с запретным углом и центровкой»; [nest2D/libnest2d](https://pypi.org/project/nest2d) — GPL.
  Свой растровый укладчик (идея из S18 Panel) проще и проверяет центровку — **взято** (plate_layout.py).
- [Tweaker-3](https://kandi.openweaver.com/python/ChristophSchranz/Tweaker-3), [автоориентация Bambu](https://wiki.bambulab.com/en/software/bambu-studio/auto-orientation),
  [OrcaSlicer](https://www.orcaslicer.com/wiki/print_prepare/prepare_auto_orient): ориентацию уже даёт
  `dfam_tool.py orientations` и `slice_check --orient`; Tweaker не обновлялся 3 года — не берём.

## 3. Документация и практика печати
- [Bambu Studio CLI](https://github.com/bambulab/BambuStudio/wiki/Command-Line-Usage) (+ [форк с подробностями](https://github.com/mpaperno/BambuStudio/wiki/Command-Line-Usage)),
  [формат 3MF/slice_info](https://printago.io/blog/3mf-file-format), [ошибка CLI с пресетами](https://forum.bambulab.com/t/cli-cannot-apply-external-presets/197842),
  [OrcaSlicer CLI](https://printago.io/blog/orca-slicer-cli-reference): проверено у нас — Bambu Studio 02.08 режет
  без окна за 1–2 с, пресеты надо разворачивать самим.
- [Запретная зона стола](https://makerworld.com/en/models/481855), [ошибка очистки зоны](https://forum.bambulab.com/t/cant-clear-bed-exclude-area-input-is-disabled/157144).
- Допуски: [Sovol](https://www.sovol3d.com/blogs/news/fdm-3d-printing-tolerances-clearances-how-to-design-parts-that-fit),
  [таблица посадок](https://3dprintcalcs.pages.dev/reference/common-tolerances), [печать «в сборе» 2026](https://blog.uavmodel.com/?p=4008),
  [QIDI про сборки](https://qidi3d.com/blogs/news/how-to-3d-print-interlocking-parts-and-assemblies) → reference/design-rules.md.
- «Слоновья нога»: [3Dnatives](https://www.3dnatives.com/en/how-to-avoid-the-elephant-foot-effect-in-fdm-3d-printing-2607234/),
  [Tom's Hardware](https://tomshardware.com/3d-printing/how-to-fix-elephant-foot-issues-in-3d-prints) — фаска 1–3 слоя, не дублировать с компенсацией слайсера.
- PETG: [форум Bambu о короблении](https://forum.bambulab.com/t/petg-warping-on-a-new-p1s/85455), [адгезия](https://www.wevolver.com/article/tips-to-improve-petg-bed-adhesion).
- Ремонт сеток: [Manifold/trimesh/pymeshfix](https://pypi.org/project/watertight/) — лёгкий ремонт → manifold3d → pymeshfix (GPL).
- Крепёж: [bd_warehouse fastener](https://bd-warehouse.readthedocs.io/en/stable/fastener.html) — проверено с cadgen 0.7.26.
- Мультицвет 3MF: [ModelRift](https://modelrift.com/blog/multicolor-3mf-export/), [форум Shapr3D](https://discourse.shapr3d.com/t/exporting-model-with-multiple-colours-for-bambu-lab-p1s-with-multicolour-ams/35365) —
  пользователь берёт только STL, поэтому оставлено «STL на цвет».
- Навыки: [Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices),
  [прогрессивное раскрытие](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure),
  [типичные ошибки навыков](https://smcleod.net/2026/07/writing-and-reviewing-agent-skills-common-pitfalls/) — SKILL.md < 500 строк,
  справки на один уровень, детерминированное — скриптами, раздел «подводные камни».

## 4. Что изменено (итог)
| Было | Стало | Выигрыш |
| --- | --- | --- |
| масса «≤ N г при 100 %» | `slice_check.py`: время, граммы, поддержки, «висящие» места из Bambu Studio | цифры для клиента и цены; ошибки печати видны до печати |
| раскладка — новый скрипт на каждый проект (S18: 126 строк; кухня — координаты вручную) | `plate_layout.py`, 1 команда | кухня: 2 стола вместо 3; минуты вместо десятков тысяч токенов |
| референс сборки — свой скрипт в каждом проекте | `render_ref.py` | одна команда |
| check_fit бракует столы с пустым углом | точная проверка треугольников; опора, вывернутые нормали | меньше ложных тревог, ловит отрыв высокой детали |
| SKILL.md с подводными камнями внутри, установленная копия устарела | короткий SKILL.md + `reference/`, установка из репозитория | меньше токенов на каждый вызов навыка |
| тестов нет | 35 тестов pytest (в т.ч. настоящая нарезка и Three.js → STL) | изменения не ломают проверки |

## 5. Отложено
- Картинка → сетка через Meshy/TRELLIS (нужны ключи/GPU).
- 3MF с цветами по слотам AMS (пользователю не нужен 3MF).
- Укладка по высоте / «последовательная печать».
