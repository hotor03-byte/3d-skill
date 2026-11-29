"""Read a local G-code file using a bounded subset of Bambu Studio Preview."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re

from efficiency import SCHEMA, evidence_fields

PROFILE = "bambu-preview@23a33758933e712c6041e1f8f135f7d6b50004aa"
MAX_BYTES = 256 * 1024**2
MAX_LINE_BYTES = 64 * 1024
MAX_ISSUE_SAMPLES = 24
AXES = "XYZE"
LINEAR = {"G0", "G1"}
ARCS = {"G2", "G3"}
MOTIONS = LINEAR | ARCS
THERMAL = {"M104": "nozzle", "M109": "nozzle", "M140": "bed", "M190": "bed"}
WAIT = {"M109", "M190"}
OTHER = {"G4", "M73", "M106", "M107", "M201", "M203", "M204", "M205", "M220", "M221", "M400"}
COMMAND = re.compile(r"([GMT])([0-9]{1,5})(\.[0-9]{1,4})?")
PARAMETER = re.compile(r"([A-Z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))?")
VERSION = re.compile(rb"BambuStudio +([0-9]{1,3}(?:\.[0-9]{1,3}){2,3})\b")
ROLE_TAG = re.compile(rb"(?:FEATURE|TYPE)\s*:\s*(.*)")
ROLES = {
    name.encode("ascii"): name for name in (
        "Outer wall", "Inner wall", "Overhang wall", "Floating vertical shell",
        "Sparse infill", "Internal solid infill", "Top surface", "Bottom surface",
        "Gap infill", "Bridge", "Internal bridge", "Support", "Support interface",
        "Support transition", "Skirt", "Brim", "Skirt/Brim", "Prime tower",
    )
}


def _parameters(text: str, allowed: str, bare: bool = False) -> dict | None:
    parameters = {}
    while text:
        match = PARAMETER.match(text)
        if match is None:
            return None
        axis, raw = match.groups()
        if axis not in allowed or axis in parameters or (raw is None and not bare):
            return None
        if raw is not None and len(raw) > 24:
            return None
        value = float(raw) if raw is not None else None
        if value is not None and (not math.isfinite(value) or abs(value) > 1e9):
            return None
        parameters[axis] = value
        text = text[match.end():].lstrip(" \t")
    return parameters


class _Preview:
    def __init__(self):
        self.xyz_relative = False
        self.local_e_relative = False
        self.unit = "mm"
        self.xy_plane = True
        self.coords = dict.fromkeys(AXES)
        self.e_origin = 0.0
        self.line = 0
        self.offset = 0
        self.layer = None
        self.version = None
        self.role = "unclassified"
        self.wipe = False
        self.conditional_depth = 0
        self.conditional_changes = set()
        self.moves = Counter()
        self.roles = Counter()
        self.issues = Counter()
        self.samples = []
        self.last_issue = None
        self.nozzle_and_bed = {name: {"commands": 0, "waits": 0, "last_setpoint": None, "last_wait": None}
                               for name in ("nozzle", "bed")}
        self.relevant_commands = 0

    @property
    def _scale(self) -> float:
        return 25.4 if self.unit == "inch" else 1.0

    @property
    def _e_relative(self) -> bool | None:
        if self.xyz_relative is True or self.local_e_relative is True:
            return True
        if self.xyz_relative is False and self.local_e_relative is False:
            return False
        return None

    def _location(self, command: str | None) -> dict:
        return {"line": self.line, "byte_offset": self.offset, "layer": self.layer, "command": command}

    def _issue(self, code: str, command: str | None = None):
        self.issues[code] += 1
        self.last_issue = {"code": code, **self._location(command)}
        if len(self.samples) < MAX_ISSUE_SAMPLES:
            self.samples.append(self.last_issue)

    def _unlocate(self, axes=AXES):
        for axis in axes:
            self.coords[axis] = None

    def _comment(self, comment: bytes):
        if comment in (b"CHANGE_LAYER", b"LAYER_CHANGE"):
            self.layer = (self.layer or 0) + 1
        elif match := ROLE_TAG.fullmatch(comment):
            self.role = ROLES.get(match[1], "unclassified")
        elif comment == b"WIPE_START":
            self.wipe = True
        elif comment == b"WIPE_END":
            self.wipe = False
        elif self.version is None and (match := VERSION.fullmatch(comment)):
            self.version = match[1].decode("ascii")

    def _move(self, command: str, params: str):
        self.moves["recognized"] += 1
        arc = command in ARCS
        values = _parameters(params, "XYZEFIJP" if arc else "XYZEF")
        if values is None:
            self._issue("unsupported_parameters", command)
            self._unlocate()
            self.moves["unresolved"] += 1
            return
        if self.unit is None and any(axis in values for axis in AXES):
            self._issue("units_unknown", command)
            self._unlocate(axis for axis in AXES if axis in values)
            self.moves["unresolved"] += 1
            return
        if arc and (not self.xy_plane or not (values.get("I") or values.get("J"))):
            self._issue("unsupported_arc", command)
            self._unlocate()
            self.moves["unresolved"] += 1
            return

        delta = dict.fromkeys(AXES, 0.0)
        for axis in AXES:
            if axis not in values:
                continue
            before = self.coords[axis]
            value = values[axis] * self._scale
            relative = self._e_relative if axis == "E" else self.xyz_relative
            if relative is None:
                delta[axis] = self.coords[axis] = None
            elif relative:
                delta[axis] = value
                self.coords[axis] = None if before is None else before + value
            else:
                self.coords[axis] = value
                delta[axis] = None if before is None else value - before

        xyz = [delta[axis] for axis in "XYZ"]
        planar = any(value is not None and value != 0 for value in xyz[:2])
        planar |= arc and None not in xyz[:2]
        moved = planar or (delta["Z"] is not None and delta["Z"] != 0)
        extrusion = delta["E"]
        if extrusion is None or (not moved and None in xyz) or (extrusion > 0 and not planar and None in xyz[:2]):
            self._issue("movement_state_unknown", command)
            self.moves["unresolved"] += 1
        elif self.wipe and (moved or extrusion != 0):
            self.moves["wipe"] += 1
        elif extrusion > 0 and planar:
            self.moves["deposition"] += 1
            self.roles[self.role] += 1
        elif moved:
            self.moves["travel"] += 1
        elif extrusion < 0:
            self.moves["retract"] += 1
        elif extrusion > 0:
            self.moves["prime_or_unretract"] += 1

    def _set_origin(self, command: str, params: str):
        supported_axes = "XYZ" if command == "G28" else AXES
        values = _parameters(params, supported_axes, bare=(command == "G28"))
        if values is None:
            self._issue("unsupported_parameters", command)
            self._unlocate(supported_axes)
        elif command == "G92" and not values:
            e = self.coords["E"]
            self.e_origin = None if e is None or self.e_origin is None else self.e_origin + e
            self.coords.update(dict.fromkeys(AXES, 0.0))
        elif command == "G92":
            if self.unit is None:
                self._issue("units_unknown", command)
                self._unlocate(values)
                return
            for axis, value in values.items():
                logical = value * self._scale
                if axis == "E":
                    logical = None if self.e_origin is None else logical - self.e_origin
                self.coords[axis] = logical
        elif self.xyz_relative is False:
            for axis in (values or supported_axes):
                self.coords[axis] = 0.0
        elif self.xyz_relative is None:
            self._issue("movement_state_unknown", command)
            self._unlocate(values or supported_axes)

    def _set_temperature(self, command: str, params: str):
        kind = THERMAL[command]
        signal = self.nozzle_and_bed[kind]
        signal["commands"] += 1
        signal["waits"] += int(command in WAIT)
        values = _parameters(params, "SIT" if kind == "nozzle" else "S")
        event = self._location(command)
        event["value_c"] = values.get("S") if values else None
        if event["value_c"] is None:
            self._issue("temperature_setpoint_unknown", command)
        else:
            if "I" in values:
                event["selector"] = {"I": values["I"]}
            elif "T" in values:
                event["selector"] = {"T": values["T"]}
            signal["last_setpoint"] = event
        if command in WAIT:
            signal["last_wait"] = event

    def _conditional_command(self, command: str | None, args: str):
        mode = {
            "G90": "xyz_relative", "G91": "xyz_relative",
            "M82": "local_e_relative", "M83": "local_e_relative",
            "G20": "unit", "G21": "unit",
            "G17": "xy_plane", "G18": "xy_plane", "G19": "xy_plane",
        }.get(command)
        if mode is not None:
            self.conditional_changes.add(mode)
        if command is None or command.startswith(("G", "T")):
            self.conditional_changes.add("coords")
        if command is None or (command == "G92" and not args):
            self.conditional_changes.add("e_origin")

    def _forget_conditional_changes(self):
        for channel in self.conditional_changes:
            if channel == "coords":
                self._unlocate()
            else:
                setattr(self, channel, None)
        self.conditional_changes.clear()

    def _command(self, command: str, args: str):
        if command == "M622":
            if not self.conditional_depth:
                self._issue("conditional_block_skipped", command)
            self.conditional_depth += 1
        elif command == "M623":
            if self.conditional_depth == 0:
                self._issue("unexpected_conditional_end", command)
                return
            self.conditional_depth -= 1
            if not self.conditional_depth:
                self._forget_conditional_changes()
        elif self.conditional_depth:
            self._conditional_command(command, args)
        elif command in MOTIONS:
            self.relevant_commands += 1
            self._move(command, args)
        elif command in {"G28", "G92"}:
            self.relevant_commands += 1
            self._set_origin(command, args)
        elif command in THERMAL:
            self.relevant_commands += 1
            self._set_temperature(command, args)
        elif args and command in {"G17", "G18", "G19", "G20", "G21", "G90", "G91", "M82", "M83"}:
            self._issue("unsupported_parameters", command)
        elif command in {"G90", "G91"}:
            self.relevant_commands += 1
            self.xyz_relative = command == "G91"
        elif command in {"M82", "M83"}:
            self.relevant_commands += 1
            self.local_e_relative = command == "M83"
        elif command in {"G20", "G21"}:
            self.relevant_commands += 1
            self.unit = "inch" if command == "G20" else "mm"
        elif command in {"G17", "G18", "G19"}:
            self.relevant_commands += 1
            self.xy_plane = command == "G17"
            if not self.xy_plane:
                self._issue("unsupported_plane", command)
        elif command not in OTHER:
            self._issue("unsupported_command", command)
            if command.startswith("G"):
                self._unlocate("XYZ")
            elif command.startswith("T"):
                self._unlocate("E")

    def _line(self, raw: bytes):
        head, _, comment = raw.partition(b";")
        head = head.strip()
        if not head:
            if not self.conditional_depth:
                self._comment(comment.strip())
            return
        body = head.decode("latin-1").upper()
        match = COMMAND.match(body)
        if match is None:
            if self.conditional_depth:
                self._conditional_command(None, "")
            else:
                self._issue("unsupported_syntax")
                self._unlocate()
            return
        letter, number, suffix = match.groups()
        self._command(f"{letter}{int(number)}{suffix or ''}", body[match.end():].lstrip(" \t"))

    def _report(self, scanned: int, eof: bool, input_hash: str | None, blocked: bool) -> dict:
        modes = {False: "absolute", True: "relative", None: "unknown"}
        samples = self.samples.copy()
        if self.last_issue is not None and samples[-1] is not self.last_issue:
            samples.append(self.last_issue)
        return {
            "schema": SCHEMA,
            "tool": "gcode_lens",
            "status": "blocked" if blocked else ("partial" if self.issues else "ok"),
            "summary": {
                "schema": "3d-gcode-lens/v1", "profile": PROFILE,
                "studio_header_version": self.version, "eof_reached": eof,
                "a1_firmware_semantics": "unknown", "actual_temperature": "not_measured",
                "moves": dict(sorted(self.moves.items())),
                "deposition_by_role": dict(sorted(self.roles.items())),
                "commanded_temperatures": self.nozzle_and_bed,
                "final_preview": {
                    "units": self.unit or "unknown",
                    "xyz_mode": modes[self.xyz_relative],
                    "local_e_mode": modes[self.local_e_relative],
                    "effective_e_mode": modes[self._e_relative],
                    "logical_position_mm": self.coords,
                },
                "layer_markers": self.layer or 0,
                "issue_counts": dict(sorted(self.issues.items())),
                "issue_locations": samples,
            },
            "metrics": {"bytes_scanned": scanned, "lines_scanned": self.line},
            "artifacts": [], "log": None,
            **evidence_fields("PROVEN", Path(__file__), input_hash, [
                "Толкование команд относится к указанному профилю предпросмотра.",
                "При отсутствии команды опоры положение остаётся неизвестным.",
            ]),
        }


def inspect_gcode(path: Path, *, max_bytes: int = MAX_BYTES, max_line_bytes: int = MAX_LINE_BYTES) -> dict:
    """Return observations without writing to the source file or contacting a printer."""
    path = Path(path)
    if max_bytes < 1 or max_line_bytes < 1:
        raise ValueError("Лимиты чтения должны быть положительными")
    preview = _Preview()
    sha = hashlib.sha256()
    scanned = 0
    eof = blocked = False
    try:
        if not path.is_file():
            raise OSError()
        with path.open("rb") as source:
            if os.fstat(source.fileno()).st_size > max_bytes:
                preview._issue("file_budget")
                blocked = True
            else:
                while True:
                    chunk = source.readline(min(max_line_bytes, max_bytes - scanned) + 1)
                    if not chunk:
                        eof = True
                        break
                    preview.line += 1
                    preview.offset = scanned
                    if scanned + len(chunk) > max_bytes:
                        preview._issue("file_budget")
                        break
                    if len(chunk) > max_line_bytes:
                        preview._issue("line_budget")
                        break
                    sha.update(chunk)
                    scanned += len(chunk)
                    if preview.line == 1:
                        chunk = chunk.removeprefix(b"\xef\xbb\xbf")
                    preview._line(chunk)
                if eof and preview.conditional_depth:
                    preview._forget_conditional_changes()
                    preview._issue("unterminated_conditional")
                if eof and not preview.relevant_commands:
                    preview._issue("no_supported_commands")
    except OSError:
        preview._issue("unreadable_file")
        blocked = True
    return preview._report(scanned, eof, sha.hexdigest() if eof else None, blocked)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Просмотреть локальный G-code Bambu Studio без изменений")
    parser.add_argument("gcode", type=Path, help="файл .gcode, сохранённый из Bambu Studio или через slice_check --keep")
    args = parser.parse_args(argv)
    report = inspect_gcode(args.gcode)
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    return {"ok": 0, "partial": 1, "blocked": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
