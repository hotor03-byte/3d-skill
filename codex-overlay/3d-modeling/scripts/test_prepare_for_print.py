"""Integration fixtures and regression checks using actual Blender and MCP."""
import json
import os
import tempfile
import asyncio
from datetime import timedelta
from pathlib import Path
import subprocess
import struct
import unittest

import trimesh

from printable_runtime import PYTHON, ROOT, NO_WINDOW


class PrepareIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="printable-tests-")
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        box = trimesh.creation.box(extents=[0.020, 0.030, 0.010])
        (cls.folder / "closed.glb").write_bytes(trimesh.Scene(box).export(file_type="glb"))
        plane = trimesh.Trimesh(vertices=[[0,0,0],[.020,0,0],[.020,0,.030],[0,0,.030]],
                               faces=[[0,1,2],[0,2,3]])
        (cls.folder / "open_plane.glb").write_bytes(trimesh.Scene(plane).export(file_type="glb"))
        other = box.copy(); other.apply_translation([.050,0,0])
        (cls.folder / "separate.glb").write_bytes(trimesh.Scene([box,other]).export(file_type="glb"))
        overlap = box.copy(); overlap.apply_translation([.005,0,0])
        (cls.folder / "overlap.glb").write_bytes(trimesh.Scene([box,overlap]).export(file_type="glb"))
        transformed = trimesh.Scene()
        matrix = trimesh.transformations.translation_matrix([0.1, 0.2, 0.3])
        matrix[0,0] = -2
        transformed.add_geometry(box, transform=matrix)
        (cls.folder / "transformed.glb").write_bytes(transformed.export(file_type="glb"))
        empty = json.dumps({'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': []}]}).encode()
        empty += b' ' * (-len(empty) % 4)
        (cls.folder / "empty.glb").write_bytes(struct.pack('<III', 0x46546C67, 2, 20+len(empty))
            + struct.pack('<II', len(empty), 0x4E4F534A) + empty)

    def run_model(self, name, *args):
        result = subprocess.run([str(PYTHON), str(ROOT / "prepare_for_print.py"),
            str(self.folder / name), "--output-dir", str(self.folder / 'output'), *args],
            capture_output=True, text=True, encoding="utf-8", creationflags=NO_WINDOW, timeout=150,
            env={**os.environ, "PRINTABLE_MODELS_DIR": str(self.folder)})
        lines = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        self.assertTrue(lines, result.stderr)
        report = json.loads(Path(lines[-1]["report"]).read_text(encoding="utf-8"))
        return result.returncode, report

    def test_open_surface_repaired_and_mm_scale(self):
        code, report = self.run_model("open_plane.glb")
        self.assertEqual(code, 0, report.get('error'))
        self.assertFalse(next(iter(report['before'].values()))['mesh_health']['is_watertight'])
        self.assertTrue(report['stl']['passes'])
        self.assertEqual(report['stl']['components'], 1)
        for actual, expected in zip(report['import']['dimensions_mm'], [20,30,0]):
            self.assertAlmostEqual(actual, expected, places=3)

    def test_closed_mesh(self):
        code, report = self.run_model("closed.glb")
        self.assertEqual(code, 0, report.get('error'))
        self.assertTrue(report['stl']['passes'])
        self.assertTrue(next(iter(report['before'].values()))['mesh_health']['is_watertight'])
        source = report["input_preflight"]["summary"]
        self.assertEqual(source["unit"], {"name": "meter", "source": "format"})
        self.assertEqual(report["input_triangles"], source["inventory"]["triangle_budget_count"])

    def test_overlapping_meshes_unified(self):
        code, report = self.run_model("overlap.glb")
        self.assertEqual(code, 0, report.get('error'))
        self.assertEqual(len(report['before']), 2)
        self.assertTrue(report['stl']['passes'])

    def test_transformed_mirrored_mesh(self):
        code, report = self.run_model("transformed.glb")
        self.assertEqual(code, 0, report.get('error'))
        for actual, expected in zip(report['import']['dimensions_mm'], [40,10,30]):
            self.assertAlmostEqual(actual, expected, places=3)
        self.assertTrue(report['stl']['passes'])

    def test_height_option(self):
        code, report = self.run_model("closed.glb", "--height-mm", "20")
        self.assertEqual(code, 0, report.get('error'))
        self.assertAlmostEqual(report['import']['dimensions_mm'][2], 20, places=3)

    def test_oversize_not_published(self):
        code, report = self.run_model("closed.glb", "--height-mm", "260", "--voxel-mm", "1")
        self.assertEqual(code, 1)
        self.assertIn('bed/corner', report['error'])
        self.assertNotIn('output', report)

    def test_disconnected_mesh_not_published(self):
        code, report = self.run_model("separate.glb")
        self.assertEqual(code, 1)
        self.assertNotIn('output', report)

    def test_empty_mesh_rejected(self):
        code, report = self.run_model("empty.glb")
        self.assertEqual(code, 1)
        self.assertNotIn('output', report)

    def test_voxel_budget_rejected(self):
        code, report = self.run_model("closed.glb", "--max-voxels", "10")
        self.assertEqual(code, 1)
        self.assertIn('Voxel budget exceeded', report['error'])
        self.assertNotIn('output', report)


    def test_external_resource_is_rejected_before_worker(self):
        payload = json.dumps({"asset": {"version": "2.0"},
                              "buffers": [{"byteLength": 1024, "uri": "https://example.invalid/mesh.bin"}]}).encode()
        payload += b" " * (-len(payload) % 4)
        (self.folder / "external.glb").write_bytes(struct.pack("<III", 0x46546C67, 2, 20 + len(payload))
            + struct.pack("<II", len(payload), 0x4E4F534A) + payload)
        code, report = self.run_model("external.glb")
        self.assertEqual(code, 1)
        self.assertIn("external resource", report["error"])
        self.assertNotIn("worker", report)

    def test_triangle_budget_is_checked_before_import(self):
        code, report = self.run_model("closed.glb", "--max-triangles", "1")
        self.assertEqual(code, 1)
        self.assertIn("Triangle budget", report["error"])
        self.assertNotIn("worker", report)

    def test_required_extension_is_rejected_before_worker(self):
        path = self.folder / "required.glb"
        payload = json.dumps({"asset": {"version": "2.0"}, "extensionsUsed": ["EXAMPLE_feature"],
                              "extensionsRequired": ["EXAMPLE_feature"]}).encode()
        payload += b" " * (-len(payload) % 4)
        path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 20 + len(payload), len(payload), 0x4E4F534A) + payload)
        code, report = self.run_model(path.name)
        self.assertEqual(code, 1)
        self.assertIn("required_extension_unsupported", report["error"])
        self.assertNotIn("worker", report)

    def test_mcp_prepare_tool(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def run():
            params = StdioServerParameters(command=str(PYTHON), args=[str(ROOT / 'printable_mcp.py')],
                                           env={'PRINTABLE_MODELS_DIR': str(self.folder)})
            with (self.folder / 'mcp-test.log').open('w', encoding='utf-8') as log:
                async with stdio_client(params, errlog=log) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool('prepare_for_print',
                            {'input_path': str(self.folder / 'closed.glb')},
                            read_timeout_seconds=timedelta(seconds=120))
                        self.assertFalse(result.isError)
                        value = json.loads(next(c.text for c in result.content if c.type == 'text'))
                        self.assertEqual(value['exit_code'], 0, value)
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
