"""Тесты spec_check на реальных STL: отверстия, стенка, зазор, коллизия, габариты, тела.

Запуск: python -X utf8 test_spec_check.py   (нужны trimesh, numpy, scipy, manifold3d)
"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).parent))
import spec_check


def plate_with_holes(holes, size=(100, 60, 10)):
    """Плита с центром в нуле; holes: список (cx, cy, r) или (cx, cy, half, 'square')."""
    box = trimesh.creation.box(extents=size)
    cutters = []
    for h in holes:
        if len(h) == 4:
            c = trimesh.creation.box(extents=(2 * h[2], 2 * h[2], size[2] + 10))
        else:
            c = trimesh.creation.cylinder(radius=h[2], height=size[2] + 10)
        c.apply_translation((h[0], h[1], 0))
        cutters.append(c)
    return trimesh.boolean.difference([box] + cutters, engine="manifold")


class SpecCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="spec-check-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def save(self, name, mesh):
        path = self.root / f"{name}.stl"
        mesh.export(path)
        return path

    def write_spec(self, parts, requirements, default_tol=0.2):
        spec = {"parts": parts, "default_tol": default_tol, "requirements": requirements}
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return path

    def write_before(self, parts):
        baseline = self.root / "снимки" / "до.json"
        baseline.parent.mkdir()
        baseline.write_text(json.dumps(parts), encoding="utf-8")
        return baseline

    def run_spec(self, parts, requirements, default_tol=0.2):
        return spec_check.run(self.write_spec(parts, requirements, default_tol))

    def test_before_after_detects_shrunken_and_missing_holes(self):
        self.save("prior", plate_with_holes([(0, 0, 4), (25, 0, 4)]))
        self.save("current", plate_with_holes([(0, 0, 3.8)]))
        spec = self.write_spec({"plate": "current.stl"}, [
            {"id": "bbox", "type": "bbox", "part": "plate", "size": [100, 60, 10],
             "tol": [0.3, 0.2, 0.1]},
            {"id": "narrowed", "type": "hole", "part": "plate", "at": [0, 0], "d": 8},
            {"id": "removed", "type": "hole", "part": "plate", "at": [25, 0], "d": 8},
        ])
        baseline = self.write_before({"plate": "../prior.stl"})
        output = self.root / "report.json"
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = spec_check.main([str(spec), "--before", str(baseline), "--out", str(output)])
        self.assertEqual(code, 1)
        self.assertIn("До", buffer.getvalue())
        report = json.loads(output.read_text(encoding="utf-8"))
        comparison = report["comparison"]
        self.assertEqual(comparison["regressions"], ["narrowed", "removed"])
        self.assertNotEqual(comparison["before_mesh_sha256"]["plate"], report["mesh_sha256"]["plate"])
        bbox, narrowed, removed = comparison["requirements"]
        self.assertEqual(bbox["delta"], [0, 0, 0])
        self.assertEqual(narrowed["before"]["verdict"], "PASS")
        self.assertEqual(narrowed["after"]["verdict"], "FAIL")
        self.assertAlmostEqual(narrowed["delta"]["d"], -0.4, delta=0.015)
        self.assertEqual(removed["after"]["verdict"], "ERROR")
        self.assertIsNone(removed["delta"])

    def test_before_after_retains_prior_failure_and_unchanged_assembly_member(self):
        for name, width, x in [("prior", 3.0, 0), ("current", 2.0, 0),
                               ("other", 2.0, 4)]:
            part = trimesh.creation.box(extents=(width, 5, 5))
            part.apply_translation((x, 0, 0))
            self.save(name, part)
        spec = self.write_spec({"a": "current.stl", "b": "other.stl"}, [
            {"id": "prior_failure", "type": "wall_min", "part": "a", "min": 3.5},
            {"id": "gap", "type": "gap", "parts": ["a", "b"],
             "min": 1, "max": 3, "samples": 2000},
        ])
        baseline = self.write_before({"a": "../prior.stl"})
        report = spec_check.run(spec, baseline)
        comparison = report["comparison"]
        self.assertEqual(comparison, spec_check.run(spec, baseline)["comparison"])
        self.assertEqual(comparison["before_mesh_sha256"]["b"], report["mesh_sha256"]["b"])
        self.assertEqual(comparison["regressions"], [])
        wall, gap = comparison["requirements"]
        self.assertEqual(wall["status"], "still_failing")
        self.assertAlmostEqual(wall["delta"], -1, delta=0.005)
        self.assertEqual(gap["status"], "within_tolerance")
        self.assertAlmostEqual(gap["delta"], 0.5, delta=0.1)

    def test_before_after_unmeasured_baseline_is_explicit(self):
        self.save("prior", trimesh.creation.box(extents=(100, 60, 10)))
        self.save("plate", plate_with_holes([(0, 0, 4)]))
        spec = self.write_spec({"plate": "plate.stl"}, [
            {"id": "hole", "type": "hole", "part": "plate", "at": [0, 0], "d": 8},
            {"id": "unknown", "type": "unknown"},
        ])
        baseline = self.write_before({"plate": "../prior.stl"})
        comparison = spec_check.run(spec, baseline)["comparison"]
        hole, unknown = comparison["requirements"]
        self.assertEqual(hole["before"]["verdict"], "ERROR")
        self.assertEqual(hole["after"]["verdict"], "PASS")
        self.assertEqual(hole["status"], "unmeasured")
        self.assertIsNone(hole["delta"])
        self.assertEqual(unknown["status"], "unmeasured")
        self.assertEqual(comparison["regressions"], [])

    def test_before_after_assembly_open_mesh_does_not_prove_collision_check(self):
        box = trimesh.creation.box()
        self.save("prior", box)
        box.update_faces(np.arange(len(box.faces) - 1))
        self.save("current", box)
        box = trimesh.creation.box()
        box.apply_translation((3, 0, 0))
        self.save("other", box)
        spec = self.write_spec({"a": "current.stl", "b": "other.stl"}, [
            {"id": "gap", "type": "gap", "parts": ["a", "b"], "min": 1, "max": 3},
        ])
        baseline = self.write_before({"a": "../prior.stl"})
        comparison = spec_check.run(spec, baseline)["comparison"]
        gap, = comparison["requirements"]
        self.assertEqual(comparison["unmeasured"], ["gap"])
        self.assertEqual(gap["after"]["verdict"], "ERROR")
        self.assertEqual(gap["status"], "regression")
        self.assertIsNone(gap["after"]["collision_mm3"])
        self.assertIsNone(gap["collision_delta_mm3"])


    def test_before_after_rejects_non_stl_inputs(self):
        box = trimesh.creation.box(extents=[1, 2, 3])
        box.export(self.root / "part.stl")
        box.export(self.root / "in-meters.glb")
        spec = self.write_spec({"box": "part.stl"}, [])
        baseline = self.write_before({"box": "../in-meters.glb"})
        with self.assertRaisesRegex(ValueError, "STL"):
            spec_check.run(spec, baseline)
        spec = self.write_spec({"box": "in-meters.glb"}, [])
        baseline.write_text(json.dumps({"box": "../part.stl"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "STL"):
            spec_check.run(spec, baseline)


    def test_missing_before_file_is_cli_input_error(self):
        self.save("current", trimesh.creation.box())
        spec = self.write_spec({"box": "current.stl"}, [
            {"id": "bbox", "type": "bbox", "part": "box", "size": [1, 1, 1]},
        ])
        baseline = self.write_before({"box": "missing.stl"})
        output = self.root / "report.json"
        buffer = StringIO()
        with redirect_stderr(buffer):
            code = spec_check.main([str(spec), "--before", str(baseline), "--out", str(output)])
        self.assertEqual(code, 2)
        self.assertIn("missing.stl", buffer.getvalue())
        self.assertFalse(output.exists())

    def test_bbox(self):
        self.save("box", trimesh.creation.box(extents=(100, 60, 10)))
        rep = self.run_spec({"box": "box.stl"}, [
            {"id": "ok", "type": "bbox", "part": "box", "size": [100, 60, 10], "tol": 0.3},
            {"id": "bad", "type": "bbox", "part": "box", "size": [100, 65, 10], "tol": 0.3},
        ])
        self.assertEqual(rep["requirements"][0]["verdict"], "PASS")
        self.assertEqual(rep["requirements"][1]["verdict"], "FAIL")
        self.assertEqual(rep["verdict"], "FAIL")

    def test_hole_diameter_and_center(self):
        self.save("plate", plate_with_holes([(30, 20, 4.0)]))
        rep = self.run_spec({"plate": "plate.stl"}, [
            {"id": "ok", "type": "hole", "part": "plate", "axis": "z",
             "at": [30, 20], "d": 8.0, "tol": 0.2, "pos_tol": 0.5},
            {"id": "wrong_d", "type": "hole", "part": "plate", "axis": "z",
             "at": [30, 20], "d": 9.0, "tol": 0.2},
            {"id": "wrong_pos", "type": "hole", "part": "plate", "axis": "z",
             "at": [33, 20], "d": 8.0, "tol": 0.2, "pos_tol": 0.5},
        ])
        r = {x["id"]: x for x in rep["requirements"]}
        self.assertEqual(r["ok"]["verdict"], "PASS")
        self.assertAlmostEqual(r["ok"]["measured"]["d"], 8.0, delta=0.05)
        self.assertEqual(r["wrong_d"]["verdict"], "FAIL")
        self.assertEqual(r["wrong_pos"]["verdict"], "FAIL")

    def test_square_hole_fails_form(self):
        self.save("plate", plate_with_holes([(0, 0, 4.0, "square")]))
        rep = self.run_spec({"plate": "plate.stl"}, [
            {"id": "sq", "type": "hole", "part": "plate", "axis": "z",
             "at": [0, 0], "d": 8.0, "tol": 0.2},
        ])
        self.assertEqual(rep["requirements"][0]["verdict"], "FAIL")
        self.assertIn("не круглый", rep["requirements"][0]["note"])

    def test_hole_distance(self):
        self.save("plate", plate_with_holes([(-30, 0, 4.0), (30, 0, 4.0)]))
        rep = self.run_spec({"plate": "plate.stl"}, [
            {"id": "dist", "type": "hole_distance", "part": "plate", "axis": "z",
             "at": [[-30, 0], [30, 0]], "distance": 60.0, "tol": 0.2},
        ])
        self.assertEqual(rep["requirements"][0]["verdict"], "PASS")
        self.assertAlmostEqual(rep["requirements"][0]["measured"], 60.0, delta=0.05)

    def test_hole_along_x(self):
        plate = plate_with_holes([(0, 0, 4.0)], size=(10, 60, 100))
        plate = plate.copy()
        # отверстие вдоль X: плита в плоскости YZ, дырка сверлится по X
        cyl = trimesh.creation.cylinder(radius=4.0, height=20)
        cyl.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 1, 0)))
        cyl.apply_translation((0, 10, 20))
        mesh = trimesh.boolean.difference([plate, cyl], engine="manifold")
        self.save("plate_x", mesh)
        rep = self.run_spec({"p": "plate_x.stl"}, [
            {"id": "hx", "type": "hole", "part": "p", "axis": "x",
             "at": [10, 20], "d": 8.0, "tol": 0.2},
        ])
        self.assertEqual(rep["requirements"][0]["verdict"], "PASS",
                         rep["requirements"][0].get("note"))

    def test_wall_min(self):
        outer = trimesh.creation.box(extents=(50, 50, 30))
        inner = trimesh.creation.box(extents=(44, 44, 40))
        tube = trimesh.boolean.difference([outer, inner], engine="manifold")
        self.save("tube", tube)
        rep = self.run_spec({"tube": "tube.stl"}, [
            {"id": "ok", "type": "wall_min", "part": "tube", "min": 2.5, "samples": 600},
            {"id": "bad", "type": "wall_min", "part": "tube", "min": 3.5, "samples": 600},
        ])
        r = {x["id"]: x for x in rep["requirements"]}
        self.assertEqual(r["ok"]["verdict"], "PASS")
        self.assertAlmostEqual(r["ok"]["measured"], 3.0, delta=0.1)
        self.assertEqual(r["bad"]["verdict"], "FAIL")

    def test_gap_and_collision(self):
        socket = plate_with_holes([(0, 0, 4.1)])
        pin = trimesh.creation.cylinder(radius=3.9, height=10)
        self.save("socket", socket)
        self.save("pin", pin)
        rep = self.run_spec({"socket": "socket.stl", "pin": "pin.stl"}, [
            {"id": "fit", "type": "gap", "parts": ["pin", "socket"],
             "min": 0.1, "max": 0.35, "samples": 4000},
        ])
        r = rep["requirements"][0]
        self.assertEqual(r["verdict"], "PASS", r.get("note"))
        self.assertAlmostEqual(r["measured"], 0.2, delta=0.05)
        self.assertEqual(r["collision_mm3"], 0.0)

        big = trimesh.creation.cylinder(radius=4.3, height=10)
        self.save("big", big)
        rep = self.run_spec({"socket": "socket.stl", "big": "big.stl"}, [
            {"id": "tight", "type": "gap", "parts": ["big", "socket"], "min": 0.1},
        ])
        r = rep["requirements"][0]
        self.assertEqual(r["verdict"], "FAIL")
        self.assertGreater(r["collision_mm3"], 0.0)

    def test_components(self):
        a = trimesh.creation.box(extents=(10, 10, 10))
        b = trimesh.creation.box(extents=(10, 10, 10))
        b.apply_translation((20, 0, 0))
        two = trimesh.util.concatenate([a, b])
        self.save("two", two)
        rep = self.run_spec({"two": "two.stl"}, [
            {"id": "one", "type": "components", "part": "two", "count": 1},
            {"id": "two_ok", "type": "components", "part": "two", "count": 2},
        ])
        r = {x["id"]: x for x in rep["requirements"]}
        self.assertEqual(r["one"]["verdict"], "FAIL")
        self.assertEqual(r["two_ok"]["verdict"], "PASS")

    def test_missing_hole_is_error_not_pass(self):
        self.save("solid", trimesh.creation.box(extents=(100, 60, 10)))
        rep = self.run_spec({"solid": "solid.stl"}, [
            {"id": "hole", "type": "hole", "part": "solid", "axis": "z",
             "at": [0, 0], "d": 8.0},
        ])
        self.assertEqual(rep["requirements"][0]["verdict"], "ERROR")
        self.assertEqual(rep["verdict"], "FAIL")


if __name__ == "__main__":
    unittest.main(verbosity=2)
