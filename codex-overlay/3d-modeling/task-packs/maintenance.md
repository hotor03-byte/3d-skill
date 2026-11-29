# Task pack: maintenance

Только для правки навыка, API, тестов, документации и синхронизации копий.

## Карты

- Канон: `C:/Users/user/Documents/GitHub/3d-skill/docs/CODEMAP.md`.
- Kimi: `${KIMI_SKILL_DIR}/docs/CODEMAP.md`.
- Codex: `C:/Users/user/.codex/skills/3d-modeling/CODEMAP.md`.
- Общая карта агентов: `C:/Users/user/Documents/memory/ClaudeMemory/Проекты/3D-моделирование/3D-навык - карта для всех агентов.md`.
- Компактный вход памяти: `Проекты/3D-моделирование/3D-контекст.md`.

Перед правкой проверь `git status --short`. Если рядом есть другие изменения, работай в отдельном checkout или добавляй только явно выбранные файлы. Перед обновлением установленной копии сравни файлы и сохрани резервную копию изменяемых путей.

## Тесты

- Для общей проверки выпуска запусти из канонического репозитория `tests/release_evidence.py`. Порядок и результаты описаны в `docs/release-evidence.md`.

- Выбор раздела проверь на вымышленных запросах из `tests/skill_routing_cases.json` в каноническом репозитории. Команды Codex и разбор ответов Kimi описаны в `docs/skill-routing.md`.

- Canonical BASE: из корня репозитория offline `uv run --offline --no-project --python 3.13 --with-requirements 3d-print-bambu/scripts/requirements.txt --with pytest --with rtree --with build123d --with duckdb python -m pytest tests 3d-print-bambu/scripts/test_skill_health.py --basetemp=<temp>`.
- Kimi BASE: из корня навыка offline `uv run --offline --no-project --python 3.13 --with-requirements scripts/requirements.txt --with pytest --with rtree --with build123d --with duckdb python -m pytest --basetemp=<temp>`.
- Codex: `scripts/skill_health.py test --figkit --json` - правильно разделяет figkit и printable Python-среды.
- Health unit tests: `python -X utf8 scripts/test_skill_health.py`.
- Codex telemetry/compact tests: `python -X utf8 scripts/test_efficiency.py`, `test_find_recipe.py`, `test_run_stage.py`.
- `doctor` и `audit` проверяют наличие файлов без записи. Для фактического запуска среды используй `doctor --strict --probe --json`. Команда импортирует пакеты в offline uv, проверяет Blender и нарезает временный куб Bambu без отправки на принтер. `uv` может обновить локальный кэш. Без `--probe` неподтверждённый инструмент будет отмечен как `unverified`. `test` создаёт временные артефакты.
- Не скачивать пакеты автоматически. Недоступную часть проверки указать честно.

## После правки

1. Обновить свою карту/CODEMAP и общую карту агентов.
2. Пересобрать `find_recipe.py --build` в Codex после новых файлов.
3. Запустить применимые тесты и `skill_health.py audit --json`.
4. Измерить startup через `efficiency.py measure`.
5. Дописать строку в `Журнал/<дата>.md` и обновить заметку проекта.
6. Запусти release для полной проверки установки. Первый успешный прогон с --write-codemap обновляет таблицу по фактическим результатам. Обычный release проверяет её актуальность.

## Проверки перед выпуском

    python -X utf8 scripts/skill_health.py release --write-codemap --json
    python -X utf8 scripts/skill_health.py release --json
    python -X utf8 scripts/skill_health.py golden --json

Release сверяет обе карты, каноническую накладку Codex и маршрут Kimi. Golden отдельно прогоняет обе установки. Release проверяет доступность инструментов и ссылок из входных документов, актуальность индекса, содержимое копий, тесты, стартовый объём и таблицу CODEMAP. Для Kimi запускай его собственные doctor и test отдельно. Оценка tokens_est считается локально.

Разрешённые различия перечислены в каноническом docs/copy-manifest.json. Audit выводит сырые и нормализованные SHA-256. Правило для общей копии допускает разницу CRLF/LF. Проверь правки manifest отдельно. После ревью хэш можно закрепить параметром --expected-manifest-sha256. Обновляй записи только для осознанно изменённых отличий. Для сгенерированного индекса контролируется свежесть и место установки. Резервные *.bak.md и исторический отчёт startup-baseline храни вне поставки навыка.

## Telemetry

- `scripts/efficiency.py measure <text files>` - оценка токенов, байты и SHA-256.
- `scripts/efficiency.py record --agent ... --tool ... --status ... [--duration-ms ...] [--usage-file ...] [--price-file ...]`.
- Usage JSON: `input_tokens`, `output_tokens`, `cached_tokens`, `cache_write_tokens`, `reasoning_tokens`.
- Price JSON: `input`, `cached_input`, `cache_write`, `output` за миллион токенов и `currency`.
- `scripts/efficiency.py summary [--log-file ...]`.
- Не сохранять prompts, file contents, command arguments, environment или secrets. Стоимость - только по явным usage и ценам.

## Компактные результаты

- `find_recipe.py --compact запрос` - `3d-tool-result/v1`; старый `--json` остаётся массивом.
- Общий `C:/Users/user/.local/bin/run_stage.py --compact config.json` - тот же контракт; полный лог остаётся рядом в `.log`. Копия Codex должна совпадать по SHA-256.
- `skill_health.py doctor/audit --json` сохраняет свой формат, потому что audit разбирает его как единый JSON.
- Не переносить полный лог в ответ; при ошибке дать тип ошибки и путь.

## Синхронизация

Исходники Codex хранятся в каноническом codex-overlay/3d-modeling. Общие файлы исходника сверяй с одноимёнными путями в BASE для Codex и в копии Kimi. Сохраняй отличия агентов в их `SKILL.md`, подсказках окружения и отдельных справочниках. Затем повтори короткий маршрут от входа нужного агента до артефакта. Если урок остался только в проекте, обновление всех копий не требуется. См. [уроки сессии](../../../../.claude/skills/3d-print-bambu/reference/session-learning.md).
