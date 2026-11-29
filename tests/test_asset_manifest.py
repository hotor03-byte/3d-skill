import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "3d-print-bambu/scripts/asset_manifest.py"


class AssetManifestTests(unittest.TestCase):
    def check_manifest(self, record, use, dir_path):
        manifest = dir_path / "assets.json"
        manifest.write_text(json.dumps({"assets": [record], "external_roots": ["."]}), encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), str(manifest), "--use", use],
                              capture_output=True, text=True, encoding="utf-8")

    def test_unknown_license_blocks_commercial_use(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.glb").touch()
            record = {"file": "a.glb", "license": "unknown", "commercial_print_allowed": True}
            result = self.check_manifest(record, "commercial", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("commercial_rights_unconfirmed", result.stdout)

    def test_path_outside_project_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = self.check_manifest({"file": "../a.glb"}, "personal", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("outside_project", result.stdout)


    def test_commercial_rejects_nc_and_unconfirmed_attribution(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.glb").touch()
            record = {"file": "a.glb", "license": "CC-BY-NC-4.0", "commercial_print_allowed": True,
                      "attribution_required": None}
            result = self.check_manifest(record, "commercial", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("license_noncommercial", result.stdout)
            self.assertIn("attribution_unconfirmed", result.stdout)

    def test_completeness_checks_unlisted_files_in_declared_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "unlisted.stl").touch()
            result = self.check_manifest({"file": "a.glb"}, "personal", root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("unlisted_external_asset", result.stdout)

    def test_complete_record_with_matching_content_passes(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = b"local synthetic asset"
            (root / "a.glb").write_bytes(data)
            record = {
                "file": "a.glb", "source_url": "https://example.org/source", "author": "Example",
                "license": "CC-BY-4.0", "attribution_required": True, "derivatives_allowed": True,
                "commercial_print_allowed": True, "retrieved_at": "2026-11-29",
                "sha256": hashlib.sha256(data).hexdigest(),
                "license_review": {"confirmed": True, "reviewed_by": "Reviewer",
                                   "checked_at": "2026-11-29", "license_url": "https://creativecommons.org/licenses/by/4.0/"},
            }
            result = self.check_manifest(record, "commercial", root)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["attributions"][0]["author"], "Example")
            (root / "a.glb").write_bytes(b"changed")
            result = self.check_manifest(record, "commercial", root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("sha256_mismatch", result.stdout)
