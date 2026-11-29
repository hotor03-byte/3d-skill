"""Pinned mcp-printable plus a local one-command GLB preparation tool."""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

import server as upstream
from printable_runtime import Worker, PYTHON, ROOT, NO_WINDOW


@upstream.mcp.tool()
async def prepare_for_print(input_path: str | None = None, thickness_mm: float = 1.5,
                            voxel_mm: float = 0.25, height_mm: float | None = None) -> str:
    """Prepare a GLB (or the incoming folder) in an isolated local Blender.

    Solidify and voxel remesh alter geometry. Original GLBs are kept. Returns STL
    paths and reports; printability warnings require review in the slicer.
    """
    args = [str(PYTHON), str(ROOT / "prepare_for_print.py"),
            "--thickness-mm", str(thickness_mm), "--voxel-mm", str(voxel_mm)]
    if input_path:
        args.append(input_path)
    if height_mm is not None:
        args.extend(["--height-mm", str(height_mm)])
    def run():
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW)
        return json.dumps({"exit_code": result.returncode, "output": result.stdout,
                           "errors": result.stderr[-4000:]}, ensure_ascii=False)
    return await asyncio.to_thread(run)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, help="Existing private worker port")
    args = parser.parse_args()
    if args.port:
        upstream.blender = upstream.BlenderConnection(port=args.port)
        upstream.main()
    else:
        with Worker() as worker:
            upstream.blender = upstream.BlenderConnection(port=worker.port)
            upstream.main()


if __name__ == "__main__":
    main()
