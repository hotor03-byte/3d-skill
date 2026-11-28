# Сохранённые этапы

Используй для дорогой повторяемой работы. Один JSON описывает один этап; `depends_on` задаёт порядок зависимостей. Это не диспетчер задач и не геометрический валидатор.

Общий runner: `C:/Users/user/.local/bin/run_stage.py`, команда Windows - `run_stage.cmd`.
Копия Codex `C:/Users/user/.codex/skills/3d-modeling/scripts/run_stage.py` сохраняется для совместимости; её SHA-256 должен совпадать с общей.

Пример `build/stages/roof.json` (пути ниже относительно `cwd`; сам `cwd` относительно JSON):

```json
{
  "cwd": "../..",
  "inputs": ["src/check_roof.py"],
  "outputs": ["build/parts/roof.stl"],
  "command": ["python", "src/roof.py", "--params", "params/roof.json"],
  "validate": ["python", "src/check_roof.py", "build/parts/roof.stl"],
  "env": {"PYTHONUTF8": "1"},
  "timeout_seconds": 1800,
  "dependencies": {
    "scripts": ["src/roof.py", "src/common.py", "src/check_roof.py"],
    "configs": ["params/roof.json", "requirements.lock"],
    "printer_profile": "profiles/a1.json",
    "python": "3.13",
    "packages": {"trimesh": "*"}
  }
}
```

`dependencies.scripts`, `configs` и `printer_profile` автоматически входят в хэшируемые входы.
`python` - префикс фактической версии; `packages` - точные версии или `"*"`, если нужна только фиксация фактической версии. Для venv укажи `python_executable`; иначе runner пробует Python из `command`, а затем свой Python. Неизвестный пакет или несовпадение версии - ошибка до запуска этапа.

Запуск в PowerShell:

```powershell
run_stage.cmd C:/проект/build/stages/roof.json --compact
python -X utf8 C:/Users/user/.local/bin/run_stage.py C:/проект/build/stages/roof.json
run_stage.cmd C:/проект/build/stages/roof.json C:/проект/build/stages/base.json --compact
```

- `--force` пересчитывает выбранные этапы и их зависимости. Обычно неизменённый успешный этап пропускается.
- Semantic key включает `cwd`, inputs и их SHA-256, `command`, `validate`, `env`, `dependencies`, код runner, runtime manifest и хэши outputs прямых зависимостей. `timeout_seconds` - operational setting: его изменение не инвалидирует геометрию, но значение всё равно проверяется.
- Скрипт сравнивает файлы выхода по SHA-256. Изменение вывода пользователем отменяет кэш. Если зависимость пересобралась, но её output не изменился, downstream может остаться cached.
- Все зависимости проверяющего скрипта тоже добавь в inputs или `dependencies`. Python-импорты, сеть, случайность и внешние файлы автоматически не отслеживаются: фиксируй их явно или используй `--force`. Секреты в JSON не помещай.
- Не указывай файл одновременно входом и выходом. Этап обязан заново создать каждый объявленный выход. Один output нельзя объявлять в нескольких этапах или использовать вместо служебного файла runner.
- `validate` необязателен. При его отсутствии отчёт сообщает `validated: false`. При наличии это read-only команда, возвращающая ненулевой код при ошибке; она проверяет сохранённые outputs и не имеет права их менять.
- Выходы проверяются на наличие и ненулевой размер. Перед сборкой старые outputs резервируются в `.outputs`; при ошибке они восстанавливаются, а новые частичные файлы удаляются. После успешной проверки новые файлы публикуются атомарной заменой. Незавершённая транзакция после жёсткого прерывания откатывается при следующем запуске.
- Неуспешный запуск не кэшируется. Служебная строка ошибки в `.log` не содержит argv или environment; stdout/stderr самой команды сохраняются без цензуры.

## Граф зависимостей

В JSON этапа добавь `"depends_on": ["base.json", "common.json"]`. Пути отсчитываются от расположения JSON зависимого этапа, не от его `cwd`. Runner сначала строит и проверяет весь граф, обнаруживает циклы и только затем выполняет этапы в топологическом порядке. Повторный запуск корневого этапа не пересобирает неизменившиеся ветви.

Граф отклоняет повторные outputs, коллизии с `.state.json`, `.log`, `.lock`, `.outputs` и JSON этапов. Если этап читает output другого этапа, производитель должен быть его прямой или транзитивной зависимостью; иначе порядок сборки не гарантирован.

Рядом с каждым JSON сохраняются `.state.json` и `.log`; `.lock` удерживает OS-блокировку на время запуска и может оставаться на диске. `.outputs` существует только во время транзакции и обычно удаляется после неё. `--compact` выдаёт `3d-tool-result/v1`; для графа в summary есть `stages`, `rebuilt`, `cached`, `validated`, а artifacts объединяют outputs. Полные stdout/stderr остаются в `.log`, outputs и state - на диске. После сбоя прочитай только нужный хвост `.log`.
