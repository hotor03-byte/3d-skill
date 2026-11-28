"""Запуск скрипта в Blender без окна одной командой (обычный Python, без bpy).

  python blender_run.py [--timeout 600] [--blender ПУТЬ] [--verbose] скрипт.py [аргументы скрипта...]
  python blender_run.py -h | --help

Что делает сверх голой строки `blender -b --python …`:
- находит Blender: `--blender`, переменная BLENDER, PATH, `Program Files\\Blender Foundation\\Blender *`
  (самая новая версия), macOS `/Applications/Blender.app`;
- ставит `--python-exit-code 1`: без него Blender при исключении в скрипте возвращает 0 и ошибка теряется;
- кладёт папку навыка в `sys.path`, чтобы в скрипте работал `import blender_kit`; stderr — UTF-8 (иначе
  русский текст исключения в Windows приходит кракозябрами);
- убирает шум консоли Blender (версия, таймеры, «Fra:», «Saved:»); `--verbose` — всё как есть.
Код выхода — код Blender (0 — успех, 1 — исключение в скрипте), 2 — ошибка запуска, 124 — таймаут.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
TIMEOUT_S = 600
NOISE = re.compile(
    r"^(Blender \d+\.\d+|Blender quit|Read prefs|Read blend|Timer '|Fra:\d|Saved: |\s*Time: \d|"
    r"Color management|found bundled python|Warning: Unable to find the preferences|Info: File exported|"
    r"\d\d:\d\d\.\d+\s+render\s+\| Saved:|\s*$)"
)


def _version_key(path: Path) -> tuple:
    nums = re.findall(r"\d+", path.parent.name)
    return tuple(int(n) for n in nums)


def find_blender(explicit: str | None = None) -> str | None:
    """Путь к blender(.exe) или None."""
    for cand in (explicit, os.environ.get("BLENDER")):
        if cand and Path(cand).is_file():
            return str(cand)
    found = shutil.which("blender")
    if found:
        return found
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"]
    exes = sorted({p for r in roots for p in Path(r, "Blender Foundation").glob("Blender*/blender.exe")},
                  key=_version_key)
    if exes:
        return str(exes[-1])
    mac = Path("/Applications/Blender.app/Contents/MacOS/Blender")
    return str(mac) if mac.is_file() else None


def command(blender: str, script: str, args: list[str]) -> list[str]:
    """Строка запуска: без окна, чистые настройки, код ошибки, путь к blender_kit."""
    expr = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); "   # stderr Blender в Windows — cp1251
            "sys.stderr.reconfigure(encoding='utf-8', errors='replace')")
    return [blender, "-b", "--factory-startup", "--python-exit-code", "1",
            "--python-expr", expr, "--python", str(Path(script).resolve()), "--", *args]


def parse(argv: list[str]) -> tuple[dict, str | None, list[str]]:
    """Свои ключи — только до имени скрипта; всё после него уходит скрипту как есть."""
    opts = {"timeout": TIMEOUT_S, "blender": None, "verbose": False, "help": False}
    i = 0
    while i < len(argv):
        key = argv[i]
        if key in ("-h", "--help"):
            opts["help"] = True
            return opts, None, []
        if not key.startswith("--"):
            break
        if key == "--verbose":
            opts["verbose"] = True
            i += 1
        elif key in ("--timeout", "--blender") and i + 1 < len(argv):
            opts[key[2:]] = float(argv[i + 1]) if key == "--timeout" else argv[i + 1]
            i += 2
        else:
            raise ValueError(f"неизвестный ключ {key}")
    if i >= len(argv):
        return opts, None, []
    return opts, argv[i], argv[i + 1:]


def run(script: str, args: list[str], timeout: float = TIMEOUT_S, blender: str | None = None,
        verbose: bool = False, out=None) -> int:
    out = out or sys.stdout
    exe = find_blender(blender)
    if exe is None:
        print("Blender не найден: поставьте его или задайте BLENDER=путь\\blender.exe", file=sys.stderr)
        return 2
    if not Path(script).is_file():
        print(f"нет скрипта {script}", file=sys.stderr)
        return 2
    try:
        proc = subprocess.run(command(exe, script, args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"Blender не закончил за {timeout:.0f} с", file=sys.stderr)
        return 124
    text = proc.stdout + "\n" + proc.stderr     # без "\n" последняя строка stdout слипается с первой stderr
    for line in text.splitlines():
        if verbose or not NOISE.match(line):
            print(line, file=out)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        opts, script, args = parse(sys.argv[1:] if argv is None else argv)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if opts["help"]:
        print(__doc__)
        return 0
    if script is None:
        print(__doc__, file=sys.stderr)
        return 2
    return run(script, args, timeout=opts["timeout"], blender=opts["blender"], verbose=opts["verbose"])


if __name__ == "__main__":
    sys.exit(main())
