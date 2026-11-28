# Как Claude лучше видеть референс и модель (исследование 10.11.2026)

Главная причина ошибок «на глаз» одна и та же у Claude и у нейросети image-to-3D: картинка ужимается до
фиксированного размера, и мелкая деталь (лицо, глаз, зуб, прядь) получает десятки пикселей. Лечится не
«внимательнее смотреть», а подготовкой картинки и измерением скриптом.

## Правила

1. **Размер, который реально доходит до модели.** Длинная сторона больше 1568 px (у новых моделей 2576 px)
   или больше ~1,15 Мп ужимается до отправки [1][2]. Лист из 5 видов шириной 2300 px превращается в
   1568 px, и лицо на нём — 20–30 px. Поэтому: общий лист — для позы и пропорций; для деталей — отдельные
   вырезки 600–1200 px.
2. **Вырезать и увеличивать то, о чём вопрос.** Модели «знают, куда смотреть», но не различают мелкое; вырезка
   области вопроса и увеличение заметно поднимают точность на мелких деталях, без обучения [3][4][5][6].
   Так же работает «думать картинками» у o3: обрезать, увеличить, повернуть [7]. У нас — `ref_zoom.py`,
   `detail_sheet.py`, крупный кадр головы рядом со снимком головы модели. Давать и общий вид, и вырезку
   вместе: вырезка без контекста теряет, где деталь находится [3].
3. **Маленький исходник — сначала увеличить.** Картинка 400 px с лицом 60 px: LANCZOS ×3–6 + нерезкая маска
   (сделано для Алёши), для мультяшных — модель RealESRGAN_x4plus_anime_6B (BSD-3) [18]. Увеличение не
   добавляет правды, но даёт нейросети image-to-3D и Claude чистые края.
4. **Метки и сетка поверх, а не координаты «на глаз».** Нумерованные метки на областях и сетка резко
   улучшают привязку к месту [8][9]; без них модели плохо считают, мерят расстояния и видят пересечения
   линий [10][11]. Значит: координаты — по сетке `ref_zoom.py`, числа (ширина, толщина, угол, сколько
   прядей) — скриптом, никогда по впечатлению.
5. **3D смотреть несколькими видами и картой нормалей.** Сравнение 3D-моделей визуальной моделью согласуется
   с людьми, если давать 4 или 9 видов на одном листе и рядом — карту нормалей: она показывает рельеф без
   влияния цвета и света [12]. Два варианта сравнивать на одном листе парой, решение — по нескольким
   раскладкам (виды, свет), а не по одному снимку [12].
6. **Проверка после каждого шага.** Код без взгляда на результат «через 3–4 шага даёт мусор»; снимок после
   каждой операции — главный рост качества у агента в Blender [14]. Вопросы-проверки по снимку снижают
   ошибки CAD-кода [13] — это пункт «Самопроверка по снимку» в `SKILL.md`.
7. **Сходство вариантов — числом.** Выбор seed по сходству с референсом: эмбеддинги DINOv2 рендера под тем же
   углом и картинки (DINOv2 лучше CLIP на сходстве изображений) [15][16]; силуэт — `compare_ref.py`.
8. **Мелкое в image-to-3D — отдельной генерацией.** Hunyuan3D получает всю фигурку в ~512 px; лицо выходит
   кашей. Голову генерировать по крупному кадру (лицо на весь вход) и ставить на тело `head_graft.py` —
   тот же приём вырезки [3], только для 3D. Есть разворот (спереди, сбоку, сзади) — Hunyuan3D-2mv берёт
   несколько видов сразу [19]. Альтернативы: TRELLIS 2 (MIT, резче твёрдые детали), Hunyuan держит
   персонажей устойчивее [20][21].
9. **Рельеф по картинке.** Выпуклое или вогнутое, какой глубины — карта глубины Depth Anything V2 по
   референсу (малый вариант на CPU) [17]; полезно для барельефов, масок, лиц.
10. **Фон.** PNG «на прозрачном фоне» с сайтов часто имеет нарисованную клетку: маску брать из альфа-канала,
    а не по яркости (`compare_ref --ref-mode dark` режет клетку и тёмную одежду неверно).

## Видео и редактор

- **Навык `watch`** (bradautomates/claude-video, MIT) [22]: скачивает видео (yt-dlp), режет кадры по смене
  сцены, расшифровывает речь; режимы `efficient` ≤ 50 кадров, `balanced` ≤ 100; дубли убираются по
  миниатюре 16×16. Нужны Python 3.10+, FFmpeg, yt-dlp (YouTube — ещё Deno); ключи не обязательны.
  Похожие: claude-watch (кадры по смене сцены + плотные кадры первых 10 с) [23], watch-video-skill [24].
  Для предмета из видео у нас `sharp_frames.py` (резкость по самому предмету) — `watch` его не заменяет,
  а дополняет поиском нужных моментов в длинном видео.
  **Разбор кода `watch` 10.11.2026 — ставить не нужно.** Его сильные стороны — расшифровка речи (WhisperX
  ~1,5 ГБ, Groq, OpenAI) и движок Gemini (нужен ключ, видео уходит в Google) — фигуркам не нужны. Две идеи
  перенесены в `sharp_frames.py`: `--views N` (миниатюра 16×16 на кадр, почти одинаковые кадры отбрасываются;
  у нас из них берётся самый резкий, а не первый — «обход вокруг фигурки» даёт N разных ракурсов) и `--url`
  (видео по ссылке через yt-dlp одним файлом, без ffmpeg). Ещё полезное оттуда: окно `--start/--end` (у нас
  `--from/--to`), кадр 512 px для обзора и 1024 px для текста — то же правило размера, что п. 1.
