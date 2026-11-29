"""Record which parts of a figurine can be checked against its reference photos."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from efficiency import read_text, sha256

STATUSES = ("visible", "occluded", "hidden", "unknown")
COLORS = {"visible": "#007660", "occluded": "#a44b00"}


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


def inspect_views(items: list, features: dict, source: Path) -> list[dict]:
    if not isinstance(items, list) or not items:
        raise ValueError("views: нужен хотя бы один локальный кадр")
    views = []
    names = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("views: каждый кадр должен быть объектом")
        view = text_field(item, "view", "views")
        if view in names:
            raise ValueError(f"views: неверное или повторное имя ракурса {view}")
        names.add(view)
        path = (source.parent / text_field(item, "image", view)).resolve()
        silhouette = item.get("silhouette", "unknown")
        if silhouette not in ("full", "cropped", "unknown"):
            raise ValueError(f"{view}: неверный статус силуэта {silhouette!r}")
        with Image.open(path) as image:
            size = image.size
        regions = parse_regions(item.get("regions", {}), features, size, view)
        views.append({"view": view, "path": str(path), "sha256": sha256(path),
                      "size_px": list(size), "silhouette": silhouette, "regions": regions})
    return views


def draw_view(view: dict, output: Path) -> None:
    with Image.open(view["path"]) as original:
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


def build_report(manifest: Path, output: Path) -> dict:
    data = json.loads(read_text(manifest))
    if not isinstance(data, dict):
        raise ValueError("Описание должно быть объектом JSON")
    features = feature_index(data.get("features"))
    views = inspect_views(data.get("views"), features, manifest)
    rows = []
    for key, feature in features.items():
        observed = [{"view": view["view"], "status": view["regions"][key]["status"]}
                    for view in views if key in view["regions"]]
        statuses = {item["status"] for item in observed}
        status = next((item for item in STATUSES if item in statuses), "unknown")
        rows.append({**feature, "status": status, "observations": observed})

    report_path = output / "reference-coverage.json"
    overlays = [output / f"reference-view-{index}.png" for index in range(1, len(views) + 1)]
    input_paths = {Path(view["path"]) for view in views} | {manifest.resolve()}
    if any(path.resolve() in input_paths for path in [report_path, *overlays]):
        raise ValueError("Выходной файл совпадает с входным. Выбери другую папку вывода.")
    output.mkdir(parents=True, exist_ok=True)
    for view, overlay in zip(views, overlays):
        draw_view(view, overlay)
        view["overlay"] = overlay.name
    report = {
        "schema": "3d-reference-coverage/v1",
        "evidence": "provided_annotations",
        "inputs": views,
        "silhouette_review": [view["view"] for view in views if view["silhouette"] != "full"],
        "features": rows,
        "needs_reference": [row for row in rows if row["status"] != "visible"],
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = build_report(args.manifest, args.out)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        print(f"Ошибка разметки: {exc}", file=sys.stderr)
        return 2
    print(f'Ракурсов: {len(report["inputs"])}. '
          f'Деталей без открытого ракурса: {len(report["needs_reference"])}. '
          f'Отчёт: {args.out / "reference-coverage.json"}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
