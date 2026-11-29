"""Read model metadata and enforce import limits without importing or changing geometry."""
from __future__ import annotations

import argparse
from graphlib import CycleError, TopologicalSorter
import json
import math
from pathlib import Path
import struct
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
import zipfile

from efficiency import SCHEMA, evidence_fields, sha256

MIB = 1024 ** 2
MAX_FILE_BYTES = 256 * MIB
MAX_TRIANGLES = 2_000_000
MAX_JSON_BYTES = 16 * MIB
MAX_MODEL_XML_BYTES = 64 * MIB
OPC_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MODEL_REL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
UNITS_3MF = ("micron", "millimeter", "centimeter", "inch", "foot", "meter")
MESH_FORMATS = {"stl", "glb", "gltf", "3mf"}


class Blocked(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _stl(path: Path, summary: dict, stl_unit: str | None, max_bytes: int, max_triangles: int) -> None:
    from check_fit import read_stl

    try:
        triangles = read_stl(path, max_bytes=max_bytes, max_faces=max_triangles)
    except ValueError as error:
        raise Blocked("stl_read", str(error)) from None
    if not triangles:
        raise Blocked("empty_mesh", "В STL нет треугольников")
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for triangle in triangles:
        for vertex in triangle:
            for axis, value in enumerate(vertex):
                lo[axis] = min(lo[axis], value)
                hi[axis] = max(hi[axis], value)
    dimensions = [upper - lower for lower, upper in zip(lo, hi)]
    if not all(map(math.isfinite, dimensions)):
        raise Blocked("nonfinite_dimensions", "Габарит STL должен быть конечным числом")
    summary.update(unit={"name": stl_unit, "source": "confirmed" if stl_unit else "unknown"},
                   inventory={"triangles": len(triangles)}, dimensions=dimensions,
                   limitations=["STL не задаёт единицы и не хранит разбиение на детали"])


def _read_gltf(path: Path, kind: str, size: int) -> dict:
    with path.open("rb") as stream:
        if kind == "glb":
            header = stream.read(20)
            if len(header) != 20:
                raise Blocked("glb_header", "Truncated GLB header")
            magic, version, total, length, chunk_type = struct.unpack("<4sIIII", header)
            if magic != b"glTF" or version != 2 or total != size or chunk_type != 0x4E4F534A:
                raise Blocked("glb_header", "Invalid GLB 2.0 header")
            if length % 4 or length > min(MAX_JSON_BYTES, size - 20):
                raise Blocked("gltf_json_budget", "GLB JSON chunk exceeds its budget or alignment")
        else:
            length = MAX_JSON_BYTES + 1
        data = stream.read(length)
    if len(data) > MAX_JSON_BYTES or (kind == "glb" and len(data) != length):
        raise Blocked("gltf_json_budget", "Недопустимый размер JSON glTF")
    document = json.loads(data)
    if not isinstance(document, dict) or not isinstance(document.get("asset"), dict):
        raise Blocked("gltf_document", "Неверный документ glTF")
    if document["asset"].get("version") != "2.0":
        raise Blocked("gltf_version", "Поддерживается glTF 2.0")
    return document


def _objects(document: dict, key: str) -> list[dict]:
    values = document.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, dict) for value in values):
        raise Blocked("gltf_document", f"В glTF ожидается список объектов {key}")
    return values


def _index(value, count: int, code: str, message: str) -> int:
    if type(value) is not int or not 0 <= value < count:
        raise Blocked(code, message)
    return value


def _check_triangles(count: int, limit: int) -> None:
    if count > limit:
        raise Blocked("triangle_budget", f"Triangle budget exceeded: {count:,} > {limit:,}")


def _require_no_extensions(required: list[str], summary: dict) -> None:
    summary["required_extensions"] = required
    if required:
        raise Blocked("required_extension_unsupported", "Заявлены обязательные расширения, которые профиль импорта не поддерживает")


def _ordered(graph: dict):
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise Blocked("component_cycle", "Обнаружен цикл ссылок в иерархии модели") from None


