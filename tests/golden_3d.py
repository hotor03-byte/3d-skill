"""Offline end-to-end fixtures for one installed 3D skill at a time."""

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

import numpy as np
import trimesh
from build123d import Box, Cylinder, Pos, export_step, export_stl
from PIL import Image

HOME_DIR = Path.home()
FIXTURE_SEED = 20261129


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Harness:
    def __init__(self, agent, folder, retries):
        self.agent = agent
        self.retries = retries
        self.folder = folder
        self.base = HOME_DIR / (
            ".kimi-code/skills/3d-print-bambu" if agent == "kimi" else ".claude/skills/3d-print-bambu"
        )
        self.skill = self.base if agent == "kimi" else HOME_DIR / ".codex/skills/3d-modeling"
        self.figkit_python = HOME_DIR / ".codex/toolkits/figurine-from-reference/.venv/Scripts/python.exe"
        self.step = 0
        self.invocations = []
        self.first_valid = None
        sys.path.insert(0, str(self.base / "scripts"))

    def command(self, folder, tool, *args, codex=False):
        self.step += 1
        python = self.figkit_python if codex else Path(sys.executable)
        script = (self.skill if codex else self.base) / "scripts" / tool
        command = [str(python), "-B", "-X", "utf8", str(script), *map(str, args)]
        event = {"command": command, "tool_sha256": hashlib.sha256(script.read_bytes()).hexdigest()}
        self.invocations.append(event)
        started = time.monotonic()
        try:
            run = subprocess.run(
                command, cwd=folder, capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                env={**os.environ, "MPLBACKEND": "Agg", "PRINTABLE_MODELS_DIR": str(folder / "runtime"),
                     "PYTHONHASHSEED": str(FIXTURE_SEED)},
            )
        except subprocess.TimeoutExpired as error:
            event.update(returncode=None, outcome="timeout", seconds=round(time.monotonic() - started, 2))
            output = error.stdout or b""
            diagnostic = error.stderr or b""
            (folder / f"{self.step:02d}-{tool}.log").write_bytes(output + diagnostic)
            raise
        event.update(returncode=run.returncode, outcome="exited", seconds=round(time.monotonic() - started, 2))
        (folder / f"{self.step:02d}-{tool}.log").write_text(run.stdout + run.stderr, encoding="utf-8")
        require(run.returncode == 0, f"{tool} exited with {run.returncode}")
        return run.stdout

    def mark_valid(self):
        if self.first_valid is None:
            self.first_valid = time.monotonic()

    def check_stl(self, folder, path):
        self.command(folder, "check_fit.py", path)
        mesh = trimesh.load(path, force="mesh")
        require(mesh.is_volume and mesh.body_count == 1, "Expected one watertight positive-volume solid")
        self.mark_valid()
        return mesh

    def spec(self, folder, parts, requirements):
        path = folder / "spec.json"
        write_json(path, {"parts": parts, "requirements": requirements})
        report = self.command(folder, "spec_check.py", path, "--json", codex=True)
        require(json.loads(report)["verdict"] == "PASS", "Specification failed")

    def cad(self, folder):
        solid = Box(30, 20, 5) - Pos(-8, 0, 0) * Cylinder(3, 7) - Pos(8, 0, 0) * Cylinder(3, 7)
        model = folder / "plate.stl"
        export_step(solid, folder / "plate.step")
        export_stl(solid, model, tolerance=0.003, angular_tolerance=0.04)
        mesh = self.check_stl(folder, model)
        require(np.allclose(mesh.extents, [30, 20, 5], atol=0.02), "Unexpected plate dimensions")
        require((folder / "plate.step").read_bytes().startswith(b"ISO-10303-21"), "Invalid STEP")
        require(not mesh.contains([[-8, 0, 0], [8, 0, 0]]).any(), "Expected two open holes")
        section = mesh.section(plane_origin=[0, 0, 0.2], plane_normal=[0, 0, 1])
        loops = [np.ptp(outline, axis=0) for outline in section.discrete]
        holes = [dims for dims in loops if dims[0] < 10]
        require(len(holes) == 2 and np.allclose(holes, [[6, 6, 0], [6, 6, 0]], atol=0.03), "Wrong hole diameters")
        if self.agent == "codex":
            self.spec(folder, {"plate": model.name}, [
                {"id": "plate", "type": "bbox", "part": "plate", "size": [30, 20, 5]},
                {"id": "holes", "type": "hole", "part": "plate", "at": [-8, 0], "axis": "z", "d": 6},
            ])

    def assembly(self, folder):
        sleeve = folder / "sleeve.stl"
        pin = folder / "pin.stl"
        export_stl(Box(18, 18, 6) - Cylinder(4.25, 8), sleeve, tolerance=0.003, angular_tolerance=0.04)
        export_stl(Cylinder(4, 8), pin, tolerance=0.003, angular_tolerance=0.04)
        a, b = self.check_stl(folder, sleeve), self.check_stl(folder, pin)
        sample_angles = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        points = np.column_stack([4 * np.cos(sample_angles), 4 * np.sin(sample_angles), np.zeros(48)])
        clearance = trimesh.proximity.closest_point(a, points)[1]
        require(np.allclose(clearance, 0.25, atol=0.025) and not a.contains(b.vertices).any(), "Incorrect fit")
        if self.agent == "codex":
            self.spec(folder, {"sleeve": sleeve.name, "pin": pin.name}, [
                {"id": "fit", "type": "gap", "parts": ["sleeve", "pin"], "min": 0.23, "max": 0.27},
            ])
        spec = folder / "assembly.json"
        write_json(spec, {"out": "assembly.png", "parts": [
            {"stl": sleeve.name, "label": "Sleeve", "explode": [0, 0, 0]},
            {"stl": pin.name, "label": "Pin", "explode": [0, 0, 14]},
        ]})
        self.command(folder, "render_ref.py", "--spec", spec)
        self.check_png(folder / "assembly.png")

    @staticmethod
    def check_png(path):
        with Image.open(path) as picture:
            require(picture.format == "PNG" and min(picture.size) > 100, "Missing or tiny PNG")
            picture.verify()

    def figurine(self, folder):
        import sdf_kit

        field = sdf_kit.Field([-12, -12, -3], [12, 12, 30], 0.5)
        field.add(sdf_kit.ellipsoid((0, 0, 2.4), (9, 9, 3)))
        field.add(sdf_kit.ellipsoid((0, 0, 10), (6.5, 5.5, 8)), k=1.3)
        field.add(sdf_kit.sphere((0, 0, 19), 5), k=1.2)
        field.sub(sdf_kit.halfspace((0, 0, 0.15), (0, 0, 1), 36))
        path = folder / "figurine.stl"
        mesh = field.mesh()
        mesh.apply_translation([0, 0, -mesh.bounds[0, 2]])
        mesh.export(path)
        mesh = self.check_stl(folder, path)
        bottom = mesh.triangles[:, :, 2].max(axis=1) < 0.15
        require(mesh.area_faces[bottom].sum() > 20, "No sufficiently flat base")
        require(np.linalg.norm(mesh.center_mass[:2]) < 1, "Centre of mass off the base")
        write_json(folder / "assumptions.json", {"assumptions": [
            "Synthetic front-facing reference. Unseen back assumed symmetric. Base added for stability.",
        ], "physical_verification": "pending"})
        self.command(folder, "render_ref.py", path, "--out", folder / "figurine.png")
        self.check_png(folder / "figurine.png")

    def coupon(self, folder):
        coupon = (
            Pos(0, 0, 1) * Box(26, 15, 2)
            + Pos(-8, 0, 5) * Box(2, 4, 8)
            + Pos(2, 0, 5) * Box(2, 4, 8)
            + Pos(-3, 0, 8.7) * Box(12, 4, 0.9)
            + Pos(-1, 4.5, 4) * Box(14, 0.85, 6)
            + Pos(5.7, 4.5, 4) * Box(0.85, 6, 6)
        )
        model = folder / "coupon.stl"
        export_stl(coupon, model)
        self.check_stl(folder, model)
        if self.agent == "codex":
            report = self.command(
                folder, "print_settings.py", "thin-wall", model, "--kind", "bridge",
                "--thickness-mm", "0.9", "--span-mm", "8", "--orientation", "horizontal on XY",
                "--keep", folder / "walls", "--material", "pla", codex=True,
            )
            variants = json.loads(report)["variants"]
            require(set(variants) == {"classic", "arachne"}, "Both wall modes required")
            targets = {mode: Path(value["artifacts"]) for mode, value in variants.items()}
        else:
            targets, variants = {}, {}
            for mode, detect in (("classic", 1), ("arachne", 0)):
                target = folder / mode
                variant = self.slice(folder, model, target, "--line-types", "--set", f"wall_generator={mode}",
                                     "--set", f"detect_thin_wall={detect}", "--filament", "Bambu PLA Basic @BBL A1")
                variants[mode] = {**variant, "outside": any(plate["outside"] for plate in variant["plates"])}
                targets[mode] = target

        evidence = {}
        for mode, target in targets.items():
            with ZipFile(next(target.glob("*.3mf"))) as project:
                settings = json.loads(project.read("Metadata/project_settings.config"))
            require(settings["wall_generator"] == mode, "Wrong wall generator in 3MF")
            require(str(settings["detect_thin_wall"]) == str(int(mode == "classic")), "Wrong thin-wall mode in 3MF")
            categories = Counter()
            for path in target.glob("plate_*.gcode"):
                with path.open(encoding="utf-8") as stream:
                    for line in stream:
                        match = re.match(r";\s*(?:FEATURE|TYPE)\s*:\s*(.+?)\s*$", line)
                        if match:
                            categories[match[1]] += 1
            require(categories["Bridge"] > 0 and categories["Outer wall"] > 0, "Bridge or wall missing from G-code")
            variant = variants[mode]
            require(variant["evidence_level"] == "PROVEN" and variant["outside"] is False
                    and variant["line_types"] == categories, "Thin-wall report does not match saved plates")
            evidence[mode] = dict(categories)
        require(evidence["classic"] != evidence["arachne"], "Wall modes produced identical line type counts")
        write_json(folder / "coupon-evidence.json", {"evidence_level": "PROVEN", "line_types": evidence,
                                                    "preview_comparison": "manual_pending"})

    def layout(self, folder):
        model = folder / "panel.stl"
        trimesh.creation.box(extents=(122, 23, 3)).export(model)
        target = folder / "plates"
        self.command(folder, "plate_layout.py", str(model) + "#4", "--prefix", "plate", "--out", target)
        report = json.loads(next(target.glob("*.json")).read_text(encoding="utf-8"))
        require(report["zone"] == [18, 28] and not report["misfits"], "Wrong zone or misfit")
        require(sum(len(item["parts"]) for item in report["plates"]) == 4, "Missing copies")
        for item in report["plates"]:
            require(not item["errors"] and item["to_zone_mm"] > 0, "Part overlaps the forbidden zone")
            require(item["min_gap_mm"] is None or item["min_gap_mm"] >= 4.95, "Unacceptable clearance")
        self.check_png(next(target.glob("*.png")))
        self.mark_valid()

    def slice(self, folder, model, target=None, *extra):
        target = target or folder / "slice"
        tool = "slice_check.py"
        output = self.command(folder, tool, model, "--keep", target, "--json", *extra)
        result = json.loads(output)
        require(result["ok"] and result["plates"] and result["evidence_level"] == "PROVEN",
                "Slice did not complete with digital evidence")
        require(all(item["outside"] is False and isinstance(item["support_used"], bool)
                    for item in result["plates"]), "Missing verified plate data")
        with ZipFile(next(target.glob("*.3mf"))) as project:
            require(any(name.startswith("Metadata/plate_") and name.endswith(".gcode")
                        for name in project.namelist()), "No G-code in 3MF")
            config = json.loads(project.read("Metadata/project_settings.config"))
        write_json(target / "slicer-evidence.json", {
            "process": config.get("print_settings_id"), "filament": config.get("filament_settings_id"),
            "printer": config.get("printer_settings_id"), "wall_generator": config.get("wall_generator"),
            "plates": [{key: plate[key] for key in ("outside", "support_used")} for plate in result["plates"]],
        })
        return result

    def glb(self, folder):
        source = folder / "source.glb"
        trimesh.creation.box(extents=(10, 12, 17)).export(source)
        output = folder / "prepared.stl"
        if self.agent == "codex":
            target = folder / "printable"
            self.command(folder, "prepare_for_print.py", source, "--output-dir", target,
                         "--height-mm", "20", "--voxel-mm", "0.35", codex=True)
            output = next(target.glob("*.stl"))
            conversion = json.loads(output.with_suffix(".report.json").read_text(encoding="utf-8"))
            require(abs(conversion["import"]["dimensions_mm"][2] - 20) < 0.01, "Wrong import scale")
            expected_height = 20 + 2 * conversion["parameters"]["thickness_mm"]
        else:
            expected_height = 20
            self.command(folder, "image_to_mesh.py", "--mesh", source, "--out", output, "--up", "z",
                         "--height-mm", "20")
        mesh = self.check_stl(folder, output)
        require(abs(mesh.extents[2] - expected_height) < 0.6, "Scale changed during conversion")
        self.slice(folder, output)

    def run(self, jobs):
        results = {}
        for name in jobs:
            started = time.monotonic()
            folder = self.folder / name
            folder.mkdir()
            self.first_valid = None
            attempts = []
            for retry in range(self.retries + 1):
                attempt = folder if retry == 0 else folder / f"retry-{retry}"
                attempt.mkdir(exist_ok=True)
                self.step = 0
                self.invocations = []
                np.random.seed(FIXTURE_SEED)
                try:
                    getattr(self, name)(attempt)
                    status = {"status": "pass"}
                except subprocess.TimeoutExpired as error:
                    status = {"status": "fail", "reason": str(error), "outcome": "timeout"}
                except (ValueError, RuntimeError, OSError, KeyError, StopIteration) as error:
                    status = {"status": "fail", "reason": str(error)}
                attempts.append({**status, "invocations": self.invocations})
                if status.get("outcome") != "timeout":
                    break
            artifacts = {}
            for path in sorted(folder.rglob("*")):
                if path.is_file() and path.suffix.lower() in {".stl", ".step", ".glb", ".png", ".3mf", ".json", ".gcode"}:
                    artifacts[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            results[name] = {**status, "seconds": round(time.monotonic() - started, 2),
                             "first_valid_check_s": round(self.first_valid - started, 2) if self.first_valid else None,
                             "retries": len(attempts) - 1, "attempts": attempts, "artifacts_sha256": artifacts}
        passed = sum(value["status"] == "pass" for value in results.values())
        from skill_health import _bundle_fingerprint

        components = {"skill": self.skill, "figkit": HOME_DIR / ".codex/toolkits/figurine-from-reference/5.2.0"}
        if self.agent == "codex":
            components.update({"base": self.base, "printable": HOME_DIR / ".codex/toolkits/printable"})
        return {"schema": 2, "agent": self.agent, "passed": passed, "total": len(jobs),
                "ok": passed == len(jobs), "failed_case_ratio": 1 - passed / len(jobs),
                "environment": {"python": sys.version.split()[0],
                                "packages": {package: version(package) for package in
                                             ("trimesh", "build123d", "numpy", "pillow")}},
                "skill_entry_sha256": hashlib.sha256((self.skill / "SKILL.md").read_bytes()).hexdigest(),
                "fixture_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "bundle_version": _bundle_fingerprint(components),
                "input_origin": "synthetic local fixtures", "seed": FIXTURE_SEED,
                "cases": results}


def main():
    jobs = ("cad", "assembly", "figurine", "coupon", "layout", "glb")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("codex", "kimi"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", choices=jobs, action="append")
    parser.add_argument("--retries", type=int, choices=(0, 1), default=1,
                        help="repeat a timed-out scenario once in a fresh folder")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=f"{args.agent}-", dir=args.out))
    report = Harness(args.agent, output, args.retries).run(args.case or jobs)
    write_json(output / "report.json", report)
    print(json.dumps({"report": str(output / "report.json"), "passed": report["passed"], "total": report["total"],
                      "failures": {key: case["reason"] for key, case in report["cases"].items()
                                   if case["status"] == "fail"}}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
