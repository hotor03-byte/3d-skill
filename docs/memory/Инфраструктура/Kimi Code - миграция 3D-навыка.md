---
tags: [3d-modeling, kimi-code, installation]
source: "ClaudeMemory/Проекты/Kimi Code — миграция 2026-11-11.md:8-19,21-30"
snapshot: 2026-11-29
export_scope: curated
---

# Kimi Code - миграция 3D-навыка

## Установлено 2026-11-11

- В `%USERPROFILE%/.kimi-code/skills/` установлено 40 навыков, включая `3d-print-bambu`, `cad`, `dfam-check`, `img2threejs`, `delegation` и выбранные ECC.
- Каталог Kimi увидел все 40 навыков.
- `img2threejs` 2.0.1 взят из GitHub, commit `0c0c49bc168e648dbaf9c8c080474de0b3a941b6`; адаптированы Windows Python и путь `${KIMI_SKILL_DIR}`.
- В `%USERPROFILE%/.kimi-code/AGENTS.md` перенесены адаптированные общие правила. `config.toml` не менялся.

## Проверки

- `3d-print-bambu`: 160 тестов прошли.
- TypeScript factory → STL → `check_fit` → `dfam-check` → Bambu Studio выполнены локально.
- Тестовый STL 100×25×50 мм, 12 треугольников, замкнутый.
- Тестовая нарезка: 1 ч 3 мин, 35,7 г. Печать не запускалась.
- `img2threejs`: 1416 тестов OK, 67 пропущены. State gates запускались; внешние генераторы и showcase не вызывались.
- `cadgen doctor`: pin cadgen 0.7.26 OK, Python 3.13, kernel OK.
- 270 локальных исходных файлов побайтово совпали с оригиналами.

## Ограничения

- Claude hooks, agents и MCP не активированы: другие события, matcher, поля и жёсткие `.claude`-пути. MCP содержит учётные данные и требует отдельной проверки.
- У `img2threejs` доступны только встроенные `generic` и `character`; внешние плагины не установлены.
- Часть пропусков связана с необязательными инструментами и symlink-проверками без Windows privilege.
- Сетевые генераторы не вызывались. Для реальной модели по фото нужен отдельный визуальный контроль сходства.
