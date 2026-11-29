"""Regression tests for the read-only 3D skill health and audit tools."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import skill_health as health


class TestSkillHealth(unittest.TestCase):
    def test_detect_agent(self):
        cases = {
            "C:/Users/example/.claude/skills/3d-print-bambu": "claude",
            "C:/Users/example/.kimi-code/skills/3d-print-bambu": "kimi",
            "C:/Users/example/.codex/skills/3d-modeling": "codex",
            "C:/Users/example/Documents/GitHub/3d-skill/3d-print-bambu": "source",
            "C:/tmp/unknown": "unknown",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(health._detect_agent(Path(path)), expected)

    def test_source_worktree_under_codex_is_detected_as_source(self):
        with tempfile.TemporaryDirectory() as temp:
            checkout = Path(temp) / ".codex/worktrees/audit/checkout"
            checkout.mkdir(parents=True)
            (checkout / ".git").touch()
            self.assertEqual(health._detect_agent(checkout / "3d-print-bambu"), "source")

    def test_unprobed_runtime_is_not_claimed_available(self):
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "tool.py"
            script.touch()
            result = health._capability("sample", [script], None)
        self.assertEqual(result["status"], "unverified")
        self.assertIsNone(result["runtime_ok"])

    def test_doctor_strict_rejects_unverified_runtime(self):
        report = {"core_ok": True, "warnings": ["blender: unverified"]}
        with mock.patch.object(health, "_doctor", return_value=report) as doctor, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(health.main(["doctor", "--json"]), 0)
            self.assertEqual(health.main(["doctor", "--strict", "--json"]), 1)
            self.assertEqual(health.main(["doctor", "--probe", "--json"]), 0)
        self.assertTrue(doctor.call_args.kwargs["probe"])

    def test_printable_blender_override_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as temp:
            missing = Path(temp) / "missing.exe"
            with mock.patch.dict(health.os.environ, {"PRINTABLE_BLENDER_EXE": str(missing)}):
                record = health._printable_blender()
        self.assertEqual(Path(record["path"]), missing)
        self.assertFalse(record["exists"])

    def test_failed_command_probe_reports_diagnostic(self):
        details = {"returncode": 1, "stdout": "", "stderr": "offline cache missing"}
        with mock.patch.object(health, "_run", return_value=details):
            report = health._verify_command({"exists": True}, ["uv", "run"], Path.cwd(), 10)
        self.assertFalse(report["verified"])
        self.assertIn("offline cache missing", report["error"])

    def test_blender_version_probe_does_not_accept_unrelated_executable(self):
        details = {"returncode": 0, "stdout": "Python 3.13.15", "stderr": ""}
        with mock.patch.object(health, "_run", return_value=details):
            report = health._verify_command({"exists": True}, ["python", "--version"], Path.cwd(), 10,
                                            stdout_prefix="Blender ")
        self.assertFalse(report["verified"])
        self.assertIn("Blender version", report["error"])

    def test_capability_status(self):
        with tempfile.TemporaryDirectory() as temp:
            present = Path(temp) / "present"
            present.touch()
            self.assertEqual(health._capability("x", [present])["status"], "available")
            self.assertEqual(health._capability("x", [present], False)["status"], "degraded")
            missing = health._capability("x", [Path(temp) / "missing"], False)
            self.assertEqual(missing["status"], "missing")
            self.assertIn("missing", missing["missing"][0])
            present.unlink()
            present.mkdir()
            self.assertEqual(health._capability("x", [present])["status"], "missing")
            self.assertEqual(health._capability(
                "x", [present], directory_paths=(present,))["status"], "available")

    def test_source_sibling_skills_are_not_applicable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "3d-print-bambu"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            for name in health.ENTRY_FILES:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            for name in health.BASE_FILES + ["skill_health.py"]:
                (scripts / name).touch()
            python = {"path": "python", "exists": True, "modules": {name: True for name in health.COMMON_MODULES}}
            tool = {"path": "tool", "exists": True}
            with mock.patch.object(health, "_probe_python", return_value=python), \
                    mock.patch.object(health, "_find_tool", return_value=tool), \
                    mock.patch.object(health, "_run") as run:
                report = health._doctor(root, "source")
            run.assert_not_called()
            self.assertTrue(report["read_only"])
            self.assertTrue(report["core_ok"])
            statuses = {item["id"]: item["status"] for item in report["capabilities"]}
            self.assertEqual(statuses["cad"], "not_applicable")
            self.assertEqual(statuses["threejs"], "not_applicable")
            self.assertEqual(statuses["base"], "unverified")
            self.assertEqual(statuses["blender"], "unverified")
            self.assertNotIn("cad: not_applicable", report["warnings"])
            self.assertNotIn("threejs: not_applicable", report["warnings"])

    def test_doctor_requires_regular_entry_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "3d-print-bambu"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            for name in health.ENTRY_FILES:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if name == "SKILL.md":
                    path.mkdir()
                else:
                    path.touch()
            for name in health.BASE_FILES + ["skill_health.py"]:
                (scripts / name).touch()
            python = {"path": "python", "exists": True, "modules": {name: True for name in health.COMMON_MODULES}}
            tool = {"path": "tool", "exists": True}
            with mock.patch.object(health, "_probe_python", return_value=python), \
                    mock.patch.object(health, "_find_tool", return_value=tool):
                report = health._doctor(root, "source")
            self.assertFalse(report["core_ok"])
            self.assertIn(str(root / "SKILL.md"), report["missing_required"])

    def test_print_doctor_marks_failed_runtime_as_error(self):
        report = {
            "agent": "test", "core_ok": True, "capabilities": [], "missing_required": [],
            "runtimes": {"python": {"exists": True, "error": "probe failed", "path": "python"}},
        }
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            health._print_doctor(report)
        self.assertIn("runtime python: ERROR", output.getvalue())

    def test_run_doctor_normalizes_timeout_and_malformed_json(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "scripts/skill_health.py"
            script.parent.mkdir()
            script.touch()
            with mock.patch.object(health.subprocess, "run", side_effect=subprocess.TimeoutExpired("doctor", 60)):
                timeout = health._run_doctor(root)
            self.assertFalse(timeout["ok"])
            self.assertEqual(timeout["error_type"], "TimeoutExpired")
            malformed = subprocess.CompletedProcess([], 0, stdout="not-json", stderr="")
            with mock.patch.object(health.subprocess, "run", return_value=malformed):
                invalid = health._run_doctor(root)
            self.assertFalse(invalid["ok"])
            self.assertEqual(invalid["returncode"], 0)
            valid = subprocess.CompletedProcess(
                [], 0, stdout=json.dumps({"agent": "unknown", "core_ok": True}), stderr="")
            with mock.patch.object(health.subprocess, "run", return_value=valid):
                self.assertTrue(health._run_doctor(root)["ok"])

    def test_api_inventory_excludes_private_tests_and_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            scripts = Path(temp) / "scripts"
            scripts.mkdir()
            (scripts / "api.py").write_text(
                "def visible():\n    pass\ndef _hidden():\n    pass\nclass Public:\n    pass\n",
                encoding="utf-8",
            )
            (scripts / "test_api.py").write_text("def test_visible():\n    pass\n", encoding="utf-8")
            (scripts / "printable_worker.py").write_text("def register():\n    pass\n", encoding="utf-8")
            (scripts / "broken.py").write_text("def broken(:\n", encoding="utf-8")
            inventory, errors = health._api_inventory(Path(temp))
            self.assertEqual(inventory["api.py"], ["Public", "visible"])
            self.assertNotIn("test_api.py", inventory)
            self.assertNotIn("printable_worker.py", inventory)
            self.assertEqual(len(errors), 1)
            self.assertIn("broken.py", errors[0])

    def test_map_audit_detects_omitted_module_and_public_name(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            claude = base / "claude"
            codex = base / "codex"
            figkit = base / "figkit"
            for root, subdir, module, function in [
                (claude, "scripts", "base_api.py", "base_call"),
                (codex, "scripts", "codex_api.py", "codex_call"),
                (figkit, ".", "sculpt.py", "make_shape"),
            ]:
                scripts = root / subdir
                scripts.mkdir(parents=True, exist_ok=True)
                (scripts / module).write_text(f"def {function}():\n    pass\n", encoding="utf-8")
            vault = base / "vault"
            map_path = vault / health.MAP_REL
            map_path.parent.mkdir(parents=True)
            map_path.write_text("base_api.py base_call codex_api.py codex_call sculpt.py make_shape", encoding="utf-8")
            with mock.patch.object(health, "CLAUDE_ROOT", claude), \
                    mock.patch.object(health, "CODEX_ROOT", codex), \
                    mock.patch.object(health, "FIGKIT_ROOT", figkit):
                good = health._check_map(vault)
                self.assertTrue(good["ok"], good["errors"])
                self.assertEqual(good["inventory"]["base"]["public_names"], 1)
                map_path.write_text("base_api.py base_call codex_api.py sculpt.py make_shape", encoding="utf-8")
                bad = health._check_map(vault)
            self.assertFalse(bad["ok"])
            self.assertTrue(any("codex_api.py:codex_call" in error for error in bad["errors"]))

    def test_wikilink_audit_supports_aliases_headings_and_relative_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            vault = Path(temp)
            (vault / "Target.md").write_text("# Target", encoding="utf-8")
            paths = [
                vault / "00 Индекс.md", vault / "Правила памяти.md", vault / "Проекты/3D-моделирование.md",
                vault / "Журнал/2026-11-26.md", vault / "Журнал/2026-11-27.md", vault / health.MAP_REL,
            ]
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    "[[Target]] [[target|alias]] [[Target#Heading]] [[Page.base]] [[вики-ссылки]]",
                    encoding="utf-8",
                )
            (paths[-1].parent / "Local.md").write_text("# Local", encoding="utf-8")
            with paths[-1].open("a", encoding="utf-8") as stream:
                stream.write("[[Local]] [[Missing]]")
            report = health._check_wikilinks(vault)
            self.assertFalse(report["ok"])
            self.assertEqual(len(report["errors"]), 1)
            self.assertEqual(report["errors"][0]["target"], "Missing")
            self.assertEqual(report["errors"][0]["file"], health.MAP_REL.as_posix())

    def test_selected_files_skip_tests_docs_and_caches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            names = [
                "scripts/a.py", "reference/rules.md", "SKILL.md", "START.md", "task-packs/core.md",
                "task-packs/base-full.bak.md", "package-lock.json", "tests/test_a.py", "docs/CODEMAP.md",
                "scripts/__pycache__/a.pyc", "node_modules/three/package.json",
                "scripts/a.py.bak-20261126", "other.txt",
            ]
            for name in names:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(health._selected_files(root), {
                "scripts/a.py", "reference/rules.md", "SKILL.md", "START.md", "task-packs/core.md",
                "package-lock.json",
            })

    def test_copy_drift_detects_health_mismatch_and_partial_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            roots = {name: base / name for name in ["claude", "kimi", "codex", "source"]}
            for name, root in roots.items():
                scripts = root / "scripts"
                scripts.mkdir(parents=True)
                (scripts / "same.py").write_text("same", encoding="utf-8")
                (scripts / "skill_health.py").write_text(name, encoding="utf-8")
                if name != "source":
                    (scripts / "partial.py").write_text(name, encoding="utf-8")
            with mock.patch.object(health, "_roots", return_value=roots):
                report = health._copy_drift()
            self.assertFalse(report["health_script_in_sync"])
            different = {item["path"] for item in report["different"]}
            self.assertIn("scripts/skill_health.py", different)
            self.assertIn("scripts/partial.py", different)
            self.assertEqual(report["missing"][0]["path"], "scripts/partial.py")

    def test_shared_stage_runner_requires_matching_copy_and_shim(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            codex = base / "codex"
            scripts = codex / "scripts"
            scripts.mkdir(parents=True)
            shared = base / "bin/run_stage.py"
            shared.parent.mkdir()
            (scripts / "run_stage.py").write_text("runner", encoding="utf-8")
            shared.write_text("runner", encoding="utf-8")
            shared.with_suffix(".cmd").write_text("shim", encoding="utf-8")
            with mock.patch.object(health, "CODEX_ROOT", codex), \
                    mock.patch.object(health, "SHARED_STAGE_RUNNER", shared):
                self.assertTrue(health._shared_stage_status()["ok"])
                shared.write_text("different", encoding="utf-8")
                self.assertFalse(health._shared_stage_status()["ok"])
                shared.with_suffix(".cmd").unlink()
                self.assertFalse(health._shared_stage_status()["ok"])

    def test_startup_status_requires_compact_router_and_packs(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            startup = [base / "CLAUDE.md", base / "AGENTS.md"]
            vault = base / "vault"
            notes = [vault / "00 Индекс.md", vault / "Проекты/3D-моделирование.md"]
            for path in startup + notes:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("3D-контекст.md START.md", encoding="utf-8")
            roots = {name: base / name for name in ["claude", "kimi", "codex", "source"]}
            for root in roots.values():
                for name in health.ENTRY_FILES:
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                (root / "SKILL.md").write_text(
                    "3D-контекст.md START.md task-packs/core.md", encoding="utf-8")
                (root / "START.md").write_text(
                    "3d-tool-result/v1 " + " ".join(health.TASK_PACKS)
                    + " Stable prefix Dynamic tail Checkpoint", encoding="utf-8")
                (root / "task-packs/core.md").write_text(
                    "Stable prefix dynamic tail", encoding="utf-8")
            with mock.patch.object(health, "STARTUP_FILES", startup), \
                    mock.patch.object(health, "_roots", return_value=roots):
                self.assertTrue(all(health._startup_status(vault).values()))
                startup[0].write_text("other", encoding="utf-8")
                report = health._startup_status(vault)
            self.assertFalse(report[str(startup[0])])
            self.assertTrue(report[str(startup[1])])
            start = roots["codex"] / "START.md"
            start.write_text("3d-tool-result/v1 Stable prefix Dynamic tail", encoding="utf-8")
            with mock.patch.object(health, "STARTUP_FILES", startup), \
                    mock.patch.object(health, "_roots", return_value=roots):
                report = health._startup_status(vault)
            self.assertFalse(report[str(start) + "::context"])

    def test_recipe_index_compares_full_content_without_import_side_effects(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "health_recipe_helper.py").write_text("VALUE = {'files': []}\n", encoding="utf-8")
            recipe = scripts / "find_recipe.py"
            recipe.write_text(
                "from health_recipe_helper import VALUE\n"
                "def build_index():\n"
                "    return VALUE\n", encoding="utf-8")
            stored = scripts / "recipe_index.json"
            stored.write_text(json.dumps({"files": []}), encoding="utf-8")
            with mock.patch.object(health, "CODEX_ROOT", root):
                self.assertTrue(health._recipe_status()["ok"])
                self.assertFalse((scripts / "__pycache__").exists())
                stored.write_text(json.dumps({"files": [{"entries": []}]}), encoding="utf-8")
                self.assertFalse(health._recipe_status()["ok"])
                recipe.write_text("def broken(:\n", encoding="utf-8")
                malformed = health._recipe_status()
                self.assertFalse(malformed["ok"])
                self.assertEqual(malformed["error_type"], "SyntaxError")
                stored.unlink()
                self.assertFalse(health._recipe_status()["ok"])

    def test_codex_tests_use_separate_python_environments(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "codex"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "test_general.py").touch()
            (scripts / "test_prepare_for_print.py").touch()
            figkit_python = base / "figkit-python"
            printable_python = base / "printable-python"
            figkit_python.touch()
            printable_python.touch()
            with mock.patch.object(health, "FIGKIT_PYTHON", figkit_python), \
                    mock.patch.object(health, "PRINTABLE_PYTHON", printable_python), \
                    mock.patch.object(health, "_run", return_value={"returncode": 0}) as run:
                report = health._tests(root, "codex", False, 60)
            self.assertTrue(report["ok"])
            self.assertEqual(run.call_count, 2)
            general = run.call_args_list[0].args[0]
            printable = run.call_args_list[1].args[0]
            self.assertEqual(general[0], str(figkit_python))
            self.assertIn("test_general", general)
            self.assertNotIn("test_prepare_for_print", general)
            self.assertEqual(printable[0], str(printable_python))
            self.assertIn("test_prepare_for_print", printable)

    def test_installed_agent_does_not_use_unrelated_parent_tests(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "installed"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "requirements.txt").touch()
            (root.parent / "tests").mkdir()
            with mock.patch.object(health, "_find_tool", return_value={"path": "uv", "exists": True}), \
                    mock.patch.object(health, "_run") as run:
                report = health._tests(root, "claude", False, 60)
            self.assertFalse(report["ok"])
            self.assertEqual(report["runs"][0]["returncode"], 127)
            run.assert_not_called()

    def test_audit_combines_errors_and_copy_warnings(self):
        doctors = {name: {"agent": name, "ok": True} for name in ["claude", "kimi", "codex", "source"]}
        clean_map = {"ok": True, "errors": []}
        clean_links = {"ok": True, "errors": []}
        clean_drift = {"files": [], "different": [], "missing": [], "health_script_in_sync": True}
        clean_startup = {str(index): True for index in range(6)}
        with mock.patch.object(health, "_run_doctor", side_effect=lambda root: doctors[health._detect_agent(root)]), \
                mock.patch.object(health, "_check_map", return_value=clean_map), \
                mock.patch.object(health, "_check_wikilinks", return_value=clean_links), \
                mock.patch.object(health, "_recipe_status", return_value={"ok": True}), \
                mock.patch.object(health, "_shared_stage_status", return_value={"ok": True}), \
                mock.patch.object(health, "_copy_drift", return_value=clean_drift), \
                mock.patch.object(health, "_copy_manifest_status", return_value={"ok": True, "errors": [], "files": []}), \
                mock.patch.object(health, "_startup_status", return_value=clean_startup):
            good = health._audit(Path("vault"))
            self.assertTrue(good["ok"], good["errors"])
            with mock.patch.object(health, "_recipe_status", return_value={"ok": False, "error": "stale"}), \
                    mock.patch.object(health, "_shared_stage_status", return_value={"ok": False}), \
                    mock.patch.object(health, "_copy_drift", return_value={**clean_drift, "different": [{"path": "x"}]}), \
                    mock.patch.object(health, "_startup_status", return_value={**clean_startup, "0": False}):
                bad = health._audit(Path("vault"))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("recipe index stale" in error for error in bad["errors"]))
        self.assertTrue(any("shared run_stage.py" in error for error in bad["errors"]))
        self.assertTrue(any("startup check failed" in error for error in bad["errors"]))
        self.assertTrue(any("copy differences" in warning for warning in bad["warnings"]))


    def test_codex_route_checks_real_markdown_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "skill"
            pack = root / "task-packs/cad.md"
            pack.parent.mkdir(parents=True)
            pack.write_text("[local CAD](../cad.md) [external](https://example.org/doc)", encoding="utf-8")
            report = health._route_links(root, ["task-packs/cad.md"])
            self.assertFalse(report["ok"])
            self.assertEqual(report["missing"][0]["target"], "../cad.md")
            (root / "cad.md").write_text("[script](build.py) [back](task-packs/cad.md)", encoding="utf-8")
            report = health._route_links(root, ["task-packs/cad.md"])
            self.assertEqual(report["missing"], [{"from": "cad.md", "target": "build.py"}])
            (root / "build.py").touch()
            self.assertTrue(health._route_links(root, ["task-packs/cad.md"])["ok"])

    def test_manifest_rejects_changed_adaptation_and_unknown_files(self):
        old_hashes = {"source": "a" * 64, "codex": "b" * 64}
        record = {"path": "START.md", "sha256": old_hashes, "content_sha256": old_hashes}
        current = [record]
        manifest = {"schema": 1, "exceptions": {
            "START.md": {"role": "adapted", "reason": "Agent routes", "content_sha256": old_hashes},
        }}
        self.assertTrue(health._verify_copies(current, manifest)["ok"])
        changed = {**record, "content_sha256": {**old_hashes, "codex": "c" * 64}}
        self.assertFalse(health._verify_copies([changed], manifest)["ok"])
        self.assertFalse(health._verify_copies([record, {**changed, "path": "unknown.md"}], manifest)["ok"])
        self.assertFalse(health._verify_copies([], manifest)["ok"])

    def test_release_uses_counts_from_actual_test_runs(self):
        self.assertEqual(health._test_counts({"runs": [
            {"label": "common", "returncode": 0, "stderr": "Ran 12 tests in 0.1s\nOK (skipped=1)"},
            {"label": "figkit", "returncode": 0, "stderr": "Ran 7 tests in 0.1s\nOK"},
        ]}), {"common": {"run": 12, "skipped": 1}, "figkit": {"run": 7, "skipped": 0}})


    def test_reference_style_links_validate_heading_fragments(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "START.md").write_text("[guide][a]\n\n[a]: <guide.md#новый-раздел>", encoding="utf-8")
            guide = root / "guide.md"
            guide.write_text("# Другой раздел", encoding="utf-8")
            report = health._route_links(root, ["START.md"])
            self.assertFalse(report["ok"])
            guide.write_text("# Новый раздел", encoding="utf-8")
            self.assertTrue(health._route_links(root, ["START.md"])["ok"])

    def test_copy_role_rejects_matching_hashes_in_wrong_installation(self):
        hashes = {"source": "a", "claude": None, "kimi": None, "codex": "a"}
        record = {"path": "extra.py", "sha256": hashes, "content_sha256": hashes}
        rule = {"role": "codex-only", "reason": "Codex only", "content_sha256": hashes}
        report = health._verify_copies([record], {"schema": 1, "exceptions": {"extra.py": rule}})
        self.assertFalse(report["ok"])

    def test_bundle_fingerprint_changes_for_script_edit_not_generated_index(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "scripts"
            scripts.mkdir()
            script = scripts / "tool.py"
            script.write_text("print(1)", encoding="utf-8")
            old = health._bundle_fingerprint({"skill": root})
            (scripts / "recipe_index.json").write_text("{}", encoding="utf-8")
            self.assertEqual(health._bundle_fingerprint({"skill": root}), old)
            script.write_text("print(2)", encoding="utf-8")
            self.assertNotEqual(health._bundle_fingerprint({"skill": root}), old)


    def test_canonical_codemap_detects_changed_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "CODEMAP.md"
            path.write_text("# Canonical", encoding="utf-8")
            source = root / "scripts"
            source.mkdir()
            tool = source / "tool.py"
            tool.write_text("print(1)", encoding="utf-8")
            counts = {name: {"run": 1, "skipped": 0} for name in ("common", "printable", "figkit")}
            startup = {"ok": True, "files": 8, "bytes": 99, "tokens_est": 33}
            self.assertTrue(health._codemap_counts(path, counts, startup, True, root))
            self.assertIn("| tool.py | 1 |", path.read_text(encoding="utf-8"))
            tool.write_text("print(1)\nprint(2)", encoding="utf-8")
            self.assertFalse(health._codemap_counts(path, counts, startup, False, root))


if __name__ == "__main__":
    unittest.main(verbosity=2)
