"""Сравнение модели с фото-референсом: лист «фото | модель» и замер пропорций.

Зачем: глазом по памяти пропорции фото переносятся плохо (маска с трещинами, 04.11.2026:
три версии «не как на фото»). Скрипт ставит фото и снимок модели рядом в одном масштабе по высоте,
рисует общую сетку по 10 % высоты и печатает ширину силуэта на каждом уровне — расхождения видны числами.

Запуск:
  python compare_ref.py --ref фото.webp --ref-crop 105,45,480,495 --ref-mode dark \
      --render tmp/front.png --label "модель спереди" --out tmp/cmp_front.png [--json]

--ref-crop  — прямоугольник x0,y0,x1,y1 с ОДНИМ видом предмета на фото (без подписей и стрелок размеров).
Силуэт выделяется по отличию от цвета рамки кадра (фон фото/рендера однотонный). Проверить глазом
на листе: контур силуэта обведён красным; если обвёл не то — поправить --ref-crop или --tol.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

LEVELS = [i / 10 for i in range(1, 10)]
PANEL_H = 700


def silhouette(img: Image.Image, tol: float, mode: str = "auto") -> np.ndarray:
    """Маска предмета без дыр (вырезы глаз и т. п. закрыты — сравниваем контур).

    auto  — пиксели, далёкие от медианного цвета рамки кадра (рендер на ровном фоне);
    dark  — предмет темнее фона: яркость < tol (тёмная вещь на сером фото);
    light — предмет светлее фона: яркость > tol.
    Тонкие линии (стрелки размеров) убираются размыканием, остаётся самая большая область.
    """
    from scipy import ndimage

    a = np.asarray(img.convert("RGB"), dtype=float)
    if mode == "dark":
        m = a.mean(axis=2) < tol
    elif mode == "light":
        m = a.mean(axis=2) > tol
    else:
        border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        m = np.linalg.norm(a - np.median(border, axis=0), axis=2) > tol
    r = max(2, min(m.shape) // 150)
    m = ndimage.binary_opening(m, iterations=r)
    lab, n = ndimage.label(m)
    if n == 0:
        raise SystemExit("силуэт не найден — проверь --ref-crop / --tol / --ref-mode")
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    m = lab == (1 + int(np.argmax(sizes)))
    return ndimage.binary_fill_holes(ndimage.binary_closing(m, iterations=r))


def bbox(m: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(m)
    if len(xs) == 0:
        raise SystemExit("силуэт не найден — проверь --ref-crop / --tol")
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def profile(m: np.ndarray) -> dict:
    x0, y0, x1, y1 = bbox(m)
    h, w = y1 - y0, x1 - x0
    widths, centers = [], []
    for f in LEVELS:
        row = m[y0 + int(f * (h - 1))]
        xs = np.nonzero(row)[0]
        widths.append(round((xs.max() - xs.min() + 1) / h, 3) if len(xs) else 0.0)
        centers.append(round(((xs.max() + xs.min()) / 2 - x0) / w, 3) if len(xs) else 0.0)
    return {"aspect_w_h": round(w / h, 3), "width_at_level": widths, "center_at_level": centers,
            "bbox": [int(x0), int(y0), int(x1), int(y1)]}


def panel(img: Image.Image, m: np.ndarray, title: str) -> Image.Image:
    x0, y0, x1, y1 = bbox(m)
    pad = int(0.04 * (y1 - y0))
    box = (max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad))
    crop = img.convert("RGB").crop(box)
    edge = Image.fromarray((m[box[1]:box[3], box[0]:box[2]] * 255).astype(np.uint8))
    k = PANEL_H / crop.height
    crop = crop.resize((max(1, int(crop.width * k)), PANEL_H))
    edge = edge.resize(crop.size)
    e = np.asarray(edge) > 127
    outline = e ^ np.roll(e, 1, 0) | e ^ np.roll(e, 1, 1)
    arr = np.asarray(crop).copy()
    arr[outline] = (220, 40, 40)
    out = Image.fromarray(arr)
    d = ImageDraw.Draw(out)
    top, bot = (y0 - box[1]) * k, (y1 - box[1]) * k
    for f in [0.0, *LEVELS, 1.0]:
        y = top + f * (bot - top)
        d.line([(0, y), (out.width, y)], fill=(0, 140, 255), width=1)
        d.text((3, y - 12), f"{int(f * 100)}%", fill=(0, 90, 200))
    cx = ((x0 + x1) / 2 - box[0]) * k
    d.line([(cx, 0), (cx, out.height)], fill=(0, 140, 255), width=1)
    try:
        font = ImageFont.truetype("arial.ttf", 22)  # шрифт по умолчанию без кириллицы
    except OSError:
        font = ImageFont.load_default()
    d.text((8, 8), title, fill=(0, 0, 0), font=font)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="фото | модель: один масштаб, сетка, пропорции")
    ap.add_argument("--ref", required=True, type=Path)
    ap.add_argument("--ref-crop", help="x0,y0,x1,y1 — один вид предмета на фото")
    ap.add_argument("--render", required=True, type=Path, action="append")
    ap.add_argument("--label", action="append", default=[])
    ap.add_argument("--tol", type=float, default=40.0, help="порог для рендера: отличие от фона (0–441)")
    ap.add_argument("--ref-mode", choices=["auto", "dark", "light"], default="auto",
                    help="как выделять предмет на фото: dark — тёмный на светлом фоне")
    ap.add_argument("--ref-tol", type=float, help="порог для фото (яркость 0–255 в dark/light)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251

    ref = Image.open(a.ref)
    if a.ref_crop:
        ref = ref.crop(tuple(int(v) for v in a.ref_crop.split(",")))
    items = [("фото", ref)] + [
        (a.label[i] if i < len(a.label) else p.stem, Image.open(p)) for i, p in enumerate(a.render)]

    panels, report = [], {}
    for i, (name, img) in enumerate(items):
        if i == 0:
            m = silhouette(img, a.ref_tol or (60 if a.ref_mode != "auto" else a.tol), a.ref_mode)
        else:
            m = silhouette(img, a.tol)
        report[name] = profile(m)
        panels.append(panel(img, m, name))

    W = sum(p.width for p in panels) + 10 * (len(panels) + 1)
    sheet = Image.new("RGB", (W, PANEL_H + 20), (255, 255, 255))
    x = 10
    for p in panels:
        sheet.paste(p, (x, 10))
        x += p.width + 10
    a.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(a.out)

    ref_p = report["фото"]
    for name, r in report.items():
        if name == "фото":
            continue
        r["diff_width"] = [round(m - f, 3) for m, f in zip(r["width_at_level"], ref_p["width_at_level"])]
        r["diff_aspect"] = round(r["aspect_w_h"] - ref_p["aspect_w_h"], 3)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"лист: {a.out}")
        print("уровень (% высоты сверху):", " ".join(f"{int(f*100):>5}" for f in LEVELS))
        for name, r in report.items():
            print(f"{name[:22]:22s} ш/в={r['aspect_w_h']:.2f}  ширина/высоту:",
                  " ".join(f"{v:5.2f}" for v in r["width_at_level"]))
            if "diff_width" in r:
                print(f"{'  разница с фото':22s}            ",
                      " ".join(f"{v:+5.2f}" for v in r["diff_width"]))
        print("|разница| > 0.05 — заметно глазу: править форму")
    return 0


if __name__ == "__main__":
    sys.exit(main())
