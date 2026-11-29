"""GLB -> actual MCP tools -> local Blender -> verified millimetre STL."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sys
import traceback
import uuid

from printable_runtime import MODELS, PYTHON, ROOT, Worker, check_stl

source_base = ROOT.parents[2] / "3d-print-bambu"
installed_base = Path.home() / ".claude/skills/3d-print-bambu"
base = Path(os.environ.get("BAMBU_BASE") or (source_base if source_base.is_dir() else installed_base))
sys.path.insert(1, str(base / "scripts"))

from efficiency import sha256
from format_preflight import inspect_model


def positive(value):
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("Expected a positive finite number")
    return result


_LOCAL_MCP_TOOLS = {
    "blender_version_info", "blender_get_scene_info", "blender_clear_scene",
    "blender_execute_code", "blender_validate", "blender_export_stl",
}


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def error_text(error):
    if isinstance(error, BaseExceptionGroup):
        return '; '.join(error_text(child) for child in error.exceptions)
    return f'{type(error).__name__}: {error}'


class MCP:
    def __init__(self, session, report):
        self.session = session
        self.report = report

    async def call(self, name, **arguments):
        if name not in _LOCAL_MCP_TOOLS:
            raise ValueError(f"Tool not allowed in GLB preparation: {name}")
        result = await self.session.call_tool(name, arguments,
                        read_timeout_seconds=timedelta(seconds=135))
        output = "\n".join(c.text for c in result.content if c.type == "text")
        self.report.setdefault("mcp_calls", []).append({"tool": name, "result": output})
        if result.isError or "STDERR:" in output:
            raise RuntimeError(f"{name}: {output[-2500:]}")
        return output

    async def code(self, code):
        marker = "__PRINTABLE_JSON__"
        result = await self.call("blender_execute_code", code=code +
            f"\nimport json\nprint({marker!r} + json.dumps(__result__))")
        for line in result.splitlines():
            if line.startswith(marker):
                return json.loads(line[len(marker):])
        raise RuntimeError("Blender returned no completion marker")

    async def validate(self, name, checks=None):
        return json.loads(await self.call("blender_validate", object_name=name,
            checks=checks or ["ALL"], min_wall_mm=1.5, overhang_angle=45.0))


async def pipeline(worker, source, output, log_dir, args, report):
    import numpy as np
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=str(PYTHON), args=[str(ROOT / "printable_mcp.py"),
        "--port", str(worker.port)], env={**os.environ, "PYTHONUTF8": "1"})
    with (log_dir / "mcp.log").open("w", encoding="utf-8") as error_log:
        async with stdio_client(params, errlog=error_log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                client = MCP(session, report)
                tools = {tool.name for tool in (await session.list_tools()).tools}
                required = {"blender_execute_code", "blender_validate", "blender_export_stl"}
                if not required <= tools:
                    raise RuntimeError(f"Missing tools: {required - tools}")
                report["versions"] = await client.call("blender_version_info")
                await client.call("blender_clear_scene", force=True)
                imported = await client.code(f'''
bpy.ops.import_scene.gltf(filepath={str(source)!r})
meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
if not meshes: raise ValueError('GLB contains no meshes')
triangle_budget = {args.max_triangles!r}
triangle_count = 0
depsgraph = bpy.context.evaluated_depsgraph_get()
names = []
for index, old in enumerate(meshes):
    evaluated = old.evaluated_get(depsgraph)
    data = bpy.data.meshes.new_from_object(evaluated, depsgraph=depsgraph)
    triangle_count += sum(max(0, len(face.vertices) - 2) for face in data.polygons)
    if triangle_count > triangle_budget: raise ValueError('Triangle budget exceeded after import')
    data.transform(old.matrix_world)
    obj = bpy.data.objects.new('print_source_' + str(index), data)
    bpy.context.collection.objects.link(obj)
    bpy.data.objects.remove(old, do_unlink=True)
    names.append(obj.name)
__result__ = names
''')
                geometry = await client.code(f'''
objects = [bpy.data.objects[n] for n in {imported!r}]
points = [v.co for o in objects for v in o.data.vertices]
if not points: raise ValueError('GLB has no vertices')
if not all(math.isfinite(c) for p in points for c in p): raise ValueError('Non-finite coordinates')
lo = Vector([min(p[i] for p in points) for i in range(3)])
hi = Vector([max(p[i] for p in points) for i in range(3)])
requested_height = {args.height_mm!r}
factor = requested_height / (hi.z-lo.z) if requested_height is not None else 1.0
center = Vector(((lo.x+hi.x)/2, (lo.y+hi.y)/2, lo.z))
for o in objects:
    for v in o.data.vertices: v.co = (v.co-center)*factor
    bm = bmesh.new(); bm.from_mesh(o.data)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(o.data); bm.free(); o.data.update()
__result__ = {{'dimensions_mm': list((hi-lo)*factor), 'scale_factor': factor,
              'source_units': 'glTF metres converted to mm by Blender importer'}}
''')
                report["import"] = geometry
                dims = geometry["dimensions_mm"]
                # Budget before allocating the voxel grid. A bound, not a RAM prediction.
                cells = math.prod(math.ceil((d + 2*args.thickness_mm)/args.voxel_mm)+6 for d in dims)
                report["voxel_bbox_cells"] = cells
                if cells > args.max_voxels:
                    raise ValueError(f"Voxel budget exceeded: {cells:,} > {args.max_voxels:,}. "
                                     "Increase --voxel-mm or set --height-mm / --max-voxels explicitly.")
                report["before"] = {name: await client.validate(name) for name in imported}
                for name in imported:
                    await client.code(f'''
obj = bpy.data.objects[{name!r}]
bpy.ops.object.select_all(action='DESELECT'); obj.select_set(True)
bpy.context.view_layer.objects.active = obj
mod = obj.modifiers.new('Print Solidify 1.5mm', 'SOLIDIFY')
mod.thickness = {args.thickness_mm!r}; mod.offset = 1.0
mod.use_even_offset = True; mod.use_rim = True
bpy.ops.object.modifier_apply(modifier=mod.name)
__result__ = {{'solidify_mm': {args.thickness_mm!r}}}
''')
                # join only assembles the remesher input; it is NOT treated as a union.
                await client.code(f'''
bpy.ops.object.select_all(action='DESELECT')
for name in {imported!r}: bpy.data.objects[name].select_set(True)
bpy.context.view_layer.objects.active = bpy.data.objects[{imported[0]!r}]
if len({imported!r}) > 1: bpy.ops.object.join()
obj = bpy.context.object; obj.name = 'print_ready'
mod = obj.modifiers.new('Print Voxel Union', 'REMESH')
mod.mode = 'VOXEL'; mod.voxel_size = {args.voxel_mm!r}; mod.adaptivity = 0.0
bpy.ops.object.modifier_apply(modifier=mod.name)
__result__ = {{'faces': len(obj.data.polygons)}}
''')
                final_dims = await client.code('''
obj = bpy.data.objects['print_ready']
if not obj.data.vertices: raise ValueError('Remesh produced an empty mesh')
lo = Vector([min(v.co[i] for v in obj.data.vertices) for i in range(3)])
hi = Vector([max(v.co[i] for v in obj.data.vertices) for i in range(3)])
offset = Vector(((lo.x+hi.x)/2, (lo.y+hi.y)/2, lo.z))
for v in obj.data.vertices: v.co -= offset
obj.data.update()
__result__ = list(hi-lo)
''')
                report["after"] = await client.validate("print_ready")
                health = report["after"]["mesh_health"]
                if not health["is_watertight"] or health["connected_components"] != 1:
                    raise ValueError("Remesh did not produce one watertight component; see report. "
                                     "Separate parts are not automatically moved or bridged.")
                staging = log_dir / "candidate.stl"
                await client.call("blender_export_stl", path=str(staging), object_name="print_ready")
                report["stl"] = check_stl(staging)
                if not report["stl"]["passes"]:
                    raise ValueError("Exported STL failed independent topology checks")
                if not np.allclose(report["stl"]["dimensions_mm"], final_dims, atol=0.001, rtol=1e-5):
                    raise ValueError("STL dimensions differ from Blender; possible unit error")
                x, y, z = report["stl"]["dimensions_mm"]
                report["bed"] = {"size_mm": [250, 250, 250], "excluded_corner_mm": [18, 28],
                    "fits_bounds": max(x, y, z) <= 250,
                    "centered_bbox_clear_of_corner": not (x/2 > 107 and y/2 > 97),
                    "method": "Conservative centred bounding box; no automatic packing"}
                if not report["bed"]["fits_bounds"] or not report["bed"]["centered_bbox_clear_of_corner"]:
                    raise ValueError("Model does not fit the centred 250 mm bed/corner bounds")
                report["dimension_change_mm"] = [b-a for a,b in zip(dims, final_dims)]
                warnings = []
                if not report["after"]["passes"]:
                    warnings.append(report["after"]["summary"])
                warnings.append("Solidify/Remesh can change details and fits. Thickness/overhang checks "
                                "are heuristic; self-intersections and slicer toolpaths are not certified.")
                report["warnings"] = warnings
                # Only publish after re-reading the actual STL. Unique names never overwrite a result.
                output.parent.mkdir(parents=True, exist_ok=True)
                with output.open("xb") as target:
                    target.write(staging.read_bytes())
                report["output"] = str(output)
                report["status"] = "ready_with_warnings" if not report["after"]["passes"] else "ready"


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Prepare incoming GLB models using mcp-printable + Blender")
    parser.add_argument("input", nargs="?", type=Path, default=MODELS / "incoming")
    parser.add_argument("--output-dir", type=Path, default=MODELS / "ready_for_print")
    parser.add_argument("--thickness-mm", type=positive, default=1.5)
    parser.add_argument("--voxel-mm", type=positive, default=0.25)
    parser.add_argument("--height-mm", type=positive)
    parser.add_argument("--max-voxels", type=int, default=64_000_000)
    parser.add_argument("--max-file-mib", type=int, default=256)
    parser.add_argument("--max-triangles", type=int, default=2_000_000)
    parser.add_argument("--timeout-s", type=int, default=180)
    parser.add_argument("--project-root", type=Path, help="Constrain inputs and outputs to this local project")
    parser.add_argument("--doctor", action="store_true", help="Test real MCP tools against local Blender")
    args = parser.parse_args(argv)
    if min(args.max_voxels, args.max_file_mib, args.max_triangles, args.timeout_s) <= 0:
        parser.error("voxel, file, triangle and timeout limits must be positive")
    if args.doctor:
        try:
            MODELS.mkdir(parents=True, exist_ok=True)
            return asyncio.run(doctor())
        except Exception as error:
            print(error_text(error), file=sys.stderr)
            return 1
    source = args.input.expanduser().resolve()
    target = args.output_dir.expanduser().resolve()
    project = args.project_root.expanduser().resolve() if args.project_root else None
    if project and (not project.is_dir() or not source.is_relative_to(project) or not target.is_relative_to(project)):
        parser.error("input and --output-dir must be within --project-root")
    logs = (project / "tmp/printable-logs").resolve() if project else MODELS / "logs"
    if project and not logs.is_relative_to(project):
        parser.error("log directory is outside --project-root")
    files = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".glb") if source.is_dir() else [source]
    if not files or any(not p.is_file() or p.suffix.lower() != ".glb" for p in files):
        print(f"No GLB models found: {source}", file=sys.stderr)
        return 1
    failed = False
    for source in files:
        source = source.resolve()
        run_id = datetime.now(timezone(timedelta(hours=3))).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        log_dir = logs / run_id
        log_dir.mkdir(parents=True)
        output = target / f"{source.stem}_{run_id}.stl"
        report = {"source": str(source), "status": "running", "parameters": {
            "thickness_mm": args.thickness_mm, "voxel_mm": args.voxel_mm, "height_mm": args.height_mm,
            "max_file_mib": args.max_file_mib, "max_triangles": args.max_triangles,
            "max_voxels": args.max_voxels, "timeout_s": args.timeout_s}, "run_id": run_id}
        try:
            if project and not source.is_relative_to(project):
                raise ValueError("GLB input escapes --project-root")
            preflight = inspect_model(source, max_bytes=args.max_file_mib * 1024 ** 2,
                                      max_triangles=args.max_triangles)
            report["input_preflight"] = preflight
            if preflight["status"] != "ok":
                issue = preflight["summary"]["issues"][0]
                raise ValueError(f"{issue['code']}: {issue['message']}")
            report["input_triangles"] = preflight["summary"]["inventory"]["triangle_budget_count"]
            report["source_sha256"] = sha256(source)
            print(f"Processing: {source.name}", flush=True)
            with Worker(log_dir) as worker:
                report["worker"] = worker.info
                asyncio.run(asyncio.wait_for(pipeline(worker, source, output, log_dir, args, report), args.timeout_s))
        except Exception as error:
            failed = True
            report.update(status="failed", error=error_text(error))
            (log_dir / 'error.log').write_text(traceback.format_exc(), encoding='utf-8')
        finally:
            save_json(log_dir / "report.json", report)
            if report.get("output"):
                save_json(output.with_suffix(".report.json"), report)
        print(json.dumps({k: report[k] for k in ("status", "output", "error") if k in report}
                         | {"report": str(log_dir / 'report.json')}, ensure_ascii=False), flush=True)
    return 1 if failed else 0


async def doctor():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    # Default MCP server launches and owns Blender. Verify this production route too.
    with (MODELS / "doctor.log").open("w", encoding="utf-8") as log:
        params = StdioServerParameters(command=str(PYTHON), args=[str(ROOT / "printable_mcp.py")])
        async with stdio_client(params, errlog=log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                report = {}
                client = MCP(session, report)
                print(await client.call("blender_version_info"))
                print(await client.call("blender_get_scene_info"))
                print("MCP tools:", len((await session.list_tools()).tools))
                print("Connection OK: local Blender via mcp-printable")
    return 0


if __name__ == "__main__":
    if Path(sys.executable).resolve() != PYTHON.resolve():
        import subprocess
        raise SystemExit(subprocess.call([str(PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]]))
    raise SystemExit(main())