def _gltf(path: Path, kind: str, size: int, summary: dict, max_triangles: int) -> None:
    document = _read_gltf(path, kind, size)
    summary.update(unit={"name": "meter", "source": "format"}, up_axis="Y")
    required = document.get("extensionsRequired", [])
    if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
        raise Blocked("gltf_document", "Неверный список extensionsRequired glTF")
    _require_no_extensions(required, summary)
    for key in ("buffers", "images"):
        for resource in _objects(document, key):
            uri = resource.get("uri")
            if uri is not None and (not isinstance(uri, str) or not uri.startswith("data:")):
                raise Blocked("external_resource", "GLB/glTF external resource URI: use a self-contained file")
    accessors = _objects(document, "accessors")
    counts = []
    for mesh in _objects(document, "meshes"):
        triangles = 0
        for primitive in _objects(mesh, "primitives"):
            mode = primitive.get("mode", 4)
            if mode not in (4, 5, 6):
                continue
            attributes = primitive.get("attributes")
            if not isinstance(attributes, dict):
                raise Blocked("gltf_document", "Отсутствуют атрибуты примитива glTF")
            index = _index(primitive.get("indices", attributes.get("POSITION")), len(accessors),
                           "gltf_accessor", "Invalid GLB mesh accessor")
            count = accessors[index].get("count")
            if type(count) is not int or count <= 0:
                raise Blocked("gltf_accessor", "Invalid GLB accessor count")
            triangles += count // 3 if mode == 4 else max(0, count - 2)
        counts.append(triangles)
    nodes = _objects(document, "nodes")
    node_triangles = []
    graph = {}
    for index, node in enumerate(nodes):
        children = node.get("children", [])
        if not isinstance(children, list):
            raise Blocked("gltf_node", "Неверный перечень дочерних узлов glTF")
        graph[index] = [_index(child, len(nodes), "gltf_node", "Неверная ссылка на узел glTF")
                        for child in children]
        if "mesh" in node:
            mesh = _index(node["mesh"], len(counts), "gltf_mesh", "Invalid GLB mesh reference")
            node_triangles.append(counts[mesh])
    _ordered(graph)
    count = max(sum(counts), sum(node_triangles))
    _check_triangles(count, max_triangles)
    summary["inventory"] = {"mesh_definitions": len(counts), "mesh_nodes": len(node_triangles),
                            "nodes": len(nodes), "triangle_budget_count": count}
    summary["not_in_stl"] = [key for key in ("materials", "textures", "skins", "animations", "nodes")
                             if document.get(key)]
    summary["limitations"] = ["Треугольники посчитаны по описанию, без декодирования буферов и проверки геометрии"]


