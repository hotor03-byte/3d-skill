"""Тесты каталога приёмов: python -X utf8 test_find_recipe.py (только стандартная библиотека)."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import find_recipe
from find_recipe import (
    append_search_log, budget_artifacts, compact_result, expand_query, load_index,
    name_tokens, recent_weights, record_verified, search, term_hits,
)


def make_index():
    return {"files": [
        {"path": "C:/proj/kitchen.py", "entries": [
            {"kind": "func", "name": "clip_profile", "line": 64,
             "text": "Плоский профиль зажима: губки, петля, защёлка."},
            {"kind": "func", "name": "snapshot", "line": 10, "text": "Снимок состояния."}]},
        {"path": "C:/skills/reference/rules.md", "entries": [
            {"kind": "md", "name": "7. Шарниры и подвижное (крышки, дверцы, защёлки)",
             "line": 55, "text": ""}]},
        {"path": "C:/skills/scripts/strength_check.py", "entries": [
            {"kind": "module", "name": "strength_check", "line": 1,
             "text": "Прочность печатной детали: аналитические оценки."}]},
    ]}


class TestFindRecipe(unittest.TestCase):
    def test_synonyms_ru_to_en(self):
        terms = expand_query(["защёлка"])
        self.assertIn("snap", terms)
        self.assertIn("защелка", terms)

    def test_synonyms_en_to_ru(self):
        self.assertIn("петля", expand_query(["hinge"]))

    def test_snap_not_snapshot(self):
        self.assertEqual(term_hits("snap", "snapshot", "", ""), 0)
        self.assertEqual(term_hits("snap", "snap_fit", "", ""), 3)

    def test_cyrillic_heading_tokens(self):
        toks = name_tokens("Шарниры и подвижное (крышки, дверцы, защёлки)")
        self.assertIn("шарниры", toks)
        self.assertIn("защелки", toks)

    def test_russian_stem_in_text(self):
        self.assertEqual(term_hits("защелка", "", "губки, петля, защёлка.", ""), 2)

    def test_search_ranks_real_recipe_first(self):
        hits = search(make_index(), ["защёлка"], 10)
        self.assertEqual(hits[0]["name"], "clip_profile")
        self.assertTrue(all(h["name"] != "snapshot" or h["score"] < hits[0]["score"] for h in hits))

    def test_search_hinge_finds_heading(self):
        hits = search(make_index(), ["петля"], 10)
        names = [h["name"] for h in hits]
        self.assertIn("clip_profile", names)

    def test_search_strength(self):
        hits = search(make_index(), ["прочность"], 10)
        self.assertEqual(hits[0]["name"], "strength_check")

    def test_no_match_empty(self):
        self.assertEqual(search(make_index(), ["квантовыйтелепорт"], 10), [])

    def test_compact_contract_keeps_full_hits_in_log(self):
        index = make_index()
        hits = search(index, ["защёлка"], 10)
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "nested" / "search.jsonl"
            append_search_log(log, ["защёлка"], 10, hits)
            result = compact_result(index, ["защёлка"], hits, 10, 1.25, str(log))
            stored = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(result["schema"], "3d-tool-result/v1")
        self.assertEqual(result["tool"], "find_recipe")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["artifacts"], hits)
        self.assertEqual(result["summary"]["hits"], len(hits))
        self.assertEqual(result["metrics"]["elapsed_ms"], 1.25)
        self.assertEqual(stored["hits"], hits)


    def test_incremental_index_refreshes_changed_file_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "recipe.py"
            source.write_text('def old_recipe():\n    """Старый приём."""\n    return 1\n', encoding="utf-8")
            index_path = root / "index.json"
            with patch.object(find_recipe, "ROOTS", [root]):
                first, refreshed = load_index(index_path)
                self.assertTrue(refreshed)
                self.assertEqual(first["files"][0]["entries"][0]["name"], "old_recipe")
                second, refreshed = load_index(index_path)
                self.assertFalse(refreshed)
                self.assertEqual(second, first)
                source.write_text('def new_recipe():\n    """Новый приём."""\n    return 2\n', encoding="utf-8")
                third, refreshed = load_index(index_path)
                self.assertTrue(refreshed)
                self.assertEqual(third["files"][0]["entries"][0]["name"], "new_recipe")

    def test_budget_returns_snippets_and_line_ranges(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "recipe.py"
            source.write_text('def clip():\n    """Зажим."""\n    value = 1\n    return value\n', encoding="utf-8")
            hit = {"score": 3, "path": str(source), "line": 1, "end_line": 4,
                   "kind": "func", "name": "clip", "text": "Зажим.", "matched": ["clip"]}
            artifacts, used, truncated = budget_artifacts([hit], 1000, 2)
            self.assertEqual(artifacts[0]["line_end"], 2)
            self.assertIn("def clip", artifacts[0]["snippet"])
            self.assertGreater(used, 0)
            self.assertFalse(truncated)
            self.assertTrue(budget_artifacts([hit], 1, 2)[2])

    def test_project_and_recent_recipes_get_priority(self):
        index = {"files": [
            {"path": "C:/skills/recipe.py", "entries": [
                {"kind": "func", "name": "clip", "line": 1, "text": ""}]},
            {"path": "C:/project/src/recipe.py", "entries": [
                {"kind": "func", "name": "clip", "line": 2, "text": ""}]},
        ]}
        hits = search(index, ["clip"], 1, project=Path("C:/project"))
        self.assertEqual(hits[0]["path"], "C:/project/src/recipe.py")
        recent = {("C:/skills/recipe.py", 1): 4}
        hits = search(index, ["clip"], 1, recent=recent)
        self.assertEqual(hits[0]["path"], "C:/skills/recipe.py")

    def test_verified_recipe_journal_is_read_and_written(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "recipe.py"
            source.write_text("def clip():\n    return 1\n", encoding="utf-8")
            journal = root / "verified.jsonl"
            path, line = record_verified(f"{source}:1", journal)
            self.assertEqual((path, line), (source.resolve(), 1))
            weights = recent_weights(None, journal)
            self.assertEqual(weights[(str(source.resolve()), 1)], 4)

    def test_cli_accepts_query_before_and_after_options(self):
        forms = [
            ["защёлка", "--compact", "--budget", "1000", "--top-k", "5", "--project", "C:/project"],
            ["--compact", "--budget", "1000", "--top-k", "5", "--project", "C:/project", "защёлка"],
        ]
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "search.jsonl"
            for arguments in forms:
                with self.subTest(arguments=arguments):
                    with patch.object(find_recipe, "load_index", return_value=(make_index(), False)), \
                         patch.object(find_recipe, "recent_weights", return_value={}), \
                         patch.object(find_recipe, "search", return_value=[]) as mocked_search, \
                         redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        result = find_recipe.main(arguments + ["--log-file", str(log)])
                    self.assertEqual(result, 1)
                    self.assertEqual(mocked_search.call_args.args[1], ["защёлка"])

    def test_cli_build_without_query_succeeds(self):
        with patch.object(find_recipe, "load_index", return_value=(make_index(), True)) as mocked_load, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            result = find_recipe.main(["--build"])
        self.assertEqual(result, 0)
        self.assertTrue(mocked_load.call_args.kwargs["force"])


if __name__ == "__main__":
    unittest.main(verbosity=2)