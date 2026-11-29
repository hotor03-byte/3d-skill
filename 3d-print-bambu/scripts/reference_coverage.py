"""Record which parts of a figurine can be checked against its reference photos."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, __version__ as pillow_version

from efficiency import evidence_fields

STATUSES = ("visible", "occluded", "hidden", "unknown")
COLORS = {"visible": "#007660", "occluded": "#a44b00"}
MAX_MANIFEST_BYTES = 2 * 1024 ** 2
MAX_IMAGE_BYTES = 64 * 1024 ** 2
MAX_IMAGE_PIXELS = 40_000_000


def _checked_local_path(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    if path.drive.startswith("\\\\"):
        raise ValueError("Для разметки нужна локальная папка")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"В пути есть ссылка или точка перенаправления: {part.name}")
    return path


def _read_limited(path: Path, max_bytes: int) -> bytes:
    path = _checked_local_path(path)
    if not path.is_file():
        raise ValueError(f"Нужен локальный файл: {path.name}")
    if path.stat().st_size > max_bytes:
        raise ValueError(f"Превышен лимит размера файла: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Превышен лимит размера файла: {path.name}")
    return data


def text_field(item: dict, key: str, where: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: укажи непустое поле {key}")
    return value.strip()


def feature_index(items: list) -> dict:
    if not isinstance(items, list) or not items:
        raise ValueError("features: нужен список важных деталей")
    features = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("features: каждая деталь должна быть объектом")
        key = text_field(item, "id", "features")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,24}", key) or key in features:
            raise ValueError(f"features: неверный или повторный ID {key}")
        next_view = text_field(item, "next_view", key) if "next_view" in item else None
        features[key] = {"id": key, "label": text_field(item, "label", key), "next_view": next_view}
    return features


def parse_regions(regions: dict, features: dict, size: tuple[int, int], view: str) -> dict:
    if not isinstance(regions, dict):
        raise ValueError(f"{view}: regions должен быть объектом")
    result = {}
    for key, region in regions.items():
        if key not in features or not isinstance(region, dict):
            raise ValueError(f"{view}/{key}: неизвестная деталь или неверная запись")
        status = region.get("status")
        if status not in STATUSES:
            raise ValueError(f"{view}/{key}: неизвестный статус {status!r}")
        box = region.get("box")
        if status in COLORS:
            if not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box):
                raise ValueError(f"{view}/{key}: нужны четыре целых координаты box")
            x0, y0, x1, y1 = box
            width, height = size
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise ValueError(f"{view}/{key}: box выходит за кадр или пуст")
        elif box is not None:
            raise ValueError(f"{view}/{key}: box нужен для видимой или перекрытой области")
        result[key] = {"status": status, "box": box}
    return result


def inspect_views(items: list, features: dict, source: Path,
                  reference_root: Path | None = None) -> list[dict]:
    if not isinstance(items, list) or not items:
        raise ValueError("views: нужен хотя бы один локальный кадр")
    root = _checked_local_path(reference_root if reference_root is not None else source.parent)
    if not root.is_dir():
        raise ValueError("Указанная папка референсов недоступна")
    views = []
    names = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("views: каждый кадр должен быть объектом")
        view = text_field(item, "view", "views")
        if view in names:
            raise ValueError(f"views: неверное или повторное имя ракурса {view}")
        names.add(view)
        path = Path(os.path.abspath(source.parent / text_field(item, "image", view)))
        if not path.is_relative_to(root):
            raise ValueError(f"{view}: фото находится вне выбранной папки референсов")
        contents = _read_limited(path, MAX_IMAGE_BYTES)
        silhouette = item.get("silhouette", "unknown")
        if silhouette not in ("full", "cropped", "unknown"):
            raise ValueError(f"{view}: неверный статус силуэта {silhouette!r}")
        with Image.open(io.BytesIO(contents)) as image:
            size = image.size
            if size[0] * size[1] > MAX_IMAGE_PIXELS:
                raise ValueError(f"{view}: превышен лимит пикселей фотографии")
        regions = parse_regions(item.get("regions", {}), features, size, view)
        views.append({"view": view, "path": str(path), "sha256": hashlib.sha256(contents).hexdigest(),
                      "size_px": list(size), "silhouette": silhouette, "regions": regions})
    return views


def draw_view(view: dict, output: Path) -> None:
    contents = _read_limited(Path(view["path"]), MAX_IMAGE_BYTES)
    if hashlib.sha256(contents).hexdigest() != view["sha256"]:
        raise ValueError(f'{view["view"]}: фотография изменилась во время разметки')
    with Image.open(io.BytesIO(contents)) as original:
        annotated = original.convert("RGB")
    draw = ImageDraw.Draw(annotated)
    for key, region in view["regions"].items():
        if region["box"] is None:
            continue
        x0, y0, x1, y1 = region["box"]
        color = COLORS[region["status"]]
        draw.rectangle((x0, y0, x1 - 1, y1 - 1), outline=color, width=2)
        label = f'{key} / {region["status"]}'
        _, _, label_width, label_height = draw.textbbox((0, 0), label)
        label_x = max(0, min(x0, annotated.width - label_width - 4))
        label_y = max(0, y0 - label_height - 4)
        draw.rectangle((label_x, label_y, label_x + label_width + 4, label_y + label_height + 4), fill=color)
        draw.text((label_x + 2, label_y + 1), label, fill="white")
    annotated.save(output)


def build_report(manifest: Path, output: Path, *, reference_root: Path | None = None) -> dict:
    manifest = _checked_local_path(manifest)
    output = _checked_local_path(output)
    if output.exists():
        raise ValueError("Папка вывода уже существует. Укажи новую папку.")
    contents = _read_limited(manifest, MAX_MANIFEST_BYTES)
    data = json.loads(contents.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Описание должно быть объектом JSON")
    features = feature_index(data.get("features"))
    views = inspect_views(data.get("views"), features, manifest, reference_root)
    rows = []
    for key, feature in features.items():
        observed = [{"view": view["view"], "status": view["regions"][key]["status"]}
                    for view in views if key in view["regions"]]
        statuses = {item["status"] for item in observed}
        status = next((item for item in STATUSES if item in statuses), "unknown")
        rows.append({**feature, "status": status, "observations": observed})

    report = {
        **evidence_fields("PROVEN", Path(__file__), hashlib.sha256(contents).hexdigest(),
                          ["Статусы деталей заданы в разметке"], pillow=pillow_version),
        "schema": "3d-reference-coverage/v1",
        "evidence": "provided_annotations",
        "inputs": views,
        "silhouette_review": [view["view"] for view in views if view["silhouette"] != "full"],
        "features": rows,
        "needs_reference": [row for row in rows if row["status"] != "visible"],
        "uncertainty": {
            "observed": ["размеры и хэши исходных фото", "рамки по разметке"],
            "assumed": ["видимость деталей по указанным статусам"],
            "not_checked": ["соответствие геометрии", "физический масштаб"],
            "next_check": ["сопоставить отмеченные детали с рендером модели"],
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".reference-coverage-", dir=output.parent) as temporary:
        staged = Path(temporary) / "report"
        staged.mkdir()
        for index, view in enumerate(views, start=1):
            view["overlay"] = f"reference-view-{index}.png"
            draw_view(view, staged / view["overlay"])
        (staged / "reference-coverage.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _checked_local_path(output)
        if output.exists():
            raise ValueError("Папка вывода уже существует. Укажи новую папку.")
        staged.rename(output)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference-root", type=Path, help="разрешённая папка фотографий")
    args = parser.parse_args(argv)
    try:
        report = build_report(args.manifest, args.out, reference_root=args.reference_root)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        print(f"Ошибка разметки: {exc}", file=sys.stderr)
        return 2
    print(f'Ракурсов: {len(report["inputs"])}. '
          f'Деталей без открытого ракурса: {len(report["needs_reference"])}. '
          f'Отчёт: {args.out / "reference-coverage.json"}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