class _XMLBuilder(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.nodes = 0

    def doctype(self, name, public_id, system_id):
        raise Blocked("xml_doctype", "DTD не разрешён в частях 3MF")

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 64 or self.nodes > 1_000_000:
            raise Blocked("xml_structure_budget", "Превышен лимит структуры XML 3MF")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _archive_xml(archive: zipfile.ZipFile, name: str, limit: int):
    try:
        entry = archive.getinfo(name)
    except KeyError:
        raise Blocked("3mf_part_missing", "В 3MF отсутствует обязательная часть пакета") from None
    if entry.file_size > limit:
        raise Blocked("xml_size_budget", "XML 3MF превышает лимит размера")
    with archive.open(entry) as stream:
        return ET.parse(stream, parser=ET.XMLParser(target=_XMLBuilder())).getroot()


def _model_part(archive: zipfile.ZipFile) -> str:
    relationships = _archive_xml(archive, "_rels/.rels", MIB)
    roots = [node for node in relationships.findall(f"{OPC_REL}Relationship") if node.get("Type") == MODEL_REL]
    if relationships.tag != f"{OPC_REL}Relationships" or len(roots) != 1:
        raise Blocked("3mf_root_model", "В корне 3MF нужна одна внутренняя ссылка на модель")
    uri = urlsplit(roots[0].get("Target", ""))
    name = unquote(uri.path).removeprefix("/")
    if (roots[0].get("TargetMode", "Internal") != "Internal" or uri.scheme or uri.netloc
            or uri.query or uri.fragment or not name.lower().endswith(".model")
            or "\\" in name or any(part in ("", ".", "..") for part in name.split("/"))):
        raise Blocked("external_resource", "Корневая модель 3MF должна указывать на часть внутри архива")
    return name


def _3mf(path: Path, summary: dict, max_triangles: int) -> None:
    from slice_check import SliceError, _archive_guard

    with zipfile.ZipFile(path) as archive:
        try:
            _archive_guard(archive)
        except SliceError as error:
            raise Blocked("archive_budget_or_path", str(error)) from None
        if sum(entry.file_size for entry in archive.infolist()) > MAX_FILE_BYTES:
            raise Blocked("archive_budget_or_path", "3MF превышает 256 МиБ после распаковки")
        names = [entry.filename.casefold() for entry in archive.infolist()]
        if len(names) != len(set(names)) or any("\\" in name for name in names):
            raise Blocked("archive_budget_or_path", "В 3MF встречаются неоднозначные пути")
        root_part = _model_part(archive)
        root = _archive_xml(archive, root_part, MAX_MODEL_XML_BYTES)
    if root.tag != f"{CORE}model":
        raise Blocked("3mf_xml", "Главная часть 3MF не содержит модель Core")
    unit = root.get("unit", "millimeter")
    if unit not in UNITS_3MF:
        raise Blocked("3mf_unit", "Неизвестная единица 3MF")
    summary.update(unit={"name": unit, "source": "declared" if "unit" in root.attrib else "format_default"},
                   up_axis="Z", model_part=root_part)
    summary["trimesh_model_part_supported"] = (root_part.casefold() == "3d/3dmodel.model"
                                               and sum("3d/3dmodel.model" in name for name in names) == 1)
    _require_no_extensions(root.get("requiredextensions", "").split(), summary)
    resources, build = root.find(f"{CORE}resources"), root.find(f"{CORE}build")
    if resources is None or build is None:
        raise Blocked("3mf_xml", "В 3MF отсутствует resources или build")
    meshes = 0
    counts, graph = {}, {}
    for obj in resources.findall(f"{CORE}object"):
        obj_id = obj.get("id")
        if not obj_id or not obj_id.isascii() or not obj_id.isdecimal() or obj_id in graph:
            raise Blocked("3mf_object_id", "Объекты 3MF должны иметь уникальные числовые идентификаторы")
        mesh = obj.find(f"{CORE}mesh")
        meshes += mesh is not None
        counts[obj_id] = len(mesh.findall(f"{CORE}triangles/{CORE}triangle")) if mesh is not None else 0
        graph[obj_id] = [_object_reference(node) for node in obj.findall(f"{CORE}components/{CORE}component")]
    items = [_object_reference(node) for node in build.findall(f"{CORE}item")]
    if any(child not in graph for child in items) or any(child not in graph for group in graph.values() for child in group):
        raise Blocked("object_reference", "Ссылка 3MF на отсутствующий объект")
    _check_triangles(sum(counts.values()), max_triangles)
    totals = {}
    for obj_id in _ordered(graph):
        totals[obj_id] = counts[obj_id] + sum(totals[child] for child in graph[obj_id])
        _check_triangles(totals[obj_id], max_triangles)
    count = max(sum(counts.values()), sum(totals[item] for item in items))
    _check_triangles(count, max_triangles)
    components = sum(map(len, graph.values()))
    summary["inventory"] = {"objects": len(graph), "mesh_definitions": meshes, "components": components,
                            "build_items": len(items), "triangle_budget_count": count}
    summary["not_in_stl"] = ["components and build items"] if components or items else []
    if any(node.tag != f"{CORE}object" for node in resources):
        summary["not_in_stl"].append("materials and other resource properties")
    summary["limitations"] = ["Прочитана главная модель Core, без проверки замкнутости, цветов и метаданных слайсера"]


def _object_reference(node) -> str:
    if any(attribute.endswith("}path") for attribute in node.attrib):
        raise Blocked("3mf_external_model_part", "Этот маршрут поддерживает ссылки в пределах главной части 3MF")
    return node.get("objectid", "")


def _step(path: Path, summary: dict) -> None:
    try:
        from OCP.collections import Sequence_TCollection_AsciiString as AsciiSequence
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
    except ImportError:
        raise Blocked("step_reader_unavailable", "Для осмотра STEP нужна локальная CAD-среда с OCP") from None
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise Blocked("step_read", "CAD-ядро не прочитало STEP")
    lengths, angles, solid_angles = AsciiSequence(), AsciiSequence(), AsciiSequence()
    reader.FileUnits(lengths, angles, solid_angles)
    length_units = sorted({lengths.Value(i).ToCString() for i in range(1, lengths.Length() + 1)})
    summary["representation_length_units"] = length_units
    if len(length_units) == 1:
        summary["unit"] = {"name": length_units[0], "source": "representation"}
    else:
        summary["unit"] = {"name": None, "source": "mixed" if length_units else "unknown"}
    summary["inventory"] = {"transfer_roots": reader.NbRootsForTransfer(), "entities": reader.Model().NbEntities()}
    summary["not_in_stl"] = ["CAD assembly structure", "PMI"]
    summary["limitations"] = ["Число корней для переноса не равно числу тел. Наличие PMI и сохранение сборки не проверяются"]


def inspect_model(path: Path, *, stl_unit: str | None = None, max_bytes: int = MAX_FILE_BYTES,
                  max_triangles: int = MAX_TRIANGLES) -> dict:
    """Report format-level facts and blockers. Success is only a partial inspection."""
    path = Path(path)
    kind = path.suffix.lower().removeprefix(".")
    if kind == "stp":
        kind = "step"
    input_hash = None
    uncertainty = {
        "observed": [],
        "assumed": [],
        "not_checked": ["полное соответствие формату", "физическая печать"],
        "next_check": ["проверить размеры и геометрию после импорта"],
    }
    summary = {"schema": "3d-format-preflight/v1", "format": kind, "inspection": "partial",
               "physical_verification": "pending", "issues": [], "uncertainty": uncertainty}
    common_summary_fields = set(summary)
    report = {"schema": SCHEMA, "tool": "format_preflight", "summary": summary,
              "status": "ok", "artifacts": [], "metrics": {}, "log": None}
    try:
        if kind not in MESH_FORMATS and kind != "step":
            raise Blocked("unsupported_format", "Поддерживаются STL, GLB, glTF, 3MF и STEP")
        before = path.stat()
        size = before.st_size
        uncertainty["observed"].append("file_size")
        report["metrics"]["bytes"] = size
        if not path.is_file() or not 0 < size <= max_bytes:
            raise Blocked("file_budget", "Пустой файл или превышен лимит размера")
        try:
            input_hash = sha256(path, max_bytes=max_bytes)
        except ValueError as error:
            raise Blocked("file_budget", str(error)) from None
        uncertainty["observed"].append("input_hash")
        if kind == "stl":
            _stl(path, summary, stl_unit, max_bytes, max_triangles)
        elif kind in ("glb", "gltf"):
            _gltf(path, kind, size, summary, max_triangles)
        elif kind == "3mf":
            _3mf(path, summary, max_triangles)
        else:
            _step(path, summary)
    except Blocked as error:
        report["status"] = "blocked"
        summary["issues"].append({"code": error.code, "severity": "error", "message": str(error)})
    except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile):
        report["status"] = "blocked"
        summary["issues"].append({"code": "unreadable_file", "severity": "error",
                                  "message": "Не удалось прочитать файл как модель указанного формата"})
    if input_hash is not None:
        try:
            after = path.stat()
        except OSError:
            after = None
        if after is None or any(getattr(before, name) != getattr(after, name)
                                for name in ("st_size", "st_mtime_ns", "st_ino")):
            input_hash = None
            uncertainty["observed"].remove("input_hash")
            for field in summary.keys() - common_summary_fields:
                del summary[field]
            report["status"] = "blocked"
            summary["issues"] = [{"code": "input_changed", "severity": "error",
                                  "message": "Модель изменилась во время проверки"}]
        elif report["status"] == "ok":
            uncertainty["observed"].append("format_metadata")
            source = summary.get("unit", {}).get("source")
            if source in ("unknown", "mixed"):
                uncertainty["next_check"].insert(0, "уточнить единицы модели по исходным данным")
            elif source == "confirmed":
                uncertainty["assumed"].append("единицы STL указаны оператором")
    if report["status"] == "blocked":
        uncertainty["next_check"] = ["устранить причину остановки до импорта"]
    report.update(evidence_fields("PROVEN", Path(__file__), input_hash))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--stl-unit", choices=UNITS_3MF,
                        help="единица STL, подтверждённая заданием или автором модели")
    args = parser.parse_args(argv)
    if args.model.suffix.lower() in (".step", ".stp"):
        try:
            from OCP.Message import Message, Message_PrinterOStream
        except ImportError:
            pass  # inspect_model reports the missing reader.
        else:
            # This command owns stdout. The native reader otherwise prints outside the JSON result.
            Message.DefaultMessenger_s().RemovePrinters(Message_PrinterOStream.get_type_descriptor_s())
    report = inspect_model(args.model, stl_unit=args.stl_unit)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
