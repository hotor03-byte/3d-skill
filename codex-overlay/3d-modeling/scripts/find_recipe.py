"""Каталог своих приёмов: поиск по функциям и заголовкам уже проверенных скриптов.

Зачем: не писать заново то, что уже сделано. Индексирует функции Python (имя + первая строка
docstring) и заголовки Markdown в четырёх местах: BASE 3d-print-bambu, навык Codex 3d-modeling,
figkit 5.2.0, свои проекты Documents/3D. Поиск понимает русские запросы («защёлка», «резьба»,
«петля») через словарь синонимов к английским именам функций.

Запуск (только стандартная библиотека, любой Python 3.10+):
    python find_recipe.py защёлка                 # поиск, индекс обновляется автоматически
    python find_recipe.py резьба петля -n 15      # несколько слов = ИЛИ, больше выдачи
    python find_recipe.py зазор --budget 1200     # короткие snippets в пределах tokens_est
    python find_recipe.py --build                 # полная пересборка индекса
    python find_recipe.py --json запрос           # прежний JSON-массив
    python find_recipe.py --record-verified src/kitchen.py:64

Индекс: recipe_index.json рядом со скриптом. Обычный поиск переиндексирует только изменившиеся
файлы по mtime/size; --build перечитывает всё и обновляет SHA-256.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from efficiency import compact_json, count_tokens, evidence_fields

ROOTS = [
    Path(r"C:/Users/user/.claude/skills/3d-print-bambu"),
    Path(r"C:/Users/user/.codex/skills/3d-modeling"),
    Path(r"C:/Users/user/.codex/toolkits/figurine-from-reference/5.2.0"),
    Path(r"C:/Users/user/Documents/3D"),
]
SKIP_DIRS = {".venv", "__pycache__", "node_modules", ".git", "fixtures", "tests", "tmp"}
MAX_DEPTH = 4
INDEX_VERSION = 2

SYNONYMS = {
    "защёлка": ["snap", "latch", "clip"], "защелка": ["snap", "latch", "clip"],
    "резьба": ["thread", "screw"], "винт": ["screw", "thread"],
    "петля": ["hinge", "joint"], "шарнир": ["hinge", "joint", "sweep"],
    "зазор": ["clearance", "gap"], "посадка": ["fit", "clearance"],
    "скругление": ["fillet", "round", "smooth"], "фаска": ["chamfer"],
    "ребро": ["rib", "edge"], "стенка": ["wall", "thicken", "shell"],
    "отверстие": ["hole", "drill"], "дырка": ["hole"],
    "текстура": ["texture", "fluted", "wool"], "гравировка": ["engrave", "emboss"],
    "надпись": ["text", "label", "engrave"], "буква": ["text", "font"],
    "подставка": ["base", "stand", "pedestal"], "постамент": ["base", "pedestal"],
    "сечение": ["section", "slice"], "срез": ["section", "slice"],
    "оболочка": ["shell", "component", "island"], "утолщение": ["thicken", "solidify"],
    "сглаживание": ["smooth", "remesh"], "лепка": ["sdf", "sculpt"],
    "прививка": ["graft"], "пересадка": ["graft"], "голова": ["head", "graft"],
    "рендер": ["render", "view"], "вид": ["view", "render"], "картинка": ["render", "image"],
    "раскладка": ["plate", "layout"], "стол": ["plate", "bed", "fit"],
    "масса": ["grams", "mass", "weight"], "вес": ["grams", "mass", "weight"],
    "проверка": ["check", "verify", "validate"], "замкнутость": ["watertight", "manifold"],
    "прочность": ["strength", "stress", "load"], "нагрузка": ["load", "strength", "force"],
    "размер": ["bbox", "extents", "spec", "measure"], "измерение": ["measure", "spec", "section"],
    "фото": ["image", "ref", "photo"], "референс": ["ref", "reference"],
    "силуэт": ["silhouette", "mask"], "контур": ["contour", "profile", "silhouette"],
    "сравнение": ["compare", "similarity", "diff"], "похоже": ["compare", "similarity"],
    "волосы": ["hair", "strand", "wool"], "шерсть": ["wool", "fur"],
    "кисть": ["paw", "hand"], "лапа": ["paw"], "шлем": ["helmet"],
    "корзина": ["basket", "weave"], "поза": ["pose"], "наковальня": ["anvil"],
    "труба": ["tube", "pipe"], "переходник": ["adapter", "tube"],
    "крышка": ["lid", "cap"], "коробка": ["box", "case"], "органайзер": ["organizer", "tray"],
    "поддержки": ["support"], "слайсер": ["slice", "slicer", "gcode"],
    "печать": ["print", "plate", "slice"], "сопло": ["nozzle"],
    "ремонт": ["repair", "fix", "heal"], "булевы": ["boolean", "manifold"],
    "зеркало": ["mirror"], "ориентация": ["orient", "up_axis"],
    "память": ["grid_budget", "chunked", "memory"], "сетка": ["mesh", "grid"],
}


def iter_files(root: Path):
    if not root.exists():
        return
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix not in (".py", ".md"):
            continue
        rel = p.relative_to(root)
        if len(rel.parts) > MAX_DEPTH or any(d in SKIP_DIRS for d in rel.parts):
            continue
        if ".bak" in p.name or p.name.startswith("test_") or rel == Path("CODEMAP.md"):
            continue
        yield p


def index_python(path: Path) -> list[dict]:
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return []
    entries = []
    mod_doc = ast.get_docstring(tree)
    if mod_doc:
        entries.append({"kind": "module", "name": path.stem, "line": 1, "end_line": 1,
                        "text": mod_doc.strip().splitlines()[0][:200]})
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name.startswith("_"):
                continue
            doc = ast.get_docstring(node) or ""
            entries.append({"kind": "class" if isinstance(node, ast.ClassDef) else "func",
                            "name": node.name, "line": node.lineno,
                            "end_line": getattr(node, "end_lineno", None) or node.lineno,
                            "text": doc.strip().splitlines()[0][:200] if doc else ""})
    return entries


def index_markdown(path: Path) -> list[dict]:
    entries = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    headings = []
    for i, line in enumerate(lines, 1):
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            headings.append((i, m.group(2).strip()[:120]))
    for pos, (line, name) in enumerate(headings):
        end_line = headings[pos + 1][0] - 1 if pos + 1 < len(headings) else len(lines)
        entries.append({"kind": "md", "name": name, "line": line,
                        "end_line": max(line, end_line), "text": ""})
    return entries


def file_signature(path: Path) -> dict:
    stat = path.stat()
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return {"mtime_ns": stat.st_mtime_ns, "size": stat.st_size, "sha256": hasher.hexdigest()}


def reusable_record(previous: dict | None, path: Path) -> bool:
    if not previous or not previous.get("signature", {}).get("sha256"):
        return False
    stat = path.stat()
    signature = previous["signature"]
    return signature.get("mtime_ns") == stat.st_mtime_ns and signature.get("size") == stat.st_size


def build_index(previous: dict | None = None, force: bool = False) -> dict:
    old_files = {item["path"]: item for item in previous.get("files", [])} if previous else {}
    files = []
    for root in ROOTS:
        for path in iter_files(root):
            raw_path = str(path)
            previous_file = old_files.get(raw_path)
            if not force and reusable_record(previous_file, path):
                files.append(previous_file)
                continue
            entries = index_python(path) if path.suffix == ".py" else index_markdown(path)
            if entries:
                files.append({"path": raw_path, "signature": file_signature(path), "entries": entries})
    return {"version": INDEX_VERSION, "roots": [str(r) for r in ROOTS], "files": files}


def load_index(path: Path, force: bool = False) -> tuple[dict, bool]:
    stored = None
    if path.is_file() and not force:
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = None
    fresh = build_index(stored, force=force)
    changed = fresh != stored
    if changed:
        path.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
    return fresh, changed


def expand_query(words: list[str]) -> set[str]:
    terms: set[str] = set()
    for w in words:
        w = w.lower().replace("ё", "е")
        terms.add(w)
        for key, vals in SYNONYMS.items():
            k = key.replace("ё", "е")
            if w == k or w in k or k in w:
                terms.add(k)
                terms.update(vals)
            elif w in vals:
                terms.add(k)
                terms.update(vals)
    return terms


def name_tokens(name: str) -> list[str]:
    parts = re.split(r"[_\-\s]+", name)
    tokens = []
    for p in parts:
        tokens += re.findall(r"[A-ZА-Я]?[a-zа-яё]+|[A-ZА-Я]+(?![a-zа-я])|\d+", p)
    return [t.lower().replace("ё", "е") for t in tokens if t]


def term_hits(term: str, name: str, text: str, path: str) -> int:
    text = text.replace("ё", "е")
    cyr = bool(re.search(r"[а-я]", term))
    for tok in name_tokens(name):
        if tok == term or (cyr and len(term) >= 5 and tok.startswith(term[:-1] if len(term) >= 6 else term)):
            return 3
    if cyr:
        stem = term[:-1] if len(term) >= 6 else term
        if stem in text:
            return 2
    elif re.search(r"\b" + re.escape(term), text):
        return 2
    if term in path:
        return 1
    return 0


def recent_weights(search_log: Path | None, verified_log: Path | None) -> dict[tuple[str, int], int]:
    weights: dict[tuple[str, int], int] = {}
    if search_log and search_log.is_file():
        with search_log.open("r", encoding="utf-8-sig") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                for hit in event.get("hits", []):
                    key = (str(hit.get("path", "")), int(hit.get("line", 0)))
                    if key[0] and key[1] > 0:
                        weights[key] = max(weights.get(key, 0), 1)
    if verified_log and verified_log.is_file():
        with verified_log.open("r", encoding="utf-8-sig") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                key = (str(event.get("path", "")), int(event.get("line", 0)))
                if key[0] and key[1] > 0:
                    weights[key] = 4
    return weights


def under_project(path: str, project: Path | None) -> bool:
    if not project:
        return False
    try:
        Path(path).resolve().relative_to(project.resolve())
        return True
    except (OSError, ValueError):
        return False


def search(index: dict, words: list[str], limit: int, project: Path | None = None,
           recent: dict[tuple[str, int], int] | None = None) -> list[dict]:
    terms = expand_query(words)
    ranked = []
    seen = set()
    recent = recent or {}
    for f in index["files"]:
        path_l = f["path"].lower()
        for e in f["entries"]:
            name_l = e["name"].lower()
            text_l = e["text"].lower().replace("ё", "е")
            score = 0
            matched = []
            for t in terms:
                value = term_hits(t, name_l, text_l, path_l)
                if value:
                    score += value
                    matched.append(t)
            if not score:
                continue
            key = (f["path"], e["line"])
            if key in seen:
                continue
            seen.add(key)
            priority = (6 if under_project(f["path"], project) else 0) + recent.get(key, 0)
            hit = {"score": score, "path": f["path"], "line": e["line"],
                   "end_line": e.get("end_line", e["line"]),
                   "kind": e["kind"], "name": e["name"], "text": e["text"],
                   "matched": sorted(set(matched))}
            ranked.append((score + priority, hit))
    ranked.sort(key=lambda item: (-item[0], item[1]["path"], item[1]["line"]))
    return [hit for _, hit in ranked[:max(0, limit)]]


def snippet_artifact(hit: dict, max_lines: int) -> dict:
    path = Path(hit["path"])
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    start = max(1, int(hit["line"]))
    requested_end = int(hit.get("end_line", start + max_lines - 1))
    end = min(max(start, requested_end), start + max_lines - 1, len(lines))
    snippet = "\n".join(lines[start - 1:end]).strip() if lines else ""
    return {**hit, "line_end": end, "snippet": snippet,
            "tokens_est": count_tokens(snippet)}


def budget_artifacts(hits: list[dict], budget: int | None, snippet_lines: int) -> tuple[list[dict], int, bool]:
    if budget is None:
        return hits, 0, False
    artifacts = []
    used = 0
    for hit in hits:
        artifact = snippet_artifact(hit, snippet_lines)
        cost = count_tokens(json.dumps(artifact, ensure_ascii=False, separators=(",", ":")))
        if used + cost > budget:
            break
        artifacts.append(artifact)
        used += cost
    return artifacts, used, len(artifacts) < len(hits)


def record_verified(value: str, log_path: Path) -> tuple[Path, int]:
    try:
        raw_path, raw_line = value.rsplit(":", 1)
        line = int(raw_line)
    except (ValueError, TypeError):
        raise ValueError("--record-verified expects PATH:LINE")
    path = Path(raw_path).expanduser().resolve()
    if not path.is_file() or line <= 0:
        raise ValueError("verified recipe must point to an existing file and positive line")
    event = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
             "path": str(path), "line": line}
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    return path, line


def compact_result(index: dict, words: list[str], hits: list[dict], limit: int,
                   elapsed_ms: float, log: str, artifacts: list[dict] | None = None,
                   budget: int | None = None, used: int = 0, truncated: bool = False,
                   index_refreshed: bool = False) -> dict:
    return {
        "schema": "3d-tool-result/v1",
        "tool": "find_recipe",
        "status": "ok",
        "summary": {"query": words, "hits": len(hits), "returned": len(artifacts if artifacts is not None else hits),
                    "limit": limit, "budget": budget, "truncated": truncated},
        "artifacts": artifacts if artifacts is not None else hits,
        "metrics": {
            "index_files": len(index["files"]),
            "index_entries": sum(len(item["entries"]) for item in index["files"]),
            "index_refreshed": index_refreshed,
            "tokens_est": used,
            "elapsed_ms": round(elapsed_ms, 3),
        },
        "log": log,
        **evidence_fields("HEURISTIC", Path(__file__),
                          hashlib.sha256(compact_json(index).encode("utf-8")).hexdigest(),
                          ["Keywords rank matches in the local catalog."]),
    }


def append_search_log(path: Path, words: list[str], limit: int, hits: list[dict],
                      budget: int | None = None, snippet_lines: int = 12) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {"query": words, "limit": limit, "budget": budget,
             "snippet_lines": snippet_lines, "hits": hits}
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Каталог своих приёмов: поиск по проверенным скриптам")
    ap.add_argument("query", nargs="*", help="слова запроса, можно по-русски")
    ap.add_argument("--build", action="store_true", help="полностью пересобрать индекс")
    ap.add_argument("--record-verified", metavar="PATH:LINE", help="пометить проверенный рецепт в локальном журнале")
    output = ap.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--compact", action="store_true", help="emit 3d-tool-result/v1 and save full hits")
    ap.add_argument("--log-file", default=str(Path(__file__).resolve().parents[1] / "telemetry" / "find_recipe.jsonl"))
    ap.add_argument("--verified-file", default=str(Path(__file__).resolve().parents[1] / "telemetry" / "verified_recipes.jsonl"))
    ap.add_argument("--project", help="путь текущего проекта для приоритета локальных рецептов")
    ap.add_argument("-n", "--top-k", dest="n", type=int, default=10, help="сколько результатов (по умолчанию 10)")
    ap.add_argument("--budget", type=int, help="лимит tokens_est для возвращённых snippets")
    ap.add_argument("--snippet-lines", type=int, default=12, help="максимум строк в одном snippet")
    raw_args = list(sys.argv[1:] if argv is None else argv)
    args, extra = ap.parse_known_args(raw_args)
    if extra:
        if any(value.startswith("-") for value in extra):
            ap.error("unrecognized arguments: " + " ".join(extra))
        args.query = extra + args.query
    if args.n <= 0 or args.snippet_lines <= 0 or args.snippet_lines > 80:
        ap.error("--top-k must be positive; --snippet-lines must be 1..80")
    if args.budget is not None and args.budget < 100:
        ap.error("--budget must be at least 100 tokens_est")
    verified_path = Path(args.verified_file).expanduser().resolve()
    if args.record_verified:
        try:
            path, line = record_verified(args.record_verified, verified_path)
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 2
        print(f"verified: {path}:{line} -> {verified_path}")
        return 0
    started = time.monotonic()
    index_path = Path(__file__).with_name("recipe_index.json")
    index, refreshed = load_index(index_path, force=args.build)
    n = sum(len(f["entries"]) for f in index["files"])
    if args.build:
        print(f"индекс: {len(index['files'])} файлов, {n} записей -> {index_path}", file=sys.stderr)
    if not args.query:
        if args.build:
            return 0
        print("запрос пустой: python find_recipe.py защёлка", file=sys.stderr)
        return 2
    project = Path(args.project).expanduser().resolve() if args.project else Path.cwd().resolve()
    log_path = Path(args.log_file).expanduser().resolve()
    recent = recent_weights(log_path, verified_path)
    hits = search(index, args.query, args.n, project=project, recent=recent)
    artifacts, used, truncated = budget_artifacts(hits, args.budget, args.snippet_lines)
    if args.compact:
        append_search_log(log_path, args.query, args.n, hits, args.budget, args.snippet_lines)
        result = compact_result(index, args.query, hits, args.n, (time.monotonic() - started) * 1000,
                                str(log_path), artifacts, args.budget, used, truncated, refreshed)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    elif args.json:
        print(json.dumps(artifacts, ensure_ascii=False, indent=2))
    elif not hits:
        print("ничего не найдено; попробуй другое слово или --build после новых скриптов")
    else:
        for h in artifacts:
            line_end = h.get("line_end", h["line"])
            print(f"[{h['score']:>2}] {h['path']}:{h['line']}-{line_end}  {h['kind']} {h['name']}")
            if h.get("snippet"):
                print(f"     {h['snippet']}")
            elif h["text"]:
                print(f"     {h['text']}")
    return 0 if hits else 1


if __name__ == "__main__":
    raise SystemExit(main())