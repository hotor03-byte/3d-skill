"""Тест threejs_to_stl.mjs: фабрика Three.js → STL (нужны node и npm-пакеты навыка: three, tsx)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import check_fit
from conftest import SCRIPTS

SKILL = SCRIPTS.parent
FACTORY = """import * as THREE from 'three'
export function createObjectModel() {
  const g = new THREE.Group()
  const box = new THREE.Mesh(new THREE.BoxGeometry(2, 1, 0.5))   // Y-вверх: высота 1
  box.position.set(0, 0.5, 0)
  g.add(box)
  return g
}
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None or not (SKILL / "node_modules" / "three").is_dir(),
                                reason="нет node или npm install в папке навыка")


@needs_node
def test_factory_to_stl_scales_and_rotates(tmp_path):
    work = SKILL / ".test_tmp"          # фабрика должна видеть node_modules навыка
    work.mkdir(exist_ok=True)
    try:
        factory = work / "box.mjs"
        factory.write_text(FACTORY, encoding="utf-8")
        out = tmp_path / "box.stl"
        run = subprocess.run(["node", str(SCRIPTS / "threejs_to_stl.mjs"), "--factory", str(factory),
                              "--out", str(out), "--height-mm", "50"], capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, run.stderr
        info = json.loads(run.stdout)
        assert info["size_mm"] == [100, 25, 50]       # Y-вверх стал Z, масштаб ×50
        r = check_fit.check(out)
        assert r["watertight"] and r["size_mm"] == [100.0, 25.0, 50.0] and r["volume_cm3"] == 125.0
    finally:
        shutil.rmtree(work, ignore_errors=True)
