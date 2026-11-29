"""Own a private Blender process; never attach batch jobs to a user's scene."""
from contextlib import AbstractContextManager
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent
TOOLKIT = Path.home() / ".codex/toolkits/printable"
PYTHON = TOOLKIT / ".venv/Scripts/python.exe"
MODELS = Path(os.environ.get("PRINTABLE_MODELS_DIR") or Path.home() / "Documents/3D/models")
BLENDER = Path("C:/Program Files/Blender Foundation/Blender 5.2/blender.exe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Worker(AbstractContextManager):
    def __init__(self, log_dir=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="printable-")
        self.work = Path(self.tmp.name)
        self.log_dir = Path(log_dir) if log_dir else MODELS / 'logs' / ('mcp-' + uuid.uuid4().hex[:12])
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.process = None
        self.log = None
        self.info = None

    def __enter__(self):
        try:
            exe = Path(os.environ.get("PRINTABLE_BLENDER_EXE", str(BLENDER)))
            if not exe.is_file():
                raise FileNotFoundError(f"Blender missing: {exe}")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                self.port = sock.getsockname()[1]
            self.log = (self.log_dir / "blender.log").open("w", encoding="utf-8")
            self.process = subprocess.Popen([str(exe), "--background", "--factory-startup",
                "--disable-autoexec", "--python-exit-code", "1", "--python",
                str(ROOT / "printable_worker.py"), "--", str(self.port),
                str(self.work / "ready.json"), str(self.work / "stop"),
                str(self.work / "session.blend")], stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW)
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError(f"Blender exited: see {self.log_dir / 'blender.log'}")
                if (self.work / "ready.json").exists():
                    self.info = json.loads((self.work / "ready.json").read_text(encoding="utf-8"))
                    if self.info["pid"] != self.process.pid:
                        raise RuntimeError("Unexpected Blender worker identity")
                    return self
                time.sleep(0.1)
            raise TimeoutError("Blender bridge startup timed out")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        if self.process and self.process.poll() is None:
            (self.work / "stop").touch()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        if self.log:
            self.log.close()
        self.tmp.cleanup()


def check_stl(path):
    """Validate the exported file, including units-independent mesh topology."""
    import numpy as np
    import trimesh
    mesh = trimesh.load_mesh(str(path), process=True)
    components = len(mesh.split(only_watertight=False))
    report = {"vertices": len(mesh.vertices), "faces": len(mesh.faces),
        "watertight": bool(mesh.is_watertight), "winding_consistent": bool(mesh.is_winding_consistent),
        "is_volume": bool(mesh.is_volume), "components": components,
        "finite": bool(np.isfinite(mesh.vertices).all()),
        "degenerate_faces": int((mesh.area_faces <= 0).sum()),
        "dimensions_mm": mesh.extents.tolist(), "bounds_mm": mesh.bounds.tolist(),
        "volume_mm3": float(mesh.volume)}
    report["passes"] = bool(len(mesh.faces) and report["finite"] and report["is_volume"]
        and report["watertight"] and report["winding_consistent"] and components == 1
        and report["degenerate_faces"] == 0)
    return report