- **Blender MCP** (ahujasid, MIT) [25][26]: `claude mcp add blender uvx mcp-for-blender`, аддон в Blender
  3.0+, кнопка Start MCP Server. Инструменты: `look` (вьюпорт, камера, несколько ракурсов),
  `execute_blender_code` (любой Python в Blender: скульпт-модификаторы, remesh, булевы), `generate_3d`
  (Hunyuan3D, Rodin, Tripo, Meshy). Риски: произвольный Python и сокет без пароля — только localhost,
  сохранять файл перед вызовом, `BLENDER_MCP_SAFE_MODE=1`. Ставить только с согласия пользователя.
  **Решение 10.11.2026: не нужен** — Blender без окна (`blender_run.py` + `blender_kit.py`, `bk.snap` вместо
  `look`) делает то же, повторяемо и без описаний MCP в каждом запросе; сравнение — `reference/blender.md`.

## Источники

1. Anthropic. Vision — размеры, лимиты, стоимость изображений. https://platform.claude.com/docs/en/build-with-claude/vision
2. Anthropic. Vision coordinates — бюджет визуальных токенов, ужатие, отступы до кратного 28. https://platform.claude.com/docs/build-with-claude/vision-coordinates
3. Zhang et al. MLLMs Know Where to Look: Training-free Perception of Small Visual Details (ICLR 2025). https://arxiv.org/abs/2502.17422
4. Zooming before MLLMs Answer under Visual-Token Budgets. https://arxiv.org/abs/2610.32664
5. Wu, Xie. V*: Guided Visual Search as a Core Mechanism in Multimodal LLMs (CVPR 2024). https://arxiv.org/abs/2312.14135
6. Shen et al. ZoomEye: tree-based image exploration for MLLMs. https://arxiv.org/abs/2411.16044
7. OpenAI. Thinking with images (o3, o4-mini). https://openai.com/index/thinking-with-images/
8. Yang et al. Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in GPT-4V. https://arxiv.org/abs/2310.11441
9. Hu et al. Visual Sketchpad: Sketching as a Visual Chain of Thought (NeurIPS 2024). https://arxiv.org/abs/2406.09403
10. Rahmanzadehgervi et al. Vision language models are blind (ACCV 2024). https://openaccess.thecvf.com/content/ACCV2024/papers/Rahmanzadehgervi_Vision_language_models_are_blind_ACCV_2024_paper.pdf
11. Diagnosing the Reference Gap: What Visual Scaffolds Can and Cannot Fix in Multimodal Reasoning. https://arxiv.org/abs/2610.39419
12. Wu et al. GPT-4V(ision) is a Human-Aligned Evaluator for Text-to-3D Generation (CVPR 2024). https://arxiv.org/abs/2401.04092
13. Alrashedy et al. Generating CAD Code with Vision-Language Models for 3D Designs (CADCodeVerify, ICLR 2025). https://arxiv.org/abs/2410.05340
14. 3D-Agent: multi-agent system on Blender MCP — уроки (devtalk.blender.org). https://devtalk.blender.org/t/3d-agent-blender-ai-assistant-built-a-multi-agent-system-on-top-of-blenders-mcp-and-python-api-and-sharing-architecture-learnings-for-the-lab-discussion/44260
15. CLIP vs DINOv2 in image similarity. https://medium.com/aimonks/clip-vs-dinov2-in-image-similarity-6fa5aa7ed8c6
16. Foundation Models Boost Low-Level Perceptual Similarity Metrics. https://arxiv.org/abs/2409.07650
17. Depth Anything V2 (NeurIPS 2024). https://github.com/DepthAnything/Depth-Anything-V2
18. RealESRGAN_x4plus_anime_6B. https://openmodeldb.info/models/4x-realesrgan-x4plus-anime-6b
19. Hunyuan3D 2.1: From Images to High-Fidelity 3D Assets. https://arxiv.org/abs/2506.15442
20. Trellis 2 vs Hunyuan 3D: Key Differences Explained (обзор поставщика). https://www.3daistudio.com/blog/trellis-2-vs-hunyuan-3d-differences-explained
21. Scenario. Comparing Generative 3D Models. https://help.scenario.com/en/articles/comparing-generative-3d-models/
22. bradautomates/claude-video — навык /watch. https://github.com/bradautomates/claude-video
23. claude-watch — кадры по смене сцены. https://github.com/taoufik123-collab/claude-watch
24. watch-video-skill. https://github.com/Newuxtreme/watch-video-skill
25. ahujasid/mcp-for-blender (Blender MCP). https://github.com/ahujasid/blender-mcp
26. Blender MCP + Claude — установка. https://blendermcp.org/setup/claude
