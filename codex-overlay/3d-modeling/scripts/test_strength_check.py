"""Тесты strength_check: формулы сопромата, направление слоёв, сечение по STL.

Запуск: python -X utf8 test_strength_check.py   (нужны trimesh, numpy; рядом spec_check.py)
"""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import trimesh

sys.path.insert(0, str(Path(__file__).parent))
import strength_check


class StrengthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="strength-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_cases(self, cases, material="PETG", parts=None):
        spec = {"material": material, "cases": cases}
        if parts:
            spec["parts"] = parts
        path = self.root / "loads.json"
        path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return strength_check.run(path)

    def by_id(self, rep):
        return {r["id"]: r for r in rep["cases"]}

    def test_cantilever_formula_and_layers(self):
        rep = self.run_cases([
            {"id": "flat", "type": "cantilever", "axis": "x", "L": 50, "F": 10,
             "force_dir": "z", "b": 20, "h": 5, "layers": "z"},
            {"id": "standing", "type": "cantilever", "axis": "x", "L": 50, "F": 10,
             "force_dir": "z", "b": 20, "h": 5, "layers": "x"},
            {"id": "overload", "type": "cantilever", "axis": "x", "L": 50, "F": 100,
             "force_dir": "z", "b": 20, "h": 5, "layers": "z"},
        ])
        r = self.by_id(rep)
        self.assertEqual(r["flat"]["verdict"], "PASS")
        self.assertAlmostEqual(r["flat"]["stress_MPa"], 6.0, delta=0.01)
        self.assertAlmostEqual(r["flat"]["SF"], 50 / 6, delta=0.01)
        self.assertAlmostEqual(r["flat"]["deflection_mm"], 4 * 10 * 50**3 / (2100 * 20 * 5**3), delta=0.01)
        # печать «стоя»: растяжение поперёк слоёв -> uts_z 30
        self.assertAlmostEqual(r["standing"]["allowable_MPa"], 30.0, delta=0.01)
        self.assertAlmostEqual(r["standing"]["SF"], 5.0, delta=0.01)
        self.assertEqual(r["overload"]["verdict"], "FAIL")

    def test_simply_supported(self):
        rep = self.run_cases([
            {"id": "beam", "type": "simply_supported", "axis": "x", "L": 100, "F": 10,
             "force_dir": "z", "b": 20, "h": 5, "layers": "z"},
        ])
        r = rep["cases"][0]
        self.assertAlmostEqual(r["stress_MPa"], 3.0, delta=0.01)
        self.assertAlmostEqual(r["deflection_mm"], 10 * 100**3 / (4 * 2100 * 20 * 5**3), delta=0.01)
        self.assertEqual(r["verdict"], "PASS")

    def test_deflection_limit(self):
        rep = self.run_cases([
            {"id": "soft", "type": "cantilever", "axis": "x", "L": 50, "F": 10,
             "force_dir": "z", "b": 20, "h": 5, "layers": "z", "defl_max": 0.5},
        ])
        self.assertEqual(rep["cases"][0]["verdict"], "FAIL")
        self.assertIn("прогиб", rep["cases"][0]["note"])

    def test_pin_shear(self):
        rep = self.run_cases([
            {"id": "double", "type": "pin_shear", "axis": "z", "d": 5, "F": 100,
             "planes": 2, "layers": "z"},
            {"id": "single", "type": "pin_shear", "axis": "z", "d": 5, "F": 100,
             "planes": 1, "layers": "z"},
            {"id": "lying", "type": "pin_shear", "axis": "x", "d": 5, "F": 100,
             "planes": 2, "layers": "z"},
        ])
        r = self.by_id(rep)
        tau2 = 100 / (2 * math.pi * 25 / 4)
        self.assertAlmostEqual(r["double"]["stress_MPa"], tau2, delta=0.01)
        self.assertAlmostEqual(r["double"]["allowable_MPa"], 30.0, delta=0.01)
        self.assertAlmostEqual(r["single"]["stress_MPa"], 2 * tau2, delta=0.01)
        # ось лежит (ось x поперёк нормали слоёв z) -> срез поперёк слоёв, 0.6*30=18
        self.assertAlmostEqual(r["lying"]["allowable_MPa"], 18.0, delta=0.01)
        self.assertEqual(r["double"]["verdict"], "PASS")

    def test_column_buckling(self):
        rep = self.run_cases([
            {"id": "pinned", "type": "column", "axis": "z", "L": 100, "F": 100,
             "b": 10, "h": 10, "end": "pinned", "layers": "z"},
            {"id": "free", "type": "column", "axis": "z", "L": 100, "F": 100,
             "b": 10, "h": 10, "end": "fixed-free", "layers": "z"},
        ])
        r = self.by_id(rep)
        F_cr = math.pi**2 * 2100 * (10 * 10**3 / 12) / 100**2
        self.assertAlmostEqual(r["pinned"]["F_cr_N"], F_cr, delta=1.0)
        self.assertAlmostEqual(r["free"]["F_cr_N"], F_cr / 4, delta=1.0)
        self.assertEqual(r["pinned"]["verdict"], "PASS")
        self.assertEqual(r["free"]["verdict"], "PASS")  # SF ~4.3 > 2

    def test_tensile_layer_direction(self):
        rep = self.run_cases([
            {"id": "xy", "type": "tensile", "axis": "x", "d": 5, "F": 500, "layers": "z"},
            {"id": "z", "type": "tensile", "axis": "z", "d": 5, "F": 500, "layers": "z"},
        ])
        r = self.by_id(rep)
        sigma = 500 / (math.pi * 25 / 4)
        self.assertAlmostEqual(r["xy"]["stress_MPa"], sigma, delta=0.01)
        self.assertEqual(r["xy"]["verdict"], "FAIL")  # SF 1.96 < 2
        self.assertAlmostEqual(r["z"]["allowable_MPa"], 30.0, delta=0.01)
        self.assertEqual(r["z"]["verdict"], "FAIL")

    def test_section_from_stl(self):
        beam = trimesh.creation.box(extents=(50, 20, 5))  # ось x, сила z -> h=5, b=20
        path = self.root / "beam.stl"
        beam.export(path)
        rep = self.run_cases([
            {"id": "measured", "type": "cantilever", "axis": "x", "L": 50, "F": 10,
             "force_dir": "z", "section": {"part": "beam", "axis": "x", "at": 0}, "layers": "z"},
        ], parts={"beam": "beam.stl"})
        r = rep["cases"][0]
        self.assertEqual(r["verdict"], "PASS", r.get("note"))
        self.assertAlmostEqual(r["stress_MPa"], 6.0, delta=0.01)
        self.assertEqual(r["b"], 20.0)
        self.assertEqual(r["h"], 5.0)

    def test_hollow_section_warns(self):
        outer = trimesh.creation.box(extents=(50, 20, 10))
        inner = trimesh.creation.box(extents=(60, 14, 4))
        tube = trimesh.boolean.difference([outer, inner], engine="manifold")
        path = self.root / "tube.stl"
        tube.export(path)
        rep = self.run_cases([
            {"id": "tube", "type": "cantilever", "axis": "x", "L": 50, "F": 10,
             "force_dir": "z", "section": {"part": "tube", "axis": "x", "at": 0}, "layers": "z"},
        ], parts={"tube": "tube.stl"})
        self.assertIn("полое", rep["cases"][0]["note"])

    def test_custom_material_and_bad_type(self):
        rep = self.run_cases([
            {"id": "custom", "type": "tensile", "axis": "x", "d": 5, "F": 100,
             "layers": "z"},
            {"id": "bad", "type": "unknown", "F": 1},
        ])
        r = self.by_id(rep)
        self.assertEqual(r["bad"]["verdict"], "ERROR")
        self.assertEqual(rep["verdict"], "FAIL")


if __name__ == "__main__":
    unittest.main(verbosity=2)