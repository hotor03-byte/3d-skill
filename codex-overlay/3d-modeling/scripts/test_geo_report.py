"""Тесты geo_report на построенных сетках: нависания, грань на столе, мост и консоль, отверстия,
высокая тонкая деталь, варианты положения, коды возврата.

Запуск: python -X utf8 test_geo_report.py   (нужны trimesh, numpy, scipy, manifold3d)
"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).parent))
import geo_report


def box(sx, sy, sz, x=0.0, y=0.0, z=0.0):
    mesh = trimesh.creation.box(extents=(sx, sy, sz))
    mesh.apply_translation((x, y, z))
    return mesh


def union(*parts):
    return trimesh.boolean.union(list(parts), engine="manifold")


def cylinder(radius, height, axis="z"):
    mesh = trimesh.creation.cylinder(radius=radius, height=height, sections=48)
    if axis == "x":
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    elif axis == "y":
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
    elif axis != "z":
        raise ValueError(f"неизвестная ось: {axis}")
    return mesh


def difference(part, *cutters):
    return trimesh.boolean.difference([part, *cutters], engine="manifold")


def shapes():
    return {
        "box": box(30, 20, 10),
        "bracket": union(box(60, 40, 5, z=2.5), box(10, 40, 50, x=-25, z=30), box(50, 20, 4, x=0, z=53)),
        "window": difference(box(60, 6, 40), box(20, 10, 12, x=10)),
        "cantilever": union(box(10, 20, 40, x=-15), box(40, 10, 4, x=5, z=22)),
        "column": union(box(60, 60, 4, z=2), box(8, 8, 80, x=26, y=26, z=44)),
        "plate": box(60, 60, 84),
        "vertical_hole": difference(cylinder(15, 50), cylinder(4, 60)),
        "side_hole": difference(box(30, 30, 50), cylinder(3, 60, axis="y")),
    }


def report(mesh, **kw):
    kw.setdefault("samples", 20)
    kw.setdefault("with_holes", False)
    return geo_report.build_report(mesh, 30.0, orient=kw.pop("orient", False), **kw)


class GeoReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meshes = shapes()

    def test_box_has_no_overhang_and_bottom_is_excluded(self):
        rep = report(self.meshes["box"])
        self.assertEqual(rep["overhang"]["area_mm2"], 0.0)
        self.assertEqual(rep["overhang_regions"], [])
        self.assertAlmostEqual(rep["overhang"]["bottom_excluded_mm2"], 600.0, delta=1.0)
        self.assertEqual(rep["flat"]["bottom_area_mm2"], 600.0)
        self.assertFalse(rep["tall_thin"]["tall_thin"])
        self.assertTrue(rep["preflight"]["ok"])

    def test_angle_is_measured_from_horizontal(self):
        def one(faces, vertices=[[0, 0, 0], [0, 1, 0], [1, 1, 1]]):
            return trimesh.Trimesh(vertices=vertices, faces=[faces], process=False)
        self.assertAlmostEqual(geo_report.face_angles(one([0, 1, 2]))[0], 45.0)
        self.assertAlmostEqual(geo_report.face_angles(one([0, 2, 1]))[0], 135.0)
        flat = trimesh.Trimesh(vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces=[[0, 2, 1]], process=False)
        self.assertEqual(geo_report.face_angles(flat)[0], 0.0)
        wall = trimesh.Trimesh(vertices=[[0, 0, 0], [1, 0, 0], [1, 0, 1]], faces=[[0, 2, 1]], process=False)
        self.assertEqual(geo_report.face_angles(wall)[0], 90.0)

    def test_bracket_shelf_is_overhang_above_model(self):
        rep = report(self.meshes["bracket"])
        region = rep["overhang_regions"][0]
        self.assertAlmostEqual(region["area_mm2"], 900.0, delta=1.0)
        self.assertAlmostEqual(region["mean_angle_deg"], 0.0, delta=0.5)
        self.assertEqual(region["model_below"], 1.0)
        self.assertFalse(region["bridge_like"])
        self.assertGreater(rep["overhang"]["share"], 0.05)
        self.assertEqual(rep["preflight"]["shells"], 1)

    def test_window_is_a_bridge_cantilever_is_not(self):
        window = report(self.meshes["window"])["overhang_regions"][0]
        self.assertEqual(window["anchored_ends"], 2)
        self.assertTrue(window["bridge_like"])
        arm = report(self.meshes["cantilever"])["overhang_regions"][0]
        self.assertNotEqual(arm["anchored_ends"], 2)
        self.assertFalse(arm["bridge_like"])
        self.assertEqual(arm["model_below"], 0.0)

    def test_tall_thin_by_sections_not_bbox(self):
        self.assertTrue(report(self.meshes["column"])["tall_thin"]["tall_thin"])
        plate = report(self.meshes["plate"])["tall_thin"]
        self.assertFalse(plate["tall_thin"])
        self.assertLess(plate["slenderness"], 2.0)

    def test_holes(self):
        for axis, dimension in (("x", 0), ("y", 1), ("z", 2)):
            with self.subTest(axis=axis):
                self.assertAlmostEqual(cylinder(3, 60, axis=axis).extents[dimension], 60.0)
        vertical = report(self.meshes["vertical_hole"], with_holes=True)["holes"]["vertical"]
        self.assertEqual(len(vertical), 1)
        self.assertEqual(vertical[0]["shape"], "round")
        self.assertAlmostEqual(vertical[0]["d_max"], 8.0, delta=0.15)
        self.assertEqual(len(vertical[0]["center"]), 3)
        moved = self.meshes["side_hole"].copy()
        moved.apply_translation([0, 25, 0])
        horizontal = report(moved, with_holes=True)["holes"]["horizontal"]
        self.assertEqual(len(horizontal), 1)
        self.assertEqual(horizontal[0]["axis"], "y")
        self.assertAlmostEqual(horizontal[0]["d_max"], 6.0, delta=0.15)
        self.assertEqual(len(horizontal[0]["center"]), 3)
        self.assertAlmostEqual(horizontal[0]["center"][1], 25.0, delta=1.0)
        self.assertGreaterEqual(horizontal[0]["sections"], 2)

    def test_hole_measurement_failure_is_reported(self):
        from unittest.mock import patch
        with patch.object(geo_report, "section_loops", side_effect=RuntimeError("сбой сечения")):
            holes = report(self.meshes["box"], with_holes=True)["holes"]
        self.assertEqual(holes["vertical"], [])
        self.assertEqual(holes["horizontal"], [])
        self.assertIn("сбой сечения", holes["note"])

    def test_inverted_closed_mesh_is_rejected(self):
        mesh = self.meshes["box"].copy()
        mesh.invert()
        rep = report(mesh)
        self.assertTrue(rep["preflight"]["watertight"])
        self.assertFalse(rep["preflight"]["positive_volume"])
        self.assertFalse(rep["preflight"]["ok"])
        self.assertIn("orientation", [i["code"] for i in rep["preflight"]["issues"]])

    def test_small_hole_ceiling_is_a_bridge(self):
        rep = report(self.meshes["side_hole"])
        self.assertLess(rep["overhang"]["share"], 0.05)
        self.assertTrue(all(r["bridge_like"] for r in rep["overhang_regions"]))

    def test_preflight_units(self):
        rep = report(box(0.3, 0.3, 0.3))
        self.assertFalse(rep["preflight"]["ok"])
        self.assertIn("units", [i["code"] for i in rep["preflight"]["issues"]])

    def test_orientation_finds_position_without_overhang(self):
        cands = report(self.meshes["bracket"], orient=True)["orientation"]
        self.assertEqual(cands[0]["rank"], 1)
        self.assertEqual(cands[0]["normal"], [-1.0, 0.0, 0.0])
        self.assertLess(cands[0]["overhang_share"], 0.01)
        self.assertTrue(cands[0]["fits_bed"])
        current = next(c for c in cands if c["normal"] == [0.0, 0.0, -1.0])
        self.assertAlmostEqual(current["overhang_share"], report(self.meshes["bracket"])["overhang"]["share"])

    def test_cli_exit_codes_and_rotated_file(self):
        with tempfile.TemporaryDirectory(prefix="geo-report-test-") as temp:
            root = Path(temp)
            self.meshes["bracket"].export(root / "bracket.stl")
            self.assertEqual(geo_report.main([str(root / "bracket.stl"), "--out", str(root / "geo.json")]), 0)
            self.assertTrue((root / "geo.json").is_file())
            self.assertEqual(geo_report.main([str(root / "missing.stl")]), 2)
            code = geo_report.main([str(root / "bracket.stl"), "--no-holes", "--json", "--samples", "0",
                                    "--write-rotated", "1", str(root / "rotated.stl")])
            self.assertEqual(code, 0)
            moved = trimesh.load(str(root / "rotated.stl"), force="mesh")
            self.assertLess(report(moved)["overhang"]["share"], 0.01)
            self.assertEqual(geo_report.main([str(root / "bracket.stl"), "--write-rotated", "99", str(root / "x.stl")]), 2)
            tiny = box(0.3, 0.3, 0.3)
            tiny.export(root / "tiny.stl")
            self.assertEqual(geo_report.main([str(root / "tiny.stl"), "--json", "--samples", "0"]), 1)


if __name__ == "__main__":
    unittest.main()
