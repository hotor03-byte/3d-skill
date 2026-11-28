"""Самые резкие кадры видео — по краям самого предмета, а не по фону.

Размытый кадр — частая причина «не та деталь» (пудель v2: лапу строили по кадру с шагом 0,5 с, смазанному
движением руки). Резкость считается как дисперсия лапласиана только в полосе вокруг края предмета
(тёмного на светлом — --mode dark, или светлого на тёмном — light): леопардовый мех на фоне не обманет.

    python sharp_frames.py --video reel.mp4 --from 4 --to 8 --top 4 --out tmp/sharp \
        [--mode dark] [--crop x0,y0,x1,y1] [--scale 3]

Сохраняет кадры целиком (`sharp_<кадр>.jpg`) и, если задан --crop, увеличенный кусок с нерезкой маской
(`sharp_<кадр>_crop.jpg`). Печатает таблицу «кадр, секунда, резкость». Нужен opencv-python-headless.

Разные ракурсы (видео «обход вокруг фигурки»): N самых резких кадров, заметно отличающихся друг от друга
(миниатюра 16×16, средняя разница > --diff; идея навыка watch, MIT), файлы `view_<кадр>.jpg`:

    python sharp_frames.py --video turn.mp4 --views 6 --step 3 [--diff 12] --out tmp/views

Видео по ссылке (yt-dlp или `uvx yt-dlp`, один файл ≤ 1080p, без ffmpeg) — `--url` вместо `--video`:

    python sharp_frames.py --url https://… --views 6 --step 3 --out tmp/views
Пути с кириллицей: запись через imencode().tofile — cv2.imwrite такие пути молча не пишет.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

EDGE_BAND = 9          # ширина полосы вокруг края предмета, px
MIN_EDGE_PX = 300      # меньше — предмета в кадре почти нет, кадр не оценивается
VIEW_DIFF = 12.0       # средняя разница миниатюр 16×16 (0–255), выше — другой ракурс
DOWNLOAD_TIMEOUT_S = 600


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


def thumb(frame: np.ndarray, size: int = 16) -> np.ndarray:
    """Миниатюра кадра — серый 16×16 float32 (0‑255)."""
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.resize(gray, (size, size), interpolation=cv2.INTER_AREA)


def distinct(
    rows: list[tuple[int, float, float]],
    thumbs: dict[int, np.ndarray],
    n: int,
    diff: float,
) -> list[tuple[int, float, float]]:
    """
    Жадный отбор разных кадров.
    rows – [(кадр, секунда, резкость)] уже отсортированы по убыванию резкости.
    thumbs – словарь кадр → миниатюра (float32 16×16).
    Возвращает выбранные строки, отсортированные по возрастанию секунды.
    """
    selected: list[tuple[int, float, float]] = []
    selected_thumbs: list[np.ndarray] = []
    for row in rows:
        i, _, sharp = row
        if sharp == 0.0:
            continue
        thumb_i = thumbs.get(i)
        if thumb_i is None:
            continue
        if all(np.mean(np.abs(thumb_i - t)) > diff for t in selected_thumbs):
            selected.append(row)
            selected_thumbs.append(thumb_i)
            if len(selected) >= n:
                break
    # сортируем по времени (секунде)
    selected.sort(key=lambda r: r[1])
    return selected


def rank(
    video: Path,
    t0: float,
    t1: float,
    mode: str,
    level: int,
    roi: tuple[int, int, int, int] | None = None,
    step: int = 1,
    thumbs: dict[int, np.ndarray] | None = None,
) -> list[tuple[int, float, float]]:
    """[(номер кадра, секунда, резкость)] по убыванию резкости в окне [t0, t1); roi — мерить только в куске
    (голова, лапа): общий кадр бывает резким по телу, а нужная деталь смазана."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise FileNotFoundError(f"видео не открылось: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    i0, i1 = int(t0 * fps), int(t1 * fps)
    cap.set(cv2.CAP_PROP_POS_FRAMES, i0)
    out: list[tuple[int, float, float]] = []
    for i in range(i0, i1):
        # пропускаем кадры, которые не оцениваются
        if (i - i0) % step != 0:
            cap.grab()
            continue
        ok, f = cap.read()
        if not ok:
            break
        if roi:
            x0, y0, x1, y1 = roi
            f = f[y0:y1, x0:x1]
        sharp = edge_sharpness(f, mode, level)
        out.append((i, i / fps, sharp))
        if thumbs is not None:          # по куску --crop, если он задан
            thumbs[i] = thumb(f)
    cap.release()
    return sorted(out, key=lambda r: -r[2])


def yt_dlp_cmd() -> list[str]:
    """Определить команду запуска yt‑dlp (или uvx yt‑dlp)."""
    path = shutil.which("yt-dlp")
    if path:
        return [path]
    if shutil.which("uvx"):
        return ["uvx", "yt-dlp"]
    raise RuntimeError(
        "нет yt-dlp: pip install yt-dlp или uv tool install yt-dlp"
    )


