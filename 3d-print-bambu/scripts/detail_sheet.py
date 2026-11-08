"""Лист «видео | модель» по деталям: каждая строка — крупный кадр и снимок модели того же места.

Сравнение силуэта (compare_ref) не видит, что морда «только очертания», а помпон — гладкий шар:
это видно лишь рядом с крупным кадром. Запуск:

    python detail_sheet.py --row "Морда=tmp/head_video.jpg,tmp/head_model.png" \
                           --row "Лапы=tmp/paw_video.jpg,tmp/paw_model.png" --out STL/детали.png

Картинок в строке может быть больше двух (несколько кадров, затем модель). Нужен только pillow.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROW_H = 420
GAP = 20
TITLE_H = 44


def _font(size: int):
    try:
        return ImageFont.truetype("arial.ttf", size)
    except OSError:
        return ImageFont.load_default()


def parse_row(spec: str) -> tuple[str, list[Path]]:
    if "=" not in spec:
        raise ValueError(f"--row {spec}: нужно «Подпись=картинка1,картинка2»")
    title, files = spec.split("=", 1)
    paths = [Path(p.strip()) for p in files.split(",") if p.strip()]
    if len(paths) < 2:
        raise ValueError(f"--row {spec}: нужно минимум 2 картинки (видео и модель)")
    for p in paths:
        if not p.is_file():
            raise FileNotFoundError(f"нет файла {p}")
    return title.strip(), paths


def build(rows: list[tuple[str, list[Path]]], row_h: int = ROW_H) -> Image.Image:
    font = _font(28)
    strips = []
    for title, paths in rows:
        ims = []
        for p in paths:
            im = Image.open(p).convert("RGB")
            ims.append(im.resize((max(1, round(im.width * row_h / im.height)), row_h)))
        strip = Image.new("RGB", (sum(i.width for i in ims) + GAP * (len(ims) - 1), row_h + TITLE_H), "white")
        ImageDraw.Draw(strip).text((10, 6), f"{title}: видео  |  модель", fill="black", font=font)
        x = 0
        for im in ims:
            strip.paste(im, (x, TITLE_H))
            x += im.width + GAP
        strips.append(strip)
    sheet = Image.new("RGB", (max(s.width for s in strips), sum(s.height for s in strips)), "white")
    y = 0
    for s in strips:
        sheet.paste(s, (0, y))
        y += s.height
    return sheet


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--row", action="append", required=True, help="Подпись=видео.jpg[,…],модель.png")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--row-h", type=int, default=ROW_H)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        rows = [parse_row(r) for r in a.row]
    except (ValueError, FileNotFoundError) as e:
        ap.error(str(e))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    sheet = build(rows, a.row_h)
    sheet.save(a.out)
    print(f"лист: {a.out} {sheet.width}×{sheet.height}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
