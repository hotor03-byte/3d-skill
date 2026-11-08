"""Самые резкие кадры видео — по краям самого предмета, а не по фону.

Размытый кадр — частая причина «не та деталь» (пудель v2: лапу строили по кадру с шагом 0,5 с, смазанному
движением руки). Резкость считается как дисперсия лапласиана только в полосе вокруг края предмета
(тёмного на светлом — --mode dark, или светлого на тёмном — light): леопардовый мех на фоне не обманет.

    python sharp_frames.py --video reel.mp4 --from 4 --to 8 --top 4 --out tmp/sharp \
        [--mode dark] [--crop x0,y0,x1,y1] [--scale 3]

Сохраняет кадры целиком (`sharp_<кадр>.jpg`) и, если задан --crop, увеличенный кусок с нерезкой маской
(`sharp_<кадр>_crop.jpg`). Печатает таблицу «кадр, секунда, резкость». Нужен opencv-python-headless.
Пути с кириллицей: запись через imencode().tofile — cv2.imwrite такие пути молча не пишет.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

EDGE_BAND = 9          # ширина полосы вокруг края предмета, px
MIN_EDGE_PX = 300      # меньше — предмета в кадре почти нет, кадр не оценивается


def edge_sharpness(frame: np.ndarray, mode: str = "dark", level: int = 60) -> float:
    """Дисперсия лапласиана в полосе вокруг края предмета (0 — предмета в кадре нет)."""
    import cv2

    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    obj = (g < level) if mode == "dark" else (g > 255 - level)
    obj = obj.astype(np.uint8)
    ker = np.ones((EDGE_BAND, EDGE_BAND), np.uint8)
    band = (cv2.dilate(obj, ker) - cv2.erode(obj, ker)).astype(bool)
    if band.sum() < MIN_EDGE_PX:
        return 0.0
    return float(cv2.Laplacian(g, cv2.CV_32F)[band].var())


def enhance(img: np.ndarray, scale: float, bright: bool = False) -> np.ndarray:
    """Увеличение Ланцошем + нерезкая маска; bright — CLAHE и гамма 0,55: на чёрном пластике видны
    глаз, ноздри, пряди (без этого тёмная деталь — сплошное пятно, пудель v4)."""
    import cv2

    big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4)
    blur = cv2.GaussianBlur(big, (0, 0), 1.2 * scale)
    out = cv2.addWeighted(big, 1.7, blur, -0.7, 0)
    if bright:
        lab = cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
        lab[:, :, 0] = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(6, 6)).apply(lab[:, :, 0])
        out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
        out = (np.power(out.astype(np.float32) / 255, 0.55) * 255).clip(0, 255).astype(np.uint8)
    return out


def save(path: Path, img: np.ndarray) -> None:
    import cv2

    ok, buf = cv2.imencode(path.suffix or ".jpg", img)
    if not ok:
        raise RuntimeError(f"не удалось закодировать {path}")
    buf.tofile(str(path))


def rank(video: Path, t0: float, t1: float, mode: str, level: int,
         roi: tuple[int, int, int, int] | None = None) -> list[tuple[int, float, float]]:
    """[(номер кадра, секунда, резкость)] по убыванию резкости в окне [t0, t1); roi — мерить только в куске
    (голова, лапа): общий кадр бывает резким по телу, а нужная деталь смазана."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise FileNotFoundError(f"видео не открылось: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    i0, i1 = int(t0 * fps), int(t1 * fps)
    cap.set(cv2.CAP_PROP_POS_FRAMES, i0)
    out = []
    for i in range(i0, i1):
        ok, f = cap.read()
        if not ok:
            break
        if roi:
            x0, y0, x1, y1 = roi
            f = f[y0:y1, x0:x1]
        out.append((i, i / fps, edge_sharpness(f, mode, level)))
    cap.release()
    return sorted(out, key=lambda r: -r[2])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", required=True, type=Path)
    ap.add_argument("--from", dest="t0", type=float, default=0.0, help="с секунды")
    ap.add_argument("--to", dest="t1", type=float, default=1e9, help="до секунды")
    ap.add_argument("--top", type=int, default=4)
    ap.add_argument("--mode", choices=["dark", "light"], default="dark")
    ap.add_argument("--level", type=int, default=60, help="порог яркости предмета")
    ap.add_argument("--crop", help="x0,y0,x1,y1 — кусок: по нему мерится резкость и он увеличивается")
    ap.add_argument("--scale", type=float, default=3.0)
    ap.add_argument("--bright", action="store_true", help="высветлить тёмный предмет (CLAHE + гамма)")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import cv2

    roi = tuple(int(v) for v in a.crop.split(",")) if a.crop else None
    rows = rank(a.video, a.t0, a.t1, a.mode, a.level, roi)
    if not rows or rows[0][2] == 0:
        print("предмет в кадрах не найден — проверь --mode/--level и окно времени")
        return 1
    a.out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(a.video))
    print("кадр  секунда  резкость")
    for i, t, v in rows[: a.top]:
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, f = cap.read()
        if not ok:
            continue
        save(a.out / f"sharp_{i:05d}.jpg", f)
        if a.crop:
            x0, y0, x1, y1 = (int(v) for v in a.crop.split(","))
            save(a.out / f"sharp_{i:05d}_crop.jpg", enhance(f[y0:y1, x0:x1], a.scale, a.bright))
        print(f"{i:5d}  {t:7.2f}  {v:8.0f}")
    med = float(np.median([r[2] for r in rows]))
    print(f"медиана окна {med:.0f} — кадры ниже медианы для деталей не брать")
    return 0


if __name__ == "__main__":
    sys.exit(main())
