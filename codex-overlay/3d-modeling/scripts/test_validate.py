import sys
import unittest
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_settings as ps


class TestValidate(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.bambu_installed = os.path.exists(
            os.path.expandvars(r"%APPDATA%/BambuStudio/system/BBL/process")
        )

    # Тесты для check_value

    def test_bool_values_ok(self):
        for val in [1, 0, True, False]:
            with self.subTest(val=val):
                result = ps.check_value("key", val, {"type": "bool"})
                self.assertEqual(result, [])

    def test_bool_invalid_value(self):
        result = ps.check_value("key", 2, {"type": "bool"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_int_valid(self):
        result = ps.check_value("key", 3, {"type": "int", "min": 0, "max": 8})
        self.assertEqual(result, [])

    def test_int_float_value_error(self):
        result = ps.check_value("key", 2.5, {"type": "int"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_int_out_of_max_error(self):
        result = ps.check_value("key", 10, {"type": "int", "max": 8})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_float_valid(self):
        result = ps.check_value("key", 0.2, {"type": "float", "min": 0, "max": 1})
        self.assertEqual(result, [])

    def test_percent_string_valid(self):
        result = ps.check_value("key", "15%", {"type": "percent"})
        self.assertEqual(result, [])

    def test_percent_number_valid(self):
        result = ps.check_value("key", 20, {"type": "percent"})
        self.assertEqual(result, [])

    def test_percent_invalid_string(self):
        result = ps.check_value("key", "abc", {"type": "percent"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_percent_over_100(self):
        result = ps.check_value("key", 150, {"type": "percent"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_speed_valid(self):
        result = ps.check_value("key", 300, {"type": "speed", "min": 5, "max": 500})
        self.assertEqual(result, [])

    def test_enum_case_insensitive_match(self):
        spec = {"type": "enum", "enum": ["tree(auto)", "normal(auto)"]}
        result = ps.check_value("key", "Tree(AUTO)", spec)
        self.assertEqual(result, [])

    def test_enum_invalid_value_error(self):
        spec = {"type": "enum", "enum": ["tree(auto)", "normal(auto)"]}
        result = ps.check_value("key", "bogus", spec)
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_enum_soft_warning_only(self):
        spec = {"type": "enum", "enum": ["tree(auto)", "normal(auto)"], "soft": True}
        result = ps.check_value("key", "bogus", spec)
        has_warning = any(item[0] == "warning" for item in result)
        has_error = any(item[0] == "error" for item in result)
        self.assertTrue(has_warning)
        self.assertFalse(has_error)

    def test_none_value_error(self):
        result = ps.check_value("key", None, {"type": "float"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_float_invalid_string(self):
        result = ps.check_value("key", "abc", {"type": "float"})
        self.assertTrue(any(item[0] == "error" for item in result))

    def test_bambu_wall_ui_labels(self):
        self.assertEqual(ps.RULES["detect_thin_wall"]["ui"], "Процесс > Прочность > Обнаруживать тонкие стенки")
        self.assertEqual(ps.RULES["inner_wall_line_width"]["ui"], "Процесс > Качество > Внутренняя стенка")

    # Тесты для validate

    def test_empty_settings(self):
        result = ps.validate({})
        self.assertFalse(result["ok"])

    def _get_base_with_override(self, override_dict):
        base = {
            "printer": "Bambu Lab A1 0.4 nozzle",
            "process_base": "0.20mm Standard @BBL A1",
            "filament": "Bambu PETG Basic @BBL A1",
            "curr_bed_type": "Textured PEI Plate",
            "overrides": {},
            "filament_overrides": {},
        }
        base["overrides"].update(override_dict)
        return base

    def test_support_material_auto_int_error_V2(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "support_material_auto": {"value": 1, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V2" for e in result["errors"]))

    def test_neverseen_key_error_V2(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "neverseen_key": {"value": 1, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V2" for e in result["errors"]))

    def test_wall_loops_invalid_string_error_V3(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "wall_loops": {"value": "abc", "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V3" for e in result["errors"]))

    def test_sparse_infill_density_invalid_percent_error_V3(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "sparse_infill_density": {"value": "150%", "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V3" for e in result["errors"]))

    def test_brim_type_invalid_enum_error_V3(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "brim_type": {"value": "bogus", "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V3" for e in result["errors"]))

    def test_support_top_z_distance_zero_error_PG6(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "support_top_z_distance": {"value": 0, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "PG6" for e in result["errors"]))

    def test_pla_cf_without_hardened_nozzle_error_PG2(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = {
            "printer": "Bambu Lab A1 0.4 nozzle",
            "process_base": "0.20mm Standard @BBL A1",
            "filament": "Bambu PLA-CF @BBL A1",
            "curr_bed_type": "Textured PEI Plate",
            "overrides": {},
            "filament_overrides": {},
        }
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "PG2" for e in result["errors"]))

    def test_pla_cf_with_hardened_nozzle_ok(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = {
            "printer": "Bambu Lab A1 0.4 nozzle",
            "process_base": "0.20mm Standard @BBL A1",
            "filament": "Bambu PLA-CF @BBL A1",
            "curr_bed_type": "Textured PEI Plate",
            "overrides": {},
            "filament_overrides": {},
            "hardened_nozzle": True,
        }
        result = ps.validate(settings)
        pg2_errors = [e for e in result["errors"] if e["rule"] == "PG2"]
        self.assertEqual(pg2_errors, [])

    def test_retraction_length_petg_error_PG10(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "retraction_length": {"value": 3, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "PG10" for e in result["errors"]))

    def test_tpu_ams_lite_error_PG5(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = {
            "printer": "Bambu Lab A1 0.4 nozzle",
            "process_base": "0.20mm Standard @BBL A1",
            "filament": "Bambu TPU 95A @BBL A1",
            "curr_bed_type": "Textured PEI Plate",
            "overrides": {},
            "filament_overrides": {},
            "ams": "lite"
        }
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "PG5" for e in result["errors"]))

    def test_same_as_preset_info_V4(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "wall_loops": {"value": 2, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertTrue(result["ok"])
        self.assertTrue(any(e["rule"] == "V4" for e in result["infos"]))

    def test_layer_height_equal_nozzle_diameter_error_V5(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "layer_height": {"value": 0.4, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V5" for e in result["errors"]))

    def test_spiral_mode_with_support_error_V5(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "spiral_mode": {"value": 1, "reason": "т"},
            "enable_support": {"value": 1, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V5" for e in result["errors"]))

    def test_arachne_with_explicit_thin_wall_detection_error_V5(self):
        if not self.bambu_installed:
            self.skipTest("Bambu Studio not installed")
        settings = self._get_base_with_override({
            "wall_generator": {"value": "arachne", "reason": "т"},
            "detect_thin_wall": {"value": 1, "reason": "т"}
        })
        result = ps.validate(settings)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["rule"] == "V5" and e["key"] == "detect_thin_wall" for e in result["errors"]))
        del settings["overrides"]["detect_thin_wall"]
        result = ps.validate(settings)
        self.assertFalse(any(e["rule"] == "V5" and e["key"] == "detect_thin_wall" for e in result["errors"]))


if __name__ == "__main__":
    unittest.main()