def download(url: str, out_dir: Path) -> Path:
    """Скачать видео‑файл через yt‑dlp в out_dir, вернуть путь к файлу."""
    cmd = yt_dlp_cmd() + [
        "-f",
        "b[height<=1080]/b",
        "--no-playlist",
        "-o",
        str(out_dir / "%(id)s.%(ext)s"),
        "--print",
        "after_move:filepath",
        url,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=DOWNLOAD_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"yt-dlp не скачал за {DOWNLOAD_TIMEOUT_S} с") from exc
    if result.returncode != 0:
        raise RuntimeError(f"yt-dlp: {result.stderr[-1500:]}")
    for line in reversed(result.stdout.splitlines()):   # последняя непустая строка — путь к файлу
        if line.strip():
            return Path(line.strip())
    raise RuntimeError("yt-dlp не вернул путь к файлу")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", type=Path, help="путь к локальному видео")
    ap.add_argument("--url", type=str, help="URL видео (yt‑dlp)")
    ap.add_argument("--from", dest="t0", type=float, default=0.0, help="с секунды")
    ap.add_argument("--to", dest="t1", type=float, default=1e9, help="до секунды")
    ap.add_argument("--top", type=int, default=4)
    ap.add_argument("--mode", choices=["dark", "light"], default="dark")
    ap.add_argument("--level", type=int, default=60, help="порог яркости предмета")
    ap.add_argument("--crop", help="x0,y0,x1,y1 — кусок: по нему мерится резкость и он увеличивается")
    ap.add_argument("--scale", type=float, default=3.0)
    ap.add_argument("--bright", action="store_true", help="высветлить тёмный предмет (CLAHE + гамма)")
    ap.add_argument("--views", type=int, default=0, help="N разных ракурсов вместо --top")
    ap.add_argument("--diff", type=float, default=VIEW_DIFF, help="порог отличия миниатюр 16×16")
    ap.add_argument("--step", type=int, default=1, help="оценивать каждый step-й кадр (с --views — 3)")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.step < 1 or a.views < 0:
        print("--step должен быть ≥ 1, --views ≥ 0", file=sys.stderr)
        return 2

    # проверка взаимного исключения video / url
    if (a.video is None) == (a.url is None):
        print("Требуется ровно один из параметров: --video или --url", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import cv2

    roi = tuple(int(v) for v in a.crop.split(",")) if a.crop else None

    # определяем путь к видео
    if a.video is not None:
        video_path = a.video
    else:
        try:
            video_path = download(a.url, a.out / "video")
        except RuntimeError as e:
            print(f"Ошибка загрузки: {e}", file=sys.stderr)
            return 2

    thumbs_dict: dict[int, np.ndarray] | None = {} if a.views else None
    rows = rank(
        video_path,
        a.t0,
        a.t1,
        a.mode,
        a.level,
        roi,
        step=a.step,
        thumbs=thumbs_dict,
    )
    if not rows or rows[0][2] == 0:
        print("предмет в кадрах не найден — проверь --mode/--level и окно времени")
        return 1
    a.out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video_path))
    print("кадр  секунда  резкость")
    for i, t, v in ([] if a.views else rows[: a.top]):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, f = cap.read()
        if not ok:
            continue
        save(a.out / f"sharp_{i:05d}.jpg", f)
        if a.crop:
            x0, y0, x1, y1 = (int(v) for v in a.crop.split(","))
            save(
                a.out / f"sharp_{i:05d}_crop.jpg",
                enhance(f[y0:y1, x0:x1], a.scale, a.bright),
            )
        print(f"{i:5d}  {t:7.2f}  {v:8.0f}")

    # обработка разных ракурсов
    if a.views and thumbs_dict is not None:
        selected = distinct(rows, thumbs_dict, a.views, a.diff)
        print(
            f"разных ракурсов: {len(selected)} из {a.views} запрошенных (порог diff {a.diff})"
        )
        if len(selected) < a.views:
            print("уменьшите --diff или расширьте окно")
        for i, t, v in selected:
            print(f"{i:5d}  {t:7.2f}  {v:8.0f}")
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, f = cap.read()
            if not ok:
                continue
            save(a.out / f"view_{i:05d}.jpg", f)
            if a.crop:
                x0, y0, x1, y1 = (int(v) for v in a.crop.split(","))
                save(
                    a.out / f"view_{i:05d}_crop.jpg",
                    enhance(f[y0:y1, x0:x1], a.scale, a.bright),
                )
    med = float(np.median([r[2] for r in rows]))
    print(f"медиана окна {med:.0f} — кадры ниже медианы для деталей не брать")
    return 0


if __name__ == "__main__":
    sys.exit(main())
