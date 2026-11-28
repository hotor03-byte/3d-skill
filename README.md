# 3D-модели под печать

`3d-print-bambu` - общая библиотека для Codex и Kimi Code. В ней собраны маршруты для CAD и фигурок, проверка STL, сравнение с фото, раскладка и подготовка к Bambu Studio. Начни с [SKILL.md](3d-print-bambu/SKILL.md) и выбери ветвь в [START.md](3d-print-bambu/START.md).

## Установки на Windows

| Агент | Вход | Общие скрипты |
| --- | --- | --- |
| Kimi Code | `%USERPROFILE%\.kimi-code\skills\3d-print-bambu\SKILL.md` | В той же папке |
| Codex | `%USERPROFILE%\.codex\skills\3d-modeling\SKILL.md` | `%USERPROFILE%\.claude\skills\3d-print-bambu` |

Репозиторий содержит общую библиотеку. Вход Codex `3d-modeling`, его дополнительные инструменты и figkit устанавливаются отдельно. У Kimi используются его собственные соседние навыки `cad`, `dfam-check`, `img2threejs` и их справки. Путь `.claude/skills` в строке Codex указывает на расположение общей библиотеки на этом компьютере.

Для проверки исходников установка навыка не нужна. В PowerShell из корня репозитория выполни:

```powershell
$baseRoot = Join-Path $PWD '3d-print-bambu'
python -X utf8 "$baseRoot/scripts/skill_health.py" doctor --agent source
python -X utf8 "$baseRoot/scripts/check_fit.py" 'C:/path/to/part.stl'
```

Чтобы установить общую библиотеку впервые, скопируй `3d-print-bambu` целиком в каталог нужного агента из таблицы. Для существующей установки переноси проверенные обновлённые файлы точечно, сохраняя локальные справки и тесты. В [общих правилах](3d-print-bambu/task-packs/core.md) есть рабочие команды выбора каталога и Python.

### Зависимости

- Нужны Python 3.13 и `uv`. Общие зависимости перечислены в [requirements.txt](3d-print-bambu/scripts/requirements.txt). Для работы используй уже доступные пакеты через `uv --offline` по командам разделов.
- Для CAD и проверки печатаемости см. соседние навыки из [text-to-cad](https://github.com/earthtojake/text-to-cad). Версия cadgen берётся из установленного `cad/SKILL.md`. Для отдельной установки пакетов получи разрешение пользователя.
- Для маршрута [img2threejs](https://github.com/img2threejs/img2threejs) нужен Node.js и пакеты `three`/`tsx` из `package-lock.json`. Их можно установить из корня BASE командой `npm.cmd ci`. Пакет `three` должен разрешаться и из каталога фабрики модели.
- Blender нужен для правки сетки и снимков без окна. Для `slice_check.py` нужен Bambu Studio. Настройки принтера, материала и своего пресета перечислены в [общих правилах](3d-print-bambu/task-packs/core.md).

## Тесты и обслуживание

Запускай из корня репозитория. Для тестов слайсера нужен Bambu Studio, для Blender - установленный Blender, для Three.js - пакеты Node.js в `3d-print-bambu`. Раннер сообщает об отсутствующих компонентах и пропущенных проверках.

```powershell
python -X utf8 '3d-print-bambu/scripts/skill_health.py' test --agent source
```

Порядок тестов установленных копий есть в [разделе обслуживания](3d-print-bambu/task-packs/maintenance.md). Устройство библиотеки и интерфейсы описаны в [карте кода](docs/CODEMAP.md).

## Bambu Monitor — слежение за принтерами
Отдельное приложение (папка `bambu-monitor/`), работает отдельно от навыка. Работает в браузере
на `http://127.0.0.1:8765`, только на этом компьютере: живой статус принтеров Bambu Lab (A1, A1 mini, P1S, P1P,
X1C), статистика и себестоимость печати, ошибки HMS с текстом на русском, счётчики техобслуживания, кадр с
камеры, уведомления в Telegram. Команд принтеру не отправляет — только читает статус по локальной сети (MQTT).

Установка:
```powershell
Copy-Item -Recurse ".\bambu-monitor" "$HOME\Documents\3D\Bambu Monitor"
cd "$HOME\Documents\3D\Bambu Monitor"
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Дальше — `Запуск.bat` (или `Демо.bat`, чтобы посмотреть без принтера). Принтер добавляется во вкладке
«Настройки»: IP, серийный номер и код доступа с экрана принтера (или кнопка «Найти принтеры в сети»).
Чтобы собирал данные постоянно — `Автозапуск — включить.bat`. Подробно — `bambu-monitor/README.md`,
устройство кода — `bambu-monitor/docs/CODEMAP.md`.

Настройки, коды доступа и токены хранятся только в `bambu-monitor/data/` на своём компьютере — эта папка в git
не попадает. Проверка: `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`, затем
`.venv\Scripts\python.exe -m pytest -q` (107 тестов).
