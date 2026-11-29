"""Read-only health, audit and test entry point for local 3D skill installations."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import types
from urllib.parse import unquote


BASE_FILES = [
    "asset_manifest.py", "bd_kit.py", "blender_kit.py", "blender_run.py", "blender_views.py", "check_fit.py",
    "compare_ref.py", "detail_sheet.py", "head_graft.py", "image_to_mesh.py", "mesh_graft.py",
    "plate_layout.py", "ref_zoom.py", "render_ref.py", "sand3d_examples.py", "sdf_kit.py",
    "sections.py", "sharp_frames.py", "slice_check.py", "thicken_thin.py", "views_sheet.py",
    "threejs_to_stl.mjs", "efficiency.py", "requirements.txt",
]
CODEX_FILES = [
    "find_recipe.py", "geo_report.py", "prepare_for_print.py", "print_settings.py",
    "printable_mcp.py", "printable_runtime.py", "printable_worker.py", "run_stage.py",
    "spec_check.py", "strength_check.py", "skill_health.py", "efficiency.py", "print_keys.json",
]
TASK_PACKS = ["core.md", "reference.md", "cad.md", "figurine.md", "print.md", "maintenance.md"]
ENTRY_FILES = ["SKILL.md", "START.md"] + [f"task-packs/{name}" for name in TASK_PACKS]
COMMON_MODULES = [
    "numpy", "scipy", "trimesh", "PIL", "cv2", "skimage", "build123d", "manifold3d",
    "gradio_client", "duckdb", "matplotlib", "shapely",
]
BASE_MODULES = [
    "numpy", "scipy", "shapely", "trimesh", "PIL", "matplotlib", "skimage", "networkx",
    "cv2", "manifold3d", "rtree", "build123d", "duckdb",
]
FIGKIT_MODULES = ["numpy", "scipy", "skimage", "PIL"]
METROLOGY_MODULES = ["numpy", "scipy", "trimesh", "manifold3d"]
PRINTABLE_MODULES = ["mcp", "trimesh", "numpy"]
PINNED_BLENDER = Path("C:/Program Files/Blender Foundation/Blender 5.2/blender.exe")
HOME = Path.home()
CLAUDE_ROOT = HOME / ".claude/skills/3d-print-bambu"
KIMI_ROOT = HOME / ".kimi-code/skills/3d-print-bambu"
CODEX_ROOT = HOME / ".codex/skills/3d-modeling"
SHARED_STAGE_RUNNER = HOME / ".local/bin/run_stage.py"
SOURCE_ROOT = HOME / "Documents/GitHub/3d-skill/3d-print-bambu"
FIGKIT_ROOT = HOME / ".codex/toolkits/figurine-from-reference/5.2.0"
FIGKIT_PYTHON = HOME / ".codex/toolkits/figurine-from-reference/.venv/Scripts/python.exe"
PRINTABLE_PYTHON = HOME / ".codex/toolkits/printable/.venv/Scripts/python.exe"
CODEX_OVERLAY = SOURCE_ROOT.parent / "codex-overlay/3d-modeling"
COPY_MANIFEST = SOURCE_ROOT.parent / "docs/copy-manifest.json"
CODEMAP_START = "<!-- generated: skill-health release -->"
CODEMAP_END = "<!-- end: skill-health release -->"
MAP_REL = Path("Проекты/3D-моделирование/3D-навык - карта для всех агентов.md")
STARTUP_FILES = [
    HOME / ".claude/CLAUDE.md",
    HOME / ".codex/AGENTS.md",
    HOME / ".kimi-code/AGENTS.md",
]


def _detect_agent(root: Path) -> str:
    if root.name == "3d-print-bambu" and (root.parent.name == "3d-skill" or (root.parent / ".git").exists()):
        return "source"
    parts = {part.lower() for part in root.parts}
    if ".codex" in parts:
        return "codex"
    if ".kimi-code" in parts:
        return "kimi"
    if ".claude" in parts:
        return "claude"
    return "unknown"


def _roots() -> dict[str, Path]:
    return {"claude": CLAUDE_ROOT, "kimi": KIMI_ROOT, "codex": CODEX_ROOT, "source": SOURCE_ROOT}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _path_record(path: Path) -> dict:
    return {
        "path": str(path),
        "exists": path.exists(),
        "kind": "file" if path.is_file() else "directory" if path.is_dir() else "missing",
    }


def _find_tool(env_names: list[str], names: list[str], fixed: list[Path], patterns: list[str] = None) -> dict:
    candidates = []
    for name in env_names:
        value = os.environ.get(name)
        if value:
            candidates.append(Path(os.path.expandvars(value)).expanduser())
    for name in names:
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    candidates.extend(fixed)
    for pattern in patterns or []:
        candidates.extend(sorted(Path("C:/Program Files").glob(pattern)))
    for candidate in candidates:
        if candidate.is_file():
            return {"path": str(candidate), "exists": True}
    return {"path": str(candidates[0]) if candidates else None, "exists": False, "checked": [str(p) for p in candidates]}


def _probe_python(python: Path, modules: list[str]) -> dict:
    if not python.is_file():
        return {"path": str(python), "exists": False, "modules": {name: False for name in modules}}
    code = (
        "import importlib.util,json,sys\n"
        "def has(name):\n"
        " try: return importlib.util.find_spec(name) is not None\n"
        " except Exception: return False\n"
        "print(json.dumps({'version':sys.version.split()[0],'modules':{m:has(m) for m in "
        + repr(modules) + "}}))\n"
    )
    try:
        run = subprocess.run(
            [str(python), "-c", code], capture_output=True, text=True, encoding="utf-8",
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        if run.returncode:
            return {"path": str(python), "exists": True, "error": run.stderr[-500:], "modules": {name: False for name in modules}}
        value = json.loads(run.stdout.strip().splitlines()[-1])
        return {"path": str(python), "exists": True, **value}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as error:
        return {"path": str(python), "exists": True, "error": str(error), "modules": {name: False for name in modules}}


def _find_uv() -> dict:
    return _find_tool([], ["uv"], [HOME / ".local/bin/uv.exe", HOME / "AppData/Local/Microsoft/WinGet/Links/uv.exe"])


def _verify_command(tool: dict, command: list[str], cwd: Path, timeout: int, *,
                    stdout_prefix: str | None = None) -> dict:
    if not tool["exists"]:
        return tool
    result = _run(command, cwd, timeout)
    if result["returncode"] == 0:
        if stdout_prefix and not any(line.startswith(stdout_prefix) for line in result["stdout"].splitlines()):
            return {**tool, "verified": False, "error": f"no {stdout_prefix.strip()} version in command output"}
        return {**tool, "verified": True}
    detail = (result["stderr"] or result["stdout"]).strip()[-800:]
    return {**tool, "verified": False, "error": f"exit {result['returncode']}: {detail}"}


def _import_command(command: list[str], modules: list[str], temp: Path) -> list[str]:
    settings = f"import os; os.environ['MPLCONFIGDIR'] = {str(temp)!r}; "
    return [*command, "-B", "-X", "utf8", "-c", settings + "import " + ", ".join(modules)]


def _runtime_ok(runtime: dict, modules: tuple | list = ()) -> bool | None:
    if not runtime["exists"] or runtime.get("error"):
        return False
    if not all(runtime["modules"].get(name) for name in modules):
        return False
    return runtime.get("verified")


def _printable_blender() -> dict:
    # The printable worker does not use BLENDER or fall back from an explicit override.
    exe = Path(os.environ.get("PRINTABLE_BLENDER_EXE", str(PINNED_BLENDER)))
    return {"path": str(exe), "exists": exe.is_file()}


def _cube_stl(path: Path) -> None:
    vertices = [
        (0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0),
        (0, 0, 20), (20, 0, 20), (20, 20, 20), (0, 20, 20),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
        (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
    ]
    with path.open("wb") as stream:
        stream.write(struct.pack("<80xI", len(faces)))
        for a, b, c in faces:
            stream.write(struct.pack("<12fH", 0, 0, 0, *vertices[a], *vertices[b], *vertices[c], 0))


def _capability(name: str, required: list[Path], runtime_ok: bool | None = True, note: str = "",
                directory_paths: tuple[Path, ...] = ()) -> dict:
    directories = set(directory_paths)
    missing = [str(path) for path in required
               if not (path.is_dir() if path in directories else path.is_file())]
    if missing:
        status = "missing"
    elif runtime_ok is None:
        status = "unverified"
    else:
        status = "available" if runtime_ok else "degraded"
    return {"id": name, "status": status, "missing": missing, "runtime_ok": runtime_ok, "note": note}


def _markdown_text(path: Path) -> str:
    contents = path.read_text(encoding="utf-8-sig")
    return re.sub(r"(?ms)^[ \t]{0,3}(?:~~~|,,,)[^\n]*\n.*?^[ \t]{0,3}(?:~~~|,,,)[^\n]*$", "",
                  contents.replace(chr(96) * 3, ",,,"))


def _anchors(path: Path) -> set[str]:
    contents = _markdown_text(path)
    headings = re.findall(r"(?m)^ {0,3}#{1,6}[ \t]+(.+?)\s*#*[ \t]*$", contents)
    headings += re.findall(r"(?m)^([^\n]+)\n {0,3}(?:=+|-+)[ \t]*$", contents)
    anchors = set(re.findall(r"""(?:id|name)=["']([^"']+)["']""", contents))
    for heading in headings:
        heading = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading)
        plain = re.sub(r"[^\w\s-]", "", heading.casefold())
        base = re.sub(r"\s", "-", plain.strip())
        anchor = base
        suffix = 0
        while anchor in anchors:
            suffix += 1
            anchor = f"{base}-{suffix}"
        anchors.add(anchor)
    return anchors


def _markdown_targets(contents: str):
    definition = re.compile(r"(?m)^ {0,3}\[([^\]\n]+)\]:[ \t]*(?:<([^>\n]+)>|(\S+)).*$")
    refs = {" ".join(label.split()).casefold(): target or bare for label, target, bare in definition.findall(contents)}
    body = definition.sub("", contents)
    for target, bare in re.findall(r"\]\((?:<([^>]+)>|([^)\s]+))\)", body):
        yield target or bare
    for label, ref in re.findall(r"\[([^\]\n]+)\]\[([^\]\n]*)\]", body):
        key = " ".join((ref or label).split()).casefold()
        if key in refs:
            yield refs[key]
    for label in re.findall(r"(?<!\])\[([^\]\n]+)\](?![\[(])", body):
        key = " ".join(label.split()).casefold()
        if key in refs:
            yield refs[key]


def _route_links(root: Path, entries: list[str]) -> dict:
    checked, missing = [], []
    pending = list(entries)
    seen = set()
    anchor_cache = {}
    root = root.resolve()
    while pending:
        rel = pending.pop(0)
        if rel in seen:
            continue
        seen.add(rel)
        path = root / rel
        if not path.is_file():
            missing.append({"from": rel, "target": rel})
            continue
        for target in _markdown_targets(_markdown_text(path)):
            link, _, fragment = target.partition("#")
            if "://" in link or link.startswith("mailto:"):
                continue
            destination = (path.parent / unquote(link)).resolve() if link else path
            item = {"from": rel, "target": target}
            checked.append(item)
            if not destination.is_file():
                missing.append(item)
                continue
            if destination.suffix.lower() != ".md":
                continue
            if fragment:
                if destination not in anchor_cache:
                    anchor_cache[destination] = _anchors(destination)
                if unquote(fragment).casefold() not in anchor_cache[destination]:
                    missing.append(item)
            if destination.is_relative_to(root) and destination.name != "CODEMAP.md":
                pending.append(destination.relative_to(root).as_posix())
    return {"ok": not missing, "checked": checked, "missing": missing}


def _bundle_fingerprint(roots: dict[str, Path]) -> str:
    files = []
    directories = ("scripts", "reference", "references", "task-packs", "agents", "figkit", "guide", "tools", "examples")
    for label, root in sorted(roots.items()):
        if not root.is_dir():
            files.append((label, None))
            continue
        paths = [root / name for name in ("SKILL.md", "START.md", "VERSION", "MANIFEST.json", "INDEX.tsv",
                                         "PROMPT.md", "package-lock.json", "package.json")]
        paths.extend(root.glob("requirements*.txt"))
        for directory in directories:
            paths.extend((root / directory).rglob("*"))
        for path in sorted(set(paths)):
            if (not path.is_file() or path.suffix not in {"", ".md", ".txt", ".py", ".mjs", ".json", ".tsv", ".yaml"}
                    or "__pycache__" in path.parts or path.name.startswith("test_")
                    or ".bak" in path.name or path.name == "recipe_index.json"):
                continue
            files.append((label + "/" + path.relative_to(root).as_posix(), _content_sha256(path)))
    payload = json.dumps(files, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _doctor(root: Path, agent: str, *, probe: bool = False) -> dict:
    scripts = root / "scripts"
    base_root = CLAUDE_ROOT if agent == "codex" else root
    base_scripts = base_root / "scripts"
    required = CODEX_FILES if agent == "codex" else BASE_FILES + ["skill_health.py"]
    paths = [root / name for name in ENTRY_FILES] + [scripts / name for name in required]
    missing = [str(path) for path in paths if not path.is_file()]

    shell_modules = list(dict.fromkeys(COMMON_MODULES + BASE_MODULES))
    shell_python = _probe_python(Path(sys.executable), shell_modules)
    figkit_modules = list(dict.fromkeys(FIGKIT_MODULES + METROLOGY_MODULES)) if agent == "codex" else FIGKIT_MODULES
    figkit_python = _probe_python(FIGKIT_PYTHON, figkit_modules) if agent in {"kimi", "codex"} else None
    pinned = _probe_python(PRINTABLE_PYTHON, PRINTABLE_MODULES) if agent == "codex" else None
    program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    blender = _find_tool(
        ["BLENDER"], ["blender"],
        [Path("/Applications/Blender.app/Contents/MacOS/Blender")],
        ["Blender Foundation/Blender */blender.exe"],
    )
    printable_blender = _printable_blender() if agent == "codex" else None
    bambu = _find_tool(
        ["BAMBU_STUDIO"], ["bambu-studio", "BambuStudio"],
        [program_files / "Bambu Studio/bambu-studio.exe",
         Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")],
    )
    node = _find_tool([], ["node"], [])
    uv = _find_uv()

    if probe:
        with tempfile.TemporaryDirectory(prefix="3d-skill-probe-") as temp:
            scratch = Path(temp)
            if base_scripts.is_dir() and uv["exists"]:
                offline = [uv["path"], "run", "--offline", "--no-project", "--python", "3.13",
                           "--with-requirements", str(base_scripts / "requirements.txt"),
                           "--with", "rtree", "--with", "build123d", "--with", "duckdb", "python"]
                uv = _verify_command(uv, _import_command(offline, BASE_MODULES, scratch), base_root, 90)
            elif base_scripts.is_dir():
                command = _import_command([sys.executable], BASE_MODULES, scratch)
                shell_python = _verify_command(shell_python, command, base_root, 45)
            if figkit_python and figkit_python["exists"]:
                command = _import_command([str(FIGKIT_PYTHON)], figkit_modules, scratch)
                figkit_python = _verify_command(figkit_python, command, root, 45)
            if pinned and pinned["exists"]:
                command = _import_command([str(PRINTABLE_PYTHON)], PRINTABLE_MODULES, scratch)
                pinned = _verify_command(pinned, command, root, 45)
            if blender["exists"]:
                blender = _verify_command(blender, [blender["path"], "--version"], root, 20,
                                          stdout_prefix="Blender ")
            if printable_blender and printable_blender["exists"]:
                if printable_blender["path"] == blender["path"]:
                    printable_blender = blender
                else:
                    command = [printable_blender["path"], "--version"]
                    printable_blender = _verify_command(printable_blender, command, root, 20,
                                                        stdout_prefix="Blender ")
            if bambu["exists"] and base_scripts.is_dir():
                cube = scratch / "cube.stl"
                _cube_stl(cube)
                command = [sys.executable, "-B", "-X", "utf8", str(base_scripts / "slice_check.py"), str(cube), "--json"]
                bambu = _verify_command(bambu, command, base_root, 90)
            if node["exists"] and agent not in {"codex", "source"}:
                command = [node["path"], "--input-type=module", "-e", "import 'three'; import 'tsx/esm/api';"]
                node = _verify_command(node, command, root, 20)

    python = figkit_python if agent == "codex" else shell_python
    external = {}
    if agent == "codex":
        external["base"] = _path_record(CLAUDE_ROOT)
    elif agent in {"claude", "kimi"}:
        external["base"] = _path_record(root)
    if agent in {"kimi", "codex"}:
        external["figkit"] = _path_record(FIGKIT_ROOT)
    if agent != "source":
        for name in ["cad", "img2threejs", "dfam-check", "bambu-labs", "gcode"]:
            external[name] = _path_record(root.parent / name)

    runtime_ok = _runtime_ok(uv) if uv["exists"] else _runtime_ok(shell_python, BASE_MODULES)
    capability = [
        _capability("progressive_entry", [root / name for name in ENTRY_FILES]),
        _capability("telemetry", [scripts / "efficiency.py"]),
        _capability("base", [base_scripts / name for name in BASE_FILES], runtime_ok),
        _capability("blender", [base_scripts / "blender_run.py", base_scripts / "blender_kit.py"], _runtime_ok(blender)),
        _capability("reference", [base_scripts / name for name in
                     ["compare_ref.py", "ref_zoom.py", "sharp_frames.py", "views_sheet.py"]], runtime_ok),
        _capability("fit_and_slice", [base_scripts / "check_fit.py", base_scripts / "slice_check.py"], _runtime_ok(bambu)),
    ]
    if agent == "codex":
        capability.append(_capability(
            "cad", [root / "task-packs/cad.md", base_scripts / "bd_kit.py",
                    base_root / "reference/model-code-rules.md", scripts / "spec_check.py"],
            runtime_ok, note="offline build123d and explicit STEP/STL export",
        ))
    else:
        capability.extend([
            _capability("cad", [scripts / "bd_kit.py", root.parent / "cad"], runtime_ok,
                        directory_paths=(root.parent / "cad",)),
            _capability("threejs", [scripts / "threejs_to_stl.mjs", root.parent / "img2threejs"],
                        _runtime_ok(node), directory_paths=(root.parent / "img2threejs",)),
        ])
    if agent == "codex":
        metrology = _runtime_ok(python, METROLOGY_MODULES)
        slice_status = _runtime_ok(bambu)
        printable_status = _runtime_ok(pinned, PRINTABLE_MODULES)
        printable_blender_status = _runtime_ok(printable_blender)
        if printable_blender_status is False or printable_status is False:
            printable_status = False
        elif printable_blender_status is None:
            printable_status = None
        if slice_status is False or metrology is False:
            print_settings_status = False
        elif slice_status is None or metrology is None:
            print_settings_status = None
        else:
            print_settings_status = True
        capability.extend([
            _capability("metrology", [scripts / "spec_check.py"], metrology),
            _capability("strength", [scripts / "strength_check.py"], metrology),
            _capability("geometry", [scripts / "geo_report.py"], metrology),
            _capability("print_settings", [scripts / "print_settings.py", scripts / "print_keys.json"], print_settings_status),
            _capability("recipes", [scripts / "find_recipe.py", scripts / "recipe_index.json"]),
            _capability("stages", [scripts / "run_stage.py", SHARED_STAGE_RUNNER]),
            _capability("prepare_for_print",
                        [scripts / name for name in ["prepare_for_print.py", "printable_mcp.py",
                                                    "printable_runtime.py", "printable_worker.py"]],
                        printable_status),
        ])
    if agent == "kimi":
        capability.append(_capability("stages", [SHARED_STAGE_RUNNER]))
    if figkit_python is not None:
        capability.append(_capability(
            "figkit", [FIGKIT_ROOT / "figkit" / name for name in ["sculpt.py", "mesh_io.py", "check_stl.py"]],
            _runtime_ok(figkit_python, FIGKIT_MODULES),
        ))

    if agent == "source":
        for item in capability:
            if item["id"] in {"cad", "threejs"}:
                item["status"] = "not_applicable"
                item["note"] = "source tree is not an agent installation with sibling skills"
    routes = _route_links(root, ENTRY_FILES) if agent in {"codex", "kimi", "source", "claude"} else None
    if routes and not routes["ok"]:
        missing.extend(f"{item['from']} -> {item['target']}" for item in routes["missing"])
    optional_routes = {}
    if agent == "codex":
        for name in ["cad", "img2threejs", "dfam-check", "bambu-labs", "gcode"]:
            target = root.parent / name / "SKILL.md"
            optional_routes[name] = {
                "status": "unverified" if target.is_file() else "unavailable",
                "path": str(target),
                "reason": "optional sibling skill is not probed" if target.is_file() else "sibling SKILL.md missing",
            }
        base_entry = base_root / "SKILL.md"
        external["base"]["entry_sha256"] = _sha256(base_entry) if base_entry.is_file() else None
    if "figkit" in external:
        external["figkit"]["version"] = FIGKIT_ROOT.name
    entry = root / "SKILL.md"
    components = {"skill": root}
    if agent == "codex":
        components.update({"base": base_root, "printable": HOME / ".codex/toolkits/printable"})
    if agent in {"codex", "kimi"}:
        components["figkit"] = FIGKIT_ROOT
    warnings = [item["id"] + ": " + item["status"] for item in capability
                if item["status"] in {"missing", "degraded", "unverified"}]
    return {
        "schema": 1,
        "agent": agent,
        "read_only": not probe,
        "root": str(root),
        "platform": platform.platform(),
        "core_ok": not missing,
        "missing_required": missing,
        "runtimes": {"shell_python": shell_python, "python": python, "pinned_python": pinned, "figkit_python": figkit_python,
                     "blender": blender, "printable_blender": printable_blender, "bambu_studio": bambu,
                     "node": node, "uv": uv},
        "external": external,
        "capabilities": capability,
        "routes": routes,
        "optional_routes": optional_routes,
        "skill_version": _bundle_fingerprint(components),
        "skill_entry_sha256": _sha256(entry) if entry.is_file() else None,
        "warnings": warnings,
    }


def _api_inventory(root: Path, subdir: str = "scripts") -> tuple[dict, list[str]]:
    inventory = {}
    errors = []
    for path in sorted((root / subdir).glob("*.py")):
        if path.name.startswith("test_") or path.name == "printable_worker.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError) as error:
            errors.append(f"{path}: {error}")
            continue
        names = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                names.append(node.name)
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                names.append(node.name)
        inventory[path.name] = sorted(set(names))
    return inventory, errors


def _check_map(vault: Path) -> dict:
    map_path = vault / MAP_REL
    if not map_path.is_file():
        return {"ok": False, "errors": [f"missing map: {map_path}"], "inventory": {}}
    text = map_path.read_text(encoding="utf-8-sig")
    errors = []
    inventory = {}
    for label, root, subdir in [("base", CLAUDE_ROOT, "scripts"), ("codex", CODEX_ROOT, "scripts"), ("figkit", FIGKIT_ROOT / "figkit", ".")]:
        modules, parse_errors = _api_inventory(root, subdir)
        errors.extend(parse_errors)
        omitted = []
        for module, names in modules.items():
            if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(module) + r"(?![A-Za-z0-9_])", text):
                omitted.append(module)
            for name in names:
                if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text):
                    omitted.append(f"{module}:{name}")
        inventory[label] = {"modules": len(modules), "public_names": sum(len(v) for v in modules.values()), "omitted": omitted}
        errors.extend(f"map omitted {label}:{name}" for name in omitted)
    return {"ok": not errors, "errors": errors, "inventory": inventory}


def _check_wikilinks(vault: Path) -> dict:
    files = [
        vault / "00 Индекс.md", vault / "Правила памяти.md", vault / "Проекты/3D-моделирование.md",
        vault / "Журнал/2026-11-26.md", vault / "Журнал/2026-11-27.md", vault / MAP_REL,
    ]
    missing = []
    for path in files:
        if not path.is_file():
            missing.append({"file": str(path), "target": None, "error": "file missing"})
            continue
        text = path.read_text(encoding="utf-8-sig")
        for link in re.findall(r"\[\[([^\]]+)\]\]", text):
            raw = link.split("|")[0].split("#")[0].strip()
            if not raw or raw.endswith(".base") or raw == "вики-ссылки":
                continue
            rel = raw if raw.endswith(".md") else raw + ".md"
            if not (vault / rel).exists() and not (path.parent / rel).exists():
                missing.append({"file": path.relative_to(vault).as_posix(), "target": raw})
    return {"ok": not missing, "errors": missing}


def _recipe_status() -> dict:
    script = CODEX_ROOT / "scripts/find_recipe.py"
    stored_path = script.with_name("recipe_index.json")
    if not script.is_file() or not stored_path.is_file():
        return {"ok": False, "error": "find_recipe.py or recipe_index.json missing"}
    module = types.ModuleType("health_find_recipe")
    module.__file__ = str(script)
    previous_dont_write = sys.dont_write_bytecode
    script_dir = str(script.parent)
    sys.path.insert(0, script_dir)
    sys.dont_write_bytecode = True
    try:
        exec(compile(script.read_text(encoding="utf-8-sig"), str(script), "exec"), module.__dict__)
        fresh = module.build_index()
        stored = json.loads(stored_path.read_text(encoding="utf-8"))
        fresh_counts = {"files": len(fresh["files"]), "entries": sum(len(item["entries"]) for item in fresh["files"])}
        stored_counts = {"files": len(stored["files"]), "entries": sum(len(item["entries"]) for item in stored["files"])}
        return {"ok": stored == fresh, "stored": stored_counts, "current": fresh_counts,
                "fix": "python -X utf8 scripts/find_recipe.py --build"}
    except Exception as error:
        return {"ok": False, "error_type": type(error).__name__, "error": str(error)}
    finally:
        sys.dont_write_bytecode = previous_dont_write
        if script_dir in sys.path:
            sys.path.remove(script_dir)


def _selected_files(root: Path) -> set[str]:
    selected = set()
    if not root.is_dir():
        return selected
    folders = ("scripts", "reference", "references", "task-packs")
    paths = [*root.iterdir()]
    for folder in folders:
        paths.extend((root / folder).rglob("*"))
    for path in paths:
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in {"tests", "docs", "__pycache__", ".pytest_cache", ".git", "node_modules"} for part in rel.parts):
            continue
        if ".bak" in path.name:
            continue
        if rel.parts[0] in folders or rel.name in {
            "SKILL.md", "START.md", "package.json", "package-lock.json", "pytest.ini",
        }:
            selected.add(rel.as_posix())
    return selected


def _copy_drift() -> dict:
    roots = _roots()
    files = {name: _selected_files(root) for name, root in roots.items()}
    union = sorted(set().union(*files.values()))
    same = 0
    different = []
    missing = []
    records = []
    for rel in union:
        hashes = {name: _sha256(root / rel) if rel in files[name] else None for name, root in roots.items()}
        normalized = {
            name: _content_sha256(root / rel) if hashes[name] is not None else None
            for name, root in roots.items()
        }
        records.append({"path": rel, "sha256": hashes, "content_sha256": normalized})
        present = [value for value in hashes.values() if value]
        if len(set(present)) > 1:
            different.append({"path": rel, "sha256": hashes})
        if len(present) < len(roots):
            missing.append({"path": rel, "present": {name: value is not None for name, value in hashes.items()}})
        elif len(set(present)) == 1:
            same += 1
    health = {name: _sha256(root / "scripts/skill_health.py") if (root / "scripts/skill_health.py").is_file() else None
              for name, root in roots.items()}
    return {
        "same": same,
        "files": records,
        "different": different,
        "missing": missing,
        "health_script": health,
        "health_script_in_sync": len(set(health.values())) == 1 and None not in health.values(),
    }


def _content_sha256(path: Path) -> str:
    data = path.read_bytes()
    if path.suffix in {".md", ".py", ".mjs", ".json", ".txt", ".ini", ".yaml", ".toml"}:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _verify_copies(records: list[dict], manifest: dict) -> dict:
    errors = []
    if manifest.get("schema") != 1 or not isinstance(manifest.get("exceptions"), dict):
        return {"ok": False, "errors": ["invalid copy manifest schema"], "files": []}
    exceptions = manifest["exceptions"]
    result = []
    for record in records:
        rel = record["path"]
        hashes = record["content_sha256"]
        rule = exceptions.get(rel)
        role = "shared"
        reason = "same content in every installation"
        if rule is not None:
            if not isinstance(rule, dict):
                errors.append(f"{rel}: invalid copy rule")
                continue
            role, reason = rule.get("role"), rule.get("reason")
            valid = role in {"adapted", "codex-only", "kimi-only", "base-only", "generated"} and bool(reason)
            present = {name for name, digest in hashes.items() if digest}
            required = {"codex-only": {"codex"}, "kimi-only": {"kimi"},
                        "base-only": {"source", "claude", "kimi"}}
            if role == "generated":
                valid = (valid and rel == "scripts/recipe_index.json" and present == {"codex"}
                         and rule.get("present") == ["codex"])
            else:
                valid = (valid and hashes == rule.get("content_sha256")
                         and (role not in required or present == required[role]))
            if not valid:
                errors.append(f"{rel}: copy rule or content changed")
        elif None in hashes.values() or len(set(hashes.values())) != 1:
            errors.append(f"{rel}: copies differ without a matching manifest entry")
        result.append({**record, "role": role, "reason": reason})
    for rel in sorted(exceptions.keys() - {record["path"] for record in records}):
        errors.append(f"{rel}: all copies missing")
    return {"ok": not errors, "errors": errors, "files": result}


def _copy_manifest_status(records: list[dict]) -> dict:
    try:
        manifest = json.loads(COPY_MANIFEST.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        return {"ok": False, "errors": [f"copy manifest: {error}"], "files": []}
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": ["invalid copy manifest object"], "files": []}
    return _verify_copies(records, manifest)


def _shared_stage_status() -> dict:
    codex = CODEX_ROOT / "scripts/run_stage.py"
    shared = SHARED_STAGE_RUNNER
    shim = shared.with_suffix(".cmd")
    if not codex.is_file() or not shared.is_file() or not shim.is_file():
        return {"ok": False, "codex": str(codex), "shared": str(shared), "shim": str(shim)}
    codex_hash = _sha256(codex)
    shared_hash = _sha256(shared)
    return {"ok": codex_hash == shared_hash, "codex": str(codex), "shared": str(shared),
            "shim": str(shim), "sha256": {"codex": codex_hash, "shared": shared_hash}}


def _startup_status(vault: Path) -> dict:
    files = STARTUP_FILES + [vault / "00 Индекс.md", vault / "Проекты/3D-моделирование.md"]
    result = {}
    for path in files:
        text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
        result[str(path)] = "3D-контекст.md" in text and "START.md" in text
    for root in _roots().values():
        for rel in ENTRY_FILES:
            result[str(root / rel)] = (root / rel).is_file()
        skill = root / "SKILL.md"
        text = skill.read_text(encoding="utf-8-sig") if skill.is_file() else ""
        result[str(skill) + "::router"] = all(marker in text for marker in (
            "3D-контекст.md", "START.md", "task-packs/core.md"))
        start = root / "START.md"
        text = start.read_text(encoding="utf-8-sig") if start.is_file() else ""
        result[str(start) + "::contract"] = "3d-tool-result/v1" in text and all(
            name in text for name in TASK_PACKS)
        result[str(start) + "::context"] = all(
            marker in text for marker in ("Stable prefix", "Dynamic tail", "Checkpoint"))
        core = root / "task-packs/core.md"
        core_text = core.read_text(encoding="utf-8-sig") if core.is_file() else ""
        result[str(core) + "::context"] = "Stable prefix" in core_text and "dynamic tail" in core_text
    return result


def _run_doctor(root: Path) -> dict:
    script = root / "scripts/skill_health.py"
    agent = _detect_agent(root)
    if not script.is_file():
        return {"agent": agent, "ok": False, "error": f"missing {script}"}
    try:
        run = subprocess.run(
            [sys.executable, "-X", "utf8", str(script), "doctor", "--json"], capture_output=True,
            text=True, encoding="utf-8", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"agent": agent, "ok": False, "error_type": type(error).__name__, "error": str(error)}
    try:
        value = json.loads(run.stdout)
        if not isinstance(value, dict) or not isinstance(value.get("core_ok"), bool) or "agent" not in value:
            raise ValueError("doctor returned an invalid report")
    except ValueError as error:
        detail = run.stderr[-1000:] or run.stdout[-1000:] or str(error)
        return {"agent": agent, "ok": False, "returncode": run.returncode, "error": detail}
    return {"agent": value["agent"], "ok": run.returncode == 0 and value["core_ok"], "report": value}


def _audit(vault: Path) -> dict:
    errors = []
    warnings = []
    doctors = {name: _run_doctor(root) for name, root in _roots().items()}
    errors.extend(f"doctor {name}: {item.get('error', 'core missing')}" for name, item in doctors.items() if not item["ok"])
    for name, item in doctors.items():
        for entry in item.get("report", {}).get("capabilities", []):
            if entry["status"] in {"missing", "degraded"}:
                warnings.append(f"doctor {name}: {entry['id']}: {entry['status']}")
    map_status = _check_map(vault)
    errors.extend(map_status["errors"])
    links = _check_wikilinks(vault)
    errors.extend(f"wikilink: {item}" for item in links["errors"])
    recipes = _recipe_status()
    if not recipes["ok"]:
        errors.append(f"recipe index stale: {recipes}")
    drift = _copy_drift()
    if not drift["health_script_in_sync"]:
        errors.append("skill_health.py differs between installations")
    manifest = _copy_manifest_status(drift["files"])
    errors.extend(manifest["errors"])
    drift["files"] = manifest["files"]
    shared_stage = _shared_stage_status()
    if not shared_stage["ok"]:
        errors.append("shared run_stage.py is missing or differs from the Codex copy")
    if drift["different"] or drift["missing"]:
        warnings.append(f"copy differences: {len(drift['different'])} different, {len(drift['missing'])} partially missing")
    startup = _startup_status(vault)
    errors.extend(f"startup check failed: {path}" for path, ok in startup.items() if not ok)
    return {
        "schema": 1,
        "read_only": True,
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "doctors": doctors,
        "map": map_status,
        "wikilinks": links,
        "recipe_index": recipes,
        "shared_stage_runner": shared_stage,
        "copy_drift": drift,
        "copy_manifest": {"ok": manifest["ok"], "errors": manifest["errors"]},
        "startup_links": startup,
    }


def _run(command: list[str], cwd: Path, timeout: int) -> dict:
    try:
        run = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        return {"command": command, "cwd": str(cwd), "returncode": run.returncode,
                "stdout": run.stdout[-20000:], "stderr": run.stderr[-10000:]}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"command": command, "cwd": str(cwd), "returncode": 127, "stdout": "", "stderr": str(error)}


def _tests(root: Path, agent: str, include_figkit: bool, timeout: int) -> dict:
    runs = []
    if agent == "codex":
        scripts = root / "scripts"
        modules = sorted(path.stem for path in scripts.glob("test_*.py") if path.name != "test_prepare_for_print.py")
        skill_python = FIGKIT_PYTHON if FIGKIT_PYTHON.is_file() else Path(sys.executable)
        runs.append({"label": "common", **_run(
            [str(skill_python), "-X", "utf8", "-m", "unittest", *modules], scripts, timeout)})
        if PRINTABLE_PYTHON.is_file():
            runs.append({"label": "printable", **_run(
                [str(PRINTABLE_PYTHON), "-X", "utf8", "-m", "unittest", "test_prepare_for_print"], scripts, timeout)})
        else:
            runs.append({"label": "printable", "command": [str(PRINTABLE_PYTHON), "-m", "unittest", "test_prepare_for_print"],
                         "returncode": 127, "stdout": "", "stderr": "pinned printable Python missing"})
    else:
        tests = root / "tests"
        if not tests.is_dir() and agent == "source":
            tests = root.parent / "tests"
        requirements = root / "scripts/requirements.txt"
        uv = _find_uv()
        if not tests.is_dir() or not requirements.is_file() or not uv["exists"]:
            runs.append({"command": [], "returncode": 127, "stdout": "", "stderr": "tests, requirements or offline uv missing"})
        else:
            with tempfile.TemporaryDirectory(prefix="3d-skill-tests-") as temp:
                targets = [str(tests)]
                if agent == "source":
                    targets.append(str(root / "scripts/test_skill_health.py"))
                command = [
                    uv["path"], "run", "--offline", "--no-project", "--python", "3.13",
                    "--with-requirements", str(requirements), "--with", "pytest", "--with", "rtree",
                    "--with", "build123d", "--with", "duckdb", "python", "-m", "pytest",
                    "-p", "no:cacheprovider", "--basetemp", temp, *targets,
                ]
                runs.append(_run(command, root, timeout))
    if include_figkit:
        runs.append({"label": "figkit", **_run(
            [str(FIGKIT_PYTHON), "-X", "utf8", "-m", "unittest", "discover", "-s",
             str(FIGKIT_ROOT / "tests"), "-p", "test_*.py"], FIGKIT_ROOT, timeout)})
    return {"schema": 1, "agent": agent, "ok": all(item["returncode"] == 0 for item in runs), "runs": runs}


def _test_counts(report: dict) -> dict:
    counts = {}
    for run in report["runs"]:
        output = run.get("stderr", "") + "\n" + run.get("stdout", "")
        summary = re.search(r"(?m)^Ran (\d+) tests? in ", output)
        skipped = re.search(r"\bskipped=(\d+)", output)
        if run.get("label") and run["returncode"] == 0 and summary:
            counts[run["label"]] = {"run": int(summary[1]), "skipped": int(skipped[1]) if skipped else 0}
    return counts


def _measure_startup(vault: Path, root: Path) -> dict:
    from efficiency import measure

    common = [vault / item for item in (
        "00 Индекс.md", "Профиль.md", "Правила памяти.md", "Проекты/3D-моделирование/3D-контекст.md")]
    files = common + [HOME / ".codex/AGENTS.md", root / "SKILL.md", root / "START.md", root / "task-packs/core.md"]
    missing = [str(path) for path in files if not path.is_file()]
    if missing:
        return {"ok": False, "missing": missing}
    result = measure([str(path) for path in files])
    return {"ok": True, **result["totals"]}


def _codemap_counts(path: Path, test_counts: dict, startup: dict, update: bool,
                    inventory_root: Path | None = None) -> bool:
    if not path.is_file() or not startup["ok"] or set(test_counts) != {"common", "printable", "figkit"}:
        return False
    rows = ["| Набор | Запущено | Пропущено |", "| --- | ---: | ---: |"]
    for name in ("common", "printable", "figkit"):
        counts = test_counts[name]
        rows.append(f"| {name} | {counts['run']} | {counts['skipped']} |")
    inventory = []
    if inventory_root is not None:
        scripts = sorted((inventory_root / "scripts").glob("*.py"))
        if not scripts:
            return False
        inventory = ["", "| Канонический скрипт | Строк |", "| --- | ---: |"]
        for script in scripts:
            length = len(script.read_text(encoding="utf-8-sig").splitlines())
            inventory.append(f"| {script.name} | {length} |")
    block = "\n".join([
        CODEMAP_START, *rows, *inventory, "",
        f"Обязательный старт - {startup['files']} файлов, {startup['bytes']} байт, "
        f"{startup['tokens_est']} tokens_est.", CODEMAP_END,
    ])
    text = path.read_text(encoding="utf-8")
    pattern = re.escape(CODEMAP_START) + r"[\s\S]*?" + re.escape(CODEMAP_END)
    found = re.findall(pattern, text)
    if found == [block]:
        return True
    if not update or len(found) > 1:
        return False
    if not found and (CODEMAP_START in text or CODEMAP_END in text):
        return False
    if found:
        text = re.sub(pattern, lambda _: block, text)
    else:
        lines = text.splitlines(keepends=True)
        text = lines[0].rstrip() + "\n\n" + block + "\n\n" + "".join(lines[1:]).lstrip()
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


def _overlay_paths(root: Path) -> set[str]:
    shared = {"scripts/efficiency.py", "scripts/skill_health.py", "scripts/test_skill_health.py"}
    managed = _selected_files(root) | {p.relative_to(root).as_posix() for p in (root / "agents").glob("*.yaml")}
    return {rel for rel in managed - shared if rel != "scripts/recipe_index.json"}


def _overlay_status(installed: Path, source: Path) -> dict:
    expected = _overlay_paths(installed)
    available = _overlay_paths(source)
    missing = sorted(expected - available)
    extra = sorted(available - expected)
    different = sorted(rel for rel in expected & available
                       if _content_sha256(installed / rel) != _content_sha256(source / rel))
    return {"ok": bool(expected) and not (missing or extra or different),
            "missing": missing, "extra": extra, "different": different}


def _release(root: Path, vault: Path, timeout: int, write_codemap: bool,
             expected_manifest: str | None = None) -> dict:
    doctor = _doctor(root, "codex", probe=True)
    audit = _audit(vault)
    test_report = _tests(root, "codex", True, timeout)
    counts = _test_counts(test_report)
    startup = _measure_startup(vault, root)
    overlay = _overlay_status(root, CODEX_OVERLAY)
    kimi = audit["doctors"]["kimi"]
    manifest_hash = _sha256(COPY_MANIFEST) if COPY_MANIFEST.is_file() else None
    checks = {
        "canonical_codex_bundle": overlay["ok"],
        "kimi_routes": bool(kimi.get("report", {}).get("routes", {}).get("ok")),
        "manifest_reviewed_hash": expected_manifest is None or expected_manifest.casefold() == manifest_hash,
        "required_files": doctor["core_ok"], "routes": doctor["routes"]["ok"],
        "runtime": not doctor["warnings"], "recipe_index": audit["recipe_index"]["ok"],
        "copies": audit["copy_manifest"]["ok"] and audit["copy_drift"]["health_script_in_sync"],
        "tests": test_report["ok"] and set(counts) == {"common", "printable", "figkit"},
        "startup": startup["ok"], "audit": audit["ok"],
    }
    update = write_codemap and all(checks.values())
    checks["codemap"] = _codemap_counts(root / "CODEMAP.md", counts, startup, update)
    checks["canonical_codemap"] = _codemap_counts(SOURCE_ROOT.parent / "docs/CODEMAP.md",
                                                  counts, startup, update, SOURCE_ROOT)
    return {
        "schema": 1, "agent": "codex", "ok": all(checks.values()), "checks": checks,
        "counts": counts, "startup": startup, "route_status": doctor["routes"],
        "bundle_version": doctor["skill_version"], "canonical_codex_bundle": overlay,
        "copy_manifest_sha256": manifest_hash, "golden_gate": "separate: skill_health.py golden",
        "optional_routes": doctor["optional_routes"], "runtime_warnings": doctor["warnings"],
        "audit_errors": audit["errors"],
        "failed_test_runs": [run for run in test_report["runs"] if run["returncode"] != 0],
    }


def _golden_gate(agents: list[str], out: Path, timeout: int) -> dict:
    repo = SOURCE_ROOT.parent
    harness = repo / "tests/golden_3d.py"
    uv = _find_uv()
    if not harness.is_file() or not uv["exists"]:
        return {"ok": False, "error": "golden harness or offline uv unavailable", "agents": {}}
    reports = {}
    for agent in agents:
        base = CLAUDE_ROOT if agent == "codex" else KIMI_ROOT
        command = [uv["path"], "run", "--offline", "--no-project", "--python", "3.13",
                   "--with-requirements", str(base / "scripts/requirements.txt"),
                   "--with", "rtree", "--with", "build123d", "--with", "duckdb",
                   "python", "-B", "-X", "utf8", str(harness), "--agent", agent, "--out", str(out)]
        run = _run(command, repo, timeout)
        try:
            result = json.loads(run["stdout"].splitlines()[-1])
        except (ValueError, IndexError):
            result = {"error": (run["stderr"] or run["stdout"])[-2000:]}
        reports[agent] = {**result, "returncode": run["returncode"],
                          "ok": run["returncode"] == 0 and result.get("passed") == result.get("total") == 6}
    return {"schema": 1, "ok": all(report["ok"] for report in reports.values()), "agents": reports}


def _print_doctor(report: dict) -> None:
    mode = "read-only inventory" if report.get("read_only", True) else "runtime probe"
    print(f"{report['agent']}: core={'OK' if report['core_ok'] else 'FAIL'}; {mode}")
    for item in report["capabilities"]:
        print(f"  {item['status']:9} {item['id']}")
    for name, route in report.get("optional_routes", {}).items():
        print(f"  optional {name}: {route['status']} ({route['reason']})")
    for name, item in report["runtimes"].items():
        if item:
            status = ("MISSING" if not item["exists"] else "ERROR" if item.get("error")
                      else "OK" if item.get("verified") else "FOUND")
            print(f"  runtime {name}: {status} {item.get('path') or ''}")
            if item.get("error"):
                print(f"    {item['error']}")
    if report["missing_required"]:
        print("missing required:")
        for path in report["missing_required"]:
            print("  " + path)


def _print_audit(report: dict) -> None:
    print(f"audit: {'OK' if report['ok'] else 'FAIL'}; read-only")
    print(f"  doctors: {sum(item['ok'] for item in report['doctors'].values())}/{len(report['doctors'])}")
    print(f"  map API: {'OK' if report['map']['ok'] else 'FAIL'}")
    print(f"  wikilinks: {'OK' if report['wikilinks']['ok'] else 'FAIL'}")
    print(f"  recipe index: {'OK' if report['recipe_index']['ok'] else 'STALE'}")
    print(f"  shared stage runner: {'OK' if report['shared_stage_runner']['ok'] else 'DIFFER'}")
    print(f"  health script copies: {'OK' if report['copy_drift']['health_script_in_sync'] else 'DIFFER'}")
    print(f"  copy manifest: {'OK' if report['copy_manifest']['ok'] else 'FAIL'}")
    print(f"  copy differences: {len(report['copy_drift']['different'])}; partial missing: {len(report['copy_drift']['missing'])}")
    for error in report["errors"]:
        print("ERROR " + error)
    for warning in report["warnings"]:
        print("WARN " + warning)


def _print_tests(report: dict) -> None:
    print(f"tests {report['agent']}: {'OK' if report['ok'] else 'FAIL'}")
    for item in report["runs"]:
        print(f"  exit={item['returncode']} cwd={item.get('cwd', '')}")
        print("  " + " ".join(item.get("command", [])))
        output = (item.get("stdout", "") + item.get("stderr", "")).strip()
        if output:
            print(output[-4000:])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Health, audit and tests for local 3D skills")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ["doctor", "audit", "test", "release", "golden"]:
        command = sub.add_parser(name)
        command.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
        command.add_argument("--agent", choices=["claude", "kimi", "codex", "source", "unknown"])
        command.add_argument("--json", action="store_true")
        if name == "doctor":
            command.add_argument("--strict", action="store_true",
                                 help="fail when any capability is unavailable or unverified")
            command.add_argument("--probe", action="store_true",
                                 help="test local runtimes and slice a temporary cube (uv can update its offline cache)")
        elif name in {"audit", "release"}:
            command.add_argument("--vault", type=Path, default=HOME / "Documents/memory/ClaudeMemory")
            if name == "release":
                command.add_argument("--write-codemap", action="store_true")
                command.add_argument("--expected-manifest-sha256", help="pin the separately reviewed copy manifest")
                command.add_argument("--timeout", type=int, default=1800)
        elif name == "golden":
            command.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "3d-skill-golden")
            command.add_argument("--timeout", type=int, default=1800)
        else:
            command.add_argument("--figkit", action="store_true")
            command.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    agent = args.agent or _detect_agent(root)
    if args.command == "doctor":
        report = _doctor(root, agent, probe=args.probe)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_doctor(report)
        return 0 if report["core_ok"] and (not args.strict or not report["warnings"]) else 1
    if args.command == "audit":
        report = _audit(args.vault.resolve())
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_audit(report)
        return 0 if report["ok"] else 1
    if args.command == "golden":
        if args.agent not in {None, "codex", "kimi"}:
            parser.error("golden supports codex and kimi")
        report = _golden_gate([args.agent] if args.agent else ["codex", "kimi"], args.out.resolve(), args.timeout)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    if args.command == "release":
        if agent != "codex":
            parser.error("release requires a Codex installation; use test and audit for other roots")
        report = _release(root, args.vault.resolve(), args.timeout, args.write_codemap,
                          args.expected_manifest_sha256)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"release: {'OK' if report['ok'] else 'FAIL'}")
            for check, ok in report["checks"].items():
                print(f"  {check}: {'OK' if ok else 'FAIL'}")
        return 0 if report["ok"] else 1
    report = _tests(root, agent, args.figkit, args.timeout)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_tests(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
