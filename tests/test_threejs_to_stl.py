"""Тест threejs_to_stl.mjs: фабрика Three.js → STL (нужны node и npm-пакеты навыка: three, tsx)."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import check_fit
from conftest import SCRIPTS

SKILL = SCRIPTS.parent
CONVERTER = SCRIPTS / "threejs_to_stl.mjs"
FACTORY = """import * as THREE from 'three'
export function createObjectModel() {
  const g = new THREE.Group()
  const box = new THREE.Mesh(new THREE.BoxGeometry(2, 1, 0.5))   // Y-вверх: высота 1
  box.position.set(0, 0.5, 0)
  g.add(box)
  return g
}
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="нет node")
needs_node_packages = pytest.mark.skipif(
    not all((SKILL / "node_modules" / package).is_dir() for package in ("three", "tsx")),
    reason="нет npm-пакетов three и tsx в папке навыка",
)


@needs_node
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_without_node_packages(tmp_path, flag):
    converter = tmp_path / CONVERTER.name
    shutil.copyfile(CONVERTER, converter)
    run = subprocess.run(["node", str(converter), flag], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert run.returncode == 0, run.stderr
    assert "--factory" in run.stdout and "--out" in run.stdout


@pytest.fixture
def factory_dir():
    work = SKILL / ".test_tmp"  # фабрика должна видеть node_modules навыка
    work.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=work) as folder:
        yield Path(folder)


def convert(factory, out, *args):
    return subprocess.run(
        ["node", str(CONVERTER), "--factory", str(factory), "--out", str(out), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


@needs_node
@needs_node_packages
@pytest.mark.parametrize(("extension", "default_export", "export_name"), [
    ("mjs", False, None),
    ("ts", False, None),
    ("ts", False, "createObjectModel"),
    ("ts", True, None),
    ("ts", True, "default"),
])
def test_factory_to_stl_scales_and_rotates(factory_dir, tmp_path, extension, default_export, export_name):
    factory = factory_dir / f"box.{extension}"
    source = FACTORY
    if extension == "ts":
        (factory_dir / "package.json").write_text('{"type":"commonjs"}', encoding="utf-8")
        source = source.replace("createObjectModel()", "createObjectModel(): THREE.Group")
    if default_export:
        source = source.replace("export function", "export default function")
    factory.write_text(source, encoding="utf-8")
    out = tmp_path / "box.stl"
    export_args = ["--export", export_name] if export_name else []
    run = convert(factory, out, "--height-mm", "50", *export_args)
    assert run.returncode == 0, run.stderr
    info = json.loads(run.stdout)
    assert info["size_mm"] == [100, 25, 50]  # Y-вверх стал Z, масштаб ×50
    r = check_fit.check(out)
    assert r["watertight"] and r["size_mm"] == [100.0, 25.0, 50.0] and r["volume_cm3"] == 125.0


@needs_node
@pytest.mark.parametrize(("flag", "value"), [
    ("--height-mm", "0"), ("--height-mm", "invalid"), ("--height-mm", "Infinity"),
    ("--scale", "0"), ("--scale", "-1"), ("--scale", "NaN"),
])
def test_invalid_dimensions_rejected_before_loading_factory(tmp_path, flag, value):
    out = tmp_path / "box.stl"
    run = convert(tmp_path / "missing.mjs", out, flag, value)
    assert run.returncode != 0
    assert flag in run.stderr
    assert not out.exists()


@needs_node
@needs_node_packages
def test_mirrored_factory_preserves_outward_normals(factory_dir, tmp_path):
    factory = factory_dir / "mirrored.mjs"
    factory.write_text(FACTORY.replace("g.add(box)", "g.scale.x = -1\n  g.add(box)"), encoding="utf-8")
    out = tmp_path / "mirrored.stl"
    run = convert(factory, out, "--height-mm", "50")
    assert run.returncode == 0, run.stderr
    r = check_fit.check(out)
    assert r["watertight"] and not r["inverted"]
