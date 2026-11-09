# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb"]
# ///
"""Примеры моделей из датасетов sand3d (Hugging Face, CC BY 4.0): программы похожих предметов для плана модели.

    uv run --no-project --python 3.13 --with duckdb python -I sand3d_examples.py --query "bowl,colander"
        [--family tableware] [--dataset objaverse|cad] [--top 5] [--min-f 0.9] [--out tmp/examples] [--renders]
    ... --family list            — категории и число предметов

Датасеты Sandflow/sand3d-objaverse (66 887 бытовых предметов) и sand3d-cad (детали). У строки: программа на
sand3d (над Blender), имя функции `entry` (bowl, floor_lamp), категория `family`, `f_score` — сходство с исходной
моделью (0…1), картинка. Файлы parquet читаются удалённо через DuckDB, только нужные колонки: 15–20 с, без
скачивания 1,6 ГБ. Слова — по-английски; подходит строка, где `entry` или текст программы содержит слово.
Порядок: совпадение по имени, затем f_score по убыванию, затем короче программа.

Брать план (какие детали, какими словами построены), а размеры — свои. Перевод слов sand3d в build123d —
reference/model-code-rules.md. Коды: 0 — найдено, 1 — ничего, 2 — датасет недоступен (сеть, Hugging Face).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DATASETS = {"objaverse": "Sandflow/sand3d-objaverse", "cad": "Sandflow/sand3d-cad"}
MAX_TOP = 50


def source(dataset: str, split: str = "train") -> str:
    """Путь hf:// к файлам parquet датасета."""
    if dataset not in DATASETS:
        raise ValueError(f"датасет: {', '.join(DATASETS)}, а не {dataset!r}")
    return f"hf://datasets/{DATASETS[dataset]}/data/{dataset}/{split}-*.parquet"


def _table(src: str) -> str:
    return "read_parquet('" + src.replace("'", "''") + "')"


def build_query(words: list[str], family: str | None, min_f: float, top: int, src: str) -> tuple[str, list]:
    """SQL поиска и параметры; слова и категория — только параметрами."""
    if not 1 <= top <= MAX_TOP:
        raise ValueError(f"--top от 1 до {MAX_TOP}, а не {top}")
    words = [w.strip() for w in words if w.strip()]
    if not words:
        raise ValueError("нужно хотя бы одно слово")
    pats = [f"%{w}%" for w in words]
    by_entry = " OR ".join(["entry ILIKE ?"] * len(pats))
    match = " OR ".join(["entry ILIKE ? OR program ILIKE ?"] * len(pats))
    sql = (f"SELECT id, entry, family, f_score, program, ({by_entry}) AS by_entry FROM {_table(src)} "
           f"WHERE ({match}) AND f_score >= ?" + (" AND family = ?" if family else "")
           + " ORDER BY by_entry DESC, f_score DESC, length(program) ASC LIMIT ?")
    params = [*pats, *[p for p in pats for _ in (0, 1)], min_f, *([family] if family else []), top]
    return sql, params


def search(con, words: list[str], family: str | None, min_f: float, top: int, dataset: str) -> list[dict]:
    sql, params = build_query(words, family, min_f, top, source(dataset))
    cur = con.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def families(con, dataset: str) -> list[tuple[str, int]]:
    return con.execute(f"SELECT family, count(*) AS n FROM {_table(source(dataset))} "
                       "GROUP BY family ORDER BY n DESC").fetchall()


def fetch_renders(con, ids: list[str], dataset: str) -> dict[str, bytes]:
    """Картинки только выбранных строк (отдельный запрос: колонка тяжёлая)."""
    if not ids:
        return {}
    marks = ", ".join("?" * len(ids))
    rows = con.execute(f"SELECT id, render.bytes FROM {_table(source(dataset))} WHERE id IN ({marks})",
                       list(ids)).fetchall()
    return {i: b for i, b in rows if b}


def save(rows: list[dict], out_dir: Path, renders: dict[str, bytes] | None = None,
         dataset: str = "objaverse") -> list[Path]:
    """<№>_<entry>.py (+ .png) в out_dir; шапка — откуда программа и лицензия."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for i, r in enumerate(rows, 1):
        base = out_dir / f"{i}_{re.sub(r'[^A-Za-z0-9_]', '_', str(r['entry'] or 'object'))}"
        head = (f"# {DATASETS.get(dataset, dataset)} id={r['id']}, f_score={r['f_score']:.3f}, "
                "CC BY 4.0 (Sandflow), перевести в build123d\n")
        py = base.with_suffix(".py")
        py.write_text(head + (r["program"] or ""), encoding="utf-8")
        written.append(py)
        if renders and r["id"] in renders:
            png = base.with_suffix(".png")
            png.write_bytes(renders[r["id"]])
            written.append(png)
    return written


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--query", default="", help="слова через запятую, по-английски")
    ap.add_argument("--family", help="категория (tableware, container…); list — показать все")
    ap.add_argument("--dataset", default="objaverse", choices=tuple(DATASETS))
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--min-f", type=float, default=0.9, help="нижняя граница f_score")
    ap.add_argument("--out", type=Path, help="папка для программ (и картинок)")
    ap.add_argument("--renders", action="store_true", help="сохранить картинки (нужен --out)")
    a = ap.parse_args(argv)
    words = [w.strip() for w in a.query.split(",") if w.strip()]
    if a.family != "list" and not words:
        ap.error("--query: хотя бы одно слово")
    if not 1 <= a.top <= MAX_TOP:
        ap.error(f"--top от 1 до {MAX_TOP}")

    import duckdb

    try:
        con = duckdb.connect()
        if a.family == "list":
            for fam, n in families(con, a.dataset):
                print(f"{n:>7}  {fam}")
            return 0
        rows = search(con, words, a.family, a.min_f, a.top, a.dataset)
        renders = fetch_renders(con, [r["id"] for r in rows], a.dataset) if (a.out and a.renders and rows) else None
    except (duckdb.Error, OSError) as e:
        print(f"датасет недоступен: {e}", file=sys.stderr)
        return 2
    if not rows:
        print(f"ничего не найдено: {', '.join(words)} (f_score ≥ {a.min_f}"
              + (f", {a.family}" if a.family else "") + ") — другое слово или ниже --min-f", file=sys.stderr)
        return 1
    print(f"{'№':>2}  {'entry':<28} {'family':<22} {'f':>5} {'строк':>6}  id")
    for i, r in enumerate(rows, 1):
        print(f"{i:>2}  {str(r['entry'])[:28]:<28} {str(r['family'])[:22]:<22} {r['f_score']:>5.2f} "
              f"{len((r['program'] or '').splitlines()):>6}  {r['id']}")
    if a.out:
        for p in save(rows, a.out, renders, a.dataset):
            print(f"  {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
