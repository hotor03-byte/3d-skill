"""Тест blender_views.py: запускается только если установлен Blender (иначе пропуск)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("trimesh")
import trimesh  # noqa: E402
from PIL import Image  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "3d-print-bambu" / "scripts" / "blender_views.py"
CANDIDATES = [os.environ.get("BLENDER", ""), shutil.which("blender") or "",
              r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"]
BLENDER = next((p for p in CANDIDATES if p and Path(p).exists()), None)


@pytest.mark.skipif(BLENDER is None, reason="нет Blender")
def test_sheet_from_blender(tmp_path):
    stl, out = tmp_path / "s.stl", tmp_path / "v.png"
    trimesh.creation.icosphere(subdivisions=3, radius=10).export(stl)
    r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(SCRIPT), "--",
                        str(stl), str(out), "--azims=-90,0", "--size", "128"],
                       capture_output=True, text=True, timeout=300)
    assert "BV" in r.stdout, r.stdout[-2000:] + r.stderr[-2000:]
    im = Image.open(out)
    assert im.size == (256, 128)
    # шар в центре кадра — не фон
    assert im.convert("L").getpixel((64, 64)) != im.convert("L").getpixel((2, 2))
