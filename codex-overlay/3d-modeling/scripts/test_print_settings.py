"""Тесты print_settings: подбор по геометрии и классу, приоритет, ворота, поворот, слайсер.

Запуск: python -X utf8 test_print_settings.py   (нужны trimesh, numpy, scipy, manifold3d;
без установленного Bambu Studio тесты, которым нужны пресеты, пропускаются)
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import print_settings as ps
import slice_check as sc
from test_geo_report import shapes

STUDIO = os.path.exists(os.path.expandvars(r"%APPDATA%/BambuStudio/system/BBL/process"))
needs_studio = unittest.skipUnless(STUDIO, "Bambu Studio not installed")


def rules(settings, level, rule_id):
    return [e for e in settings["validation"][level] if e["rule"] == rule_id]


@needs_studio
class PickTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="print-settings-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.meshes = shapes()

    def pick(self, name, *extra):
        stl = self.root / f"{name}.stl"
        self.meshes[name].export(stl)
        out = self.root / f"{name}_settings.json"
        code = ps.main(["pick", str(stl), "--samples", "20", "--out", str(out), *extra])
        return code, json.loads(out.read_text(encoding="utf-8"))

    def eff(self, settings, key):
        ctx = ps.Context(settings["printer"], settings["process_base"], settings["filament"])
        return ps.to_float(ps.effective(settings, key, ctx))

    def test_box_prints_without_supports(self):
        code, s = self.pick("box", "--class", "household")
        self.assertEqual(code, 0)
        self.assertFalse(s["support"]["enable_support"])
        self.assertNotIn("enable_support", s["overrides"])
        self.assertTrue(s["validation"]["ok"])
        self.assertEqual(s["confidence"], "high")

    def test_bridges_and_small_holes_do_not_need_supports(self):
        for name in ("window", "side_hole"):
            with self.subTest(name=name):
                code, s = self.pick(name)
                self.assertEqual(code, 0)
                self.assertFalse(s["support"]["enable_support"])
                self.assertIn("мост", s["support"]["reason"])

    def test_bracket_shelf_gets_normal_snug_supports(self):
        code, s = self.pick("bracket")
        self.assertEqual(code, 0)
        self.assertTrue(s["support"]["enable_support"])
        self.assertEqual(s["support"]["type"], "normal(auto)")
        self.assertEqual(s["support"]["style"], "snug")
        self.assertEqual(s["overrides"]["enable_support"]["source"], "GR2")
        self.assertNotIn("max_bridge_length", s["overrides"])

    def test_cantilever_gets_supports(self):
        code, s = self.pick("cantilever")
        self.assertEqual(code, 0)
        self.assertTrue(s["support"]["enable_support"])
        self.assertTrue(s["support"]["cantilever"])
        self.assertEqual(s["support"]["type"], "normal(auto)")
        self.assertNotIn("max_bridge_length", s["overrides"])

    def test_tall_thin_part_slows_walls_and_adds_brim(self):
        code, s = self.pick("column")
        self.assertEqual(code, 0)
        self.assertTrue(s["geo"]["tall_thin"])
        self.assertEqual(self.eff(s, "outer_wall_speed"), 150.0)
        self.assertEqual(self.eff(s, "inner_wall_speed"), 225.0)
        self.assertEqual(s["overrides"]["brim_type"]["value"], "auto_brim")
        self.assertIn("GR1", s["rules_applied"])

    def test_priority_picks_the_table_edge(self):
        _, strong = self.pick("box", "--class", "strength", "--priority", "прочность")
        _, fast = self.pick("box", "--class", "strength", "--priority", "скорость")
        self.assertEqual(self.eff(strong, "wall_loops"), 6.0)
        self.assertEqual(self.eff(strong, "sparse_infill_density"), 25.0)
        self.assertEqual(self.eff(fast, "wall_loops"), 4.0)
        self.assertEqual(self.eff(fast, "sparse_infill_density"), 20.0)
        self.assertEqual(strong["process_base"], "0.20mm Strength @BBL A1")

    def test_decor_with_supports_forced(self):
        code, s = self.pick("box", "--class", "decor", "--supports", "on")
        self.assertEqual(code, 0)
        self.assertEqual(s["process_base"], "0.12mm High Quality @BBL A1")
        self.assertEqual(s["support"]["type"], "tree(auto)")
        self.assertEqual(s["support"]["style"], "tree_slim")

    def test_vase_mode(self):
        code, s = self.pick("box", "--class", "vase")
        self.assertEqual(code, 0)
        self.assertEqual(self.eff(s, "spiral_mode"), 1.0)
        self.assertFalse(s["support"]["enable_support"])
        self.assertTrue(s["validation"]["ok"], s["validation"]["errors"])

    def test_tpu_ams_compatibility(self):
        code, s = self.pick("box", "--material", "tpu", "--ams", "lite")
        self.assertEqual(code, 1)
        self.assertTrue(rules(s, "errors", "PG5"))
        self.assertEqual(s["class"], "flexible")
        code, s = self.pick("box", "--material", "tpu", "--ams", "unknown")
        self.assertEqual(code, 0)
        self.assertTrue(rules(s, "warnings", "PG5"))
        self.assertFalse(rules(s, "errors", "PG5"))
        code, s = self.pick("box", "--filament", "Bambu TPU for AMS @BBL A1", "--ams", "lite")
        self.assertEqual(code, 0)
        self.assertFalse(rules(s, "errors", "PG5"))
        self.assertFalse(rules(s, "warnings", "PG5"))
        code, s = self.pick("box", "--filament", "Bambu TPU for AMS @BBL A1", "--ams", "unknown")
        self.assertEqual(code, 0)
        self.assertTrue(rules(s, "warnings", "PG5"))
        self.assertFalse(rules(s, "errors", "PG5"))
        for ams in ("hub", "none"):
            with self.subTest(ams=ams):
                code, s = self.pick("box", "--material", "tpu", "--ams", ams)
                self.assertEqual(code, 0)
                self.assertFalse(rules(s, "errors", "PG5"))
                self.assertFalse(rules(s, "warnings", "PG5"))

    def test_pla_cf_needs_hardened_nozzle(self):
        code, s = self.pick("box", "--material", "pla-cf")
        self.assertEqual(code, 1)
        self.assertTrue(rules(s, "errors", "PG2"))
        code, s = self.pick("box", "--material", "pla-cf", "--hardened-nozzle")
        self.assertEqual(code, 0)
        self.assertEqual(rules(s, "errors", "PG2"), [])

    def test_rotate_writes_oriented_stl(self):
        code, s = self.pick("bracket", "--rotate", "1")
        self.assertEqual(code, 0)
        rotated = self.root / "bracket_rot1.stl"
        self.assertTrue(rotated.is_file())
        self.assertEqual(s["model"], str(rotated))
        self.assertEqual(s["orientation"]["rank"], 1)

    def test_without_geometry_confidence_is_low(self):
        code, s = self.pick("box", "--no-geo")
        self.assertEqual(code, 0)
        self.assertFalse(s["geo"]["available"])
        self.assertEqual(s["confidence"], "low")
        self.assertFalse(s["support"]["enable_support"])

    def test_supports_on_without_geometry_writes_overrides(self):
        code, s = self.pick("box", "--no-geo", "--supports", "on")
        self.assertEqual(code, 0)
        self.assertTrue(s["support"]["enable_support"])
        self.assertEqual(self.eff(s, "enable_support"), 1.0)
        ctx = ps.Context(s["printer"], s["process_base"], s["filament"])
        self.assertEqual(ps.effective(s, "support_type", ctx), s["support"]["type"])
        self.assertIn("max_bridge_length", s["overrides"])

    def test_supports_off_overrides_enabled_base(self):
        class FakeContext:
            process = {"enable_support": 1}
            filament_type = "PETG"

            def base_for(self, spec):
                return self.process

        builder = ps.Builder(FakeContext())
        geo = ps.gr.build_report(self.meshes["box"], 30.0, orient=False, with_holes=False, samples=0)
        support = ps.support_decision(geo, builder, "household", "off")
        self.assertFalse(support["enable_support"])
        self.assertEqual(builder.overrides["enable_support"]["value"], 0)

    def test_preflight_error_blocks_pick(self):
        tiny = self.meshes["box"].copy()
        tiny.apply_scale(0.01)
        stl = self.root / "tiny.stl"
        tiny.export(stl)
        out = self.root / "tiny_settings.json"
        code = ps.main(["pick", str(stl), "--samples", "0", "--out", str(out)])
        self.assertEqual(code, 1)
        settings = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(rules(settings, "errors", "PRE1"))

    def test_vase_with_forced_supports_is_rejected(self):
        code, s = self.pick("box", "--class", "vase", "--supports", "on")
        self.assertEqual(code, 1)
        self.assertTrue(s["support"]["enable_support"])
        self.assertTrue(rules(s, "errors", "V5"))

    def test_class_comes_from_words(self):
        self.assertEqual(ps.parse_class("корпус для платы, должно быть прочно"), "household")
        self.assertEqual(ps.parse_class("фигурка персонажа"), "decor")
        _, s = self.pick("box", "--request", "напиши текст на табличке")
        self.assertEqual(s["class"], "text")
        _, s = self.pick("box", "--request", "непонятно что")
        self.assertEqual(s["class"], "household")
        self.assertIn("класс не указан", " ".join(s["assumptions"]))

    def test_only_whitelisted_keys_with_reasons(self):
        for name in ("box", "bracket", "cantilever", "column"):
            with self.subTest(name=name):
                _, s = self.pick(name)
                for section in ("overrides", "filament_overrides"):
                    for key, item in s[section].items():
                        self.assertIn(key, ps.RULES)
                        self.assertNotIn(key, ps.WHITELIST["forbidden"])
                        self.assertTrue(item["reason"], key)
                        self.assertTrue(item["source"], key)
                self.assertTrue(s["validation"]["ok"], s["validation"]["errors"])


class GeometryRuleTests(unittest.TestCase):
    def test_thin_wall_preserves_preset_and_prompts_preview(self):
        class FakeContext:
            process = {"wall_generator": "arachne", "detect_thin_wall": 0}
            filament_type = "PLA"

            def base_for(self, spec):
                return self.process

        builder = ps.Builder(FakeContext())
        geo = {
            "preflight": {"min_wall": {"min": 1.0}, "shells": 1},
            "tall_thin": {"tall_thin": False},
            "flat": {"bottom_area_mm2": 0, "top_area_mm2": 0},
            "holes": {"horizontal": []},
        }
        ps.apply_geometry_rules(geo, builder, "household", "appearance")
        self.assertNotIn("wall_generator", builder.overrides)
        self.assertNotIn("detect_thin_wall", builder.overrides)
        self.assertTrue(any("Line Type" in check for check in builder.checks))
        self.assertIn("GR6", builder.rules)
        self.assertTrue(builder.warnings)

    def test_line_types_only_count_generated_plate_features(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "plate_1.gcode").write_text(
                "; FEATURE: Outer wall\n; FEATURE: Bridge\n; FEATURE: Outer wall\n",
                encoding="utf-8",
            )
            (root / "other.gcode").write_text("; FEATURE: ignored", encoding="utf-8")
            self.assertEqual(ps._line_types(root), {"Bridge": 1, "Outer wall": 2})


class AppliedTests(unittest.TestCase):
    def project(self, root, config):
        path = root / "project.3mf"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Metadata/project_settings.config", json.dumps(config))
        return path

    def test_missing_override_key_is_reported(self):
        with tempfile.TemporaryDirectory(prefix="print-settings-applied-") as temp:
            project = self.project(Path(temp), {"wall_loops": "3"})
            settings = {"overrides": {"wall_loops": {"value": 3}, "brim_type": {"value": "auto_brim"}}}
            result = ps.applied_from_project(project, settings)
            self.assertTrue(result["checked"])
            self.assertEqual(list(result["not_applied"]), ["brim_type"])

    def test_swap_is_used_for_expected_values(self):
        with tempfile.TemporaryDirectory(prefix="print-settings-applied-") as temp:
            project = self.project(Path(temp), {"enable_support": "1"})
            settings = {"overrides": {"enable_support": {"value": 0}}}
            result = ps.applied_from_project(project, settings, swap={"enable_support": 1})
            self.assertEqual(result["not_applied"], {})

    def test_unreadable_project_is_not_success(self):
        with tempfile.TemporaryDirectory(prefix="print-settings-applied-") as temp:
            project = Path(temp) / "project.3mf"
            project.write_bytes(b"not a zip")
            result = ps.applied_from_project(project, {"overrides": {}})
            self.assertFalse(result["checked"])
            self.assertIn("note", result)


@unittest.skipUnless(STUDIO and sc.find_slicer(), "Bambu Studio not installed")
class SliceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="print-settings-slice-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def pick(self, name, *extra):
        stl = self.root / f"{name}.stl"
        shapes()[name].export(stl)
        out = self.root / f"{name}_settings.json"
        code = ps.main(["pick", str(stl), "--samples", "20", "--out", str(out), *extra])
        self.assertEqual(code, 0)
        return out

    def test_slice_applies_settings(self):
        out = self.pick("bracket", "--ams", "lite")
        keep = self.root / "keep"
        code = ps.main(["slice", str(out), "--baseline", "--keep", str(keep)])
        self.assertEqual(code, 0)
        s = json.loads(out.read_text(encoding="utf-8"))
        run = s["slicer"]["runs"][0]
        self.assertTrue(run["ok"], run["message"])
        self.assertTrue(run["support_used"])
        self.assertEqual(run["applied"]["not_applied"], {})
        self.assertTrue((keep / "sliced.gcode.3mf").is_file())
        self.assertTrue((keep / "baseline" / "sliced.gcode.3mf").is_file())
        self.assertTrue(s["slicer"]["runs"][1]["applied_ok"])
        profile = run["process_profile"]
        base_profile = s["slicer"]["runs"][1]["process_profile"]
        self.assertEqual(json.loads((keep / "process_profile.json").read_text(encoding="utf-8")), profile)
        self.assertEqual(json.loads((keep / "baseline" / "process_profile.json").read_text(encoding="utf-8")),
                         base_profile)
        self.assertEqual(profile["physical"], {"nozzle_mm": None, "plate": None, "ams": "lite", "filament": None})
        self.assertEqual(profile["studio_version_source"], "gcode_header")
        self.assertIn("enable_support", profile["process_override_keys"])
        self.assertEqual(base_profile["process_override_keys"], [])
        self.assertNotEqual(profile["presets"]["process"]["sha256"], base_profile["presets"]["process"]["sha256"])

    def test_thin_wall_saves_a_profile_for_each_variant(self):
        stl = self.root / "coupon.stl"
        shapes()["box"].export(stl)
        keep = self.root / "keep"
        code = ps.main(["thin-wall", str(stl), "--kind", "wall", "--thickness-mm", "0.85", "--span-mm", "20",
                        "--orientation", "вертикально", "--keep", str(keep)])
        self.assertEqual(code, 0)
        saved, = keep.glob("thin-wall-*")
        report = json.loads((saved / "report.json").read_text(encoding="utf-8"))
        profiles = {}
        for mode, variant in report["variants"].items():
            profile = variant["process_profile"]
            self.assertEqual(profile, json.loads((saved / mode / "process_profile.json").read_text(encoding="utf-8")))
            self.assertEqual(profile["physical"]["ams"], "unknown")
            profiles[mode] = profile
        self.assertNotEqual(profiles["classic"]["presets"]["process"]["sha256"],
                            profiles["arachne"]["presets"]["process"]["sha256"])

    def test_slicer_warning_turns_supports_on(self):
        out = self.pick("cantilever", "--supports", "off")
        keep = self.root / "keep"
        code = ps.main(["slice", str(out), "--keep", str(keep)])
        self.assertEqual(code, 0)
        s = json.loads(out.read_text(encoding="utf-8"))
        runs = s["slicer"]["runs"]
        self.assertEqual(len(runs), 2, [r["label"] for r in runs])
        self.assertFalse(runs[0]["support_used"])
        self.assertTrue(runs[1]["support_used"])
        self.assertEqual(s["suggested_supports"]["enable_support"], 1)
        self.assertTrue((keep / "sliced.gcode.3mf").is_file())
        self.assertTrue((keep / "suggested_supports" / "sliced.gcode.3mf").is_file())
        self.assertTrue(all(r["applied_ok"] for r in runs))

    def test_slice_refuses_unvalidated_settings(self):
        stl = self.root / "box.stl"
        shapes()["box"].export(stl)
        out = self.root / "box_settings.json"
        self.assertEqual(ps.main(["pick", str(stl), "--samples", "20", "--out", str(out),
                                  "--material", "pla-cf"]), 1)
        self.assertEqual(ps.main(["slice", str(out)]), 1)
        self.assertNotIn("slicer", json.loads(out.read_text(encoding="utf-8")))
        self.assertEqual(ps.main(["slice", str(out), "--force"]), 0)

    def test_slice_refuses_failed_preflight(self):
        tiny = shapes()["box"].copy()
        tiny.apply_scale(0.01)
        stl = self.root / "tiny.stl"
        tiny.export(stl)
        out = self.root / "tiny_settings.json"
        self.assertEqual(ps.main(["pick", str(stl), "--samples", "0", "--out", str(out)]), 1)
        self.assertEqual(ps.main(["slice", str(out)]), 1)
        self.assertNotIn("slicer", json.loads(out.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
