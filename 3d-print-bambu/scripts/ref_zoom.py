"""Увеличенные куски фото с сеткой в ИСХОДНЫХ пикселях — чтобы снимать координаты деталей точно.

Зачем: модель по фото строится по координатам углов, концов, краёв, а на уменьшенном кадре их читают «на глаз»
(маска с трещинами, 04.11.2026: такие обрезки писались заново 4 раза — zoom, eyezoom, quad, grid4).
Поверх можно нарисовать свою обводку (--trace) и проверить, что обведено верно; тот же JSON понимает
compare_ref.py --ref-trace.

    python ref_zoom.py --img фото.webp --box 140,210,285,285 [--box …] [--k 6] [--step 5]
                       [--trace обводка.json] [--closed] --out tmp/zoom

Сетка: линии на координатах, кратных --step (синие), каждая пятая — красная с подписью (жёлтым).
--trace — JSON {"имя": [[x, y], …]} в пикселях исходного фото; --closed — замкнуть обводку (контур выреза).
Файлы: <out>_1.png, <out>_2.png, … (одна рамка и --out *.png — ровно этот файл). Код 2 — ошибка ввода.
"""

import argparse
import json
import os
import sys
from PIL import Image, ImageDraw, ImageFont


def parse_box(s: str) -> tuple[int, int, int, int]:
    """
    Преобразует строку 'x0,y0,x1,y1' в кортеж целых чисел.
    
    Args:
        s: Строка с координатами, разделёнными запятыми.
    
    Returns:
        Кортеж (x0, y0, x1, y1).
    
    Raises:
        ValueError: Если не удаётся распарсить 4 числа, или x1<=x0, или y1<=y0.
    """
    parts = s.split(',')
    if len(parts) != 4:
        raise ValueError(f"Ожидается 4 числа, получено {len(parts)}: {s}")
    try:
        x0, y0, x1, y1 = (int(p.strip()) for p in parts)
    except ValueError as e:
        raise ValueError(f"Неверные координаты: {s}") from e
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"Пустой прямоугольник: x1<=x0 или y1<=y0 в {s}")
    return x0, y0, x1, y1


def clip_box(box: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """
    Обрезает прямоугольник по размерам изображения.
    
    Args:
        box: Прямоугольник (x0, y0, x1, y1).
        size: Размеры изображения (ширина, высота).
    
    Returns:
        Обрезанный прямоугольник.
    
    Raises:
        ValueError: Если после обрезки прямоугольник пуст.
    """
    x0, y0, x1, y1 = box
    w, h = size
    nx0 = max(0, min(x0, w))
    ny0 = max(0, min(y0, h))
    nx1 = max(0, min(x1, w))
    ny1 = max(0, min(y1, h))
    if nx1 <= nx0 or ny1 <= ny0:
        raise ValueError(f"Прямоугольник полностью вне изображения: {box} при размере {size}")
    return nx0, ny0, nx1, ny1


def zoom(img: Image.Image, box: tuple[int, int, int, int], k: int = 4, step: int = 10,
         traces: dict[str, list[list[int]]] | None = None, closed: bool = False) -> Image.Image:
    """
    Создаёт увеличенный кусок изображения с сеткой и обводкой ломаных.
    
    Args:
        img: Исходное изображение.
        box: Координаты куска (x0, y0, x1, y1).
        k: Коэффициент увеличения.
        step: Шаг сетки в исходных пикселях.
        traces: Словарь с ломаными в формате {имя: [[x, y], ...]}.
    
    Returns:
        Новое изображение RGB с сеткой и обводкой.
    """
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    # Вырезаем кусок и увеличиваем
    crop = img.crop((x0, y0, x1, y1))
    zoomed = crop.resize((w * k, h * k), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(zoomed)
    
    # Шрифт
    try:
        font = ImageFont.truetype("arial.ttf", 12)
    except OSError:
        font = ImageFont.load_default()
    
    # Сетка
    red = (255, 60, 60)
    blue = (0, 110, 255)
    yellow = (255, 230, 0)
    thick_step = 5 * step
    
    # Вертикальные линии (x)
    for x in range((x0 // step + 1) * step, x1, step):     # линии — на кратных шагу координатах
        X = (x - x0) * k
        is_thick = (x % thick_step == 0)
        color = red if is_thick else blue
        draw.line([(X, 0), (X, h * k)], fill=color, width=1)
        if is_thick:
            # Подпись у верхнего края
            draw.text((X + 2, 2), str(x), fill=yellow, font=font)
    
    # Горизонтальные линии (y)
    for y in range((y0 // step + 1) * step, y1, step):
        Y = (y - y0) * k
        is_thick = (y % thick_step == 0)
        color = red if is_thick else blue
        draw.line([(0, Y), (w * k, Y)], fill=color, width=1)
        if is_thick:
            # Подпись у левого края
            draw.text((2, Y + 2), str(y), fill=yellow, font=font)
    
    # Обводка traces
    if traces:
        green = (0, 220, 0)
        for name, points in traces.items():
            if not points:
                continue
            # Преобразуем точки в координаты увеличенного изображения
            zoomed_points = [((x - x0 + 0.5) * k, (y - y0 + 0.5) * k) for x, y in points]
            # Рисуем ломаную
            if closed and len(zoomed_points) > 2:
                zoomed_points = zoomed_points + zoomed_points[:1]
            if len(zoomed_points) > 1:
                draw.line(zoomed_points, fill=green, width=2)
            # Рисуем точки и подпись к первой
            for i, (px, py) in enumerate(zoomed_points):
                draw.ellipse([(px - 3, py - 3), (px + 3, py + 3)], fill=green, outline=green)
                if i == 0:
                    draw.text((px + 5, py - 10), name, fill=green, font=font)
    
    return zoomed


def main(argv: list[str] | None = None) -> int:
    """
    Точка входа: парсинг аргументов, обработка изображений и сохранение результатов.
    
    Args:
        argv: Список аргументов командной строки (None для использования sys.argv).
    
    Returns:
        Код завершения (0 при успехе, 2 при ошибке).
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    
    ap = argparse.ArgumentParser(description="Увеличение кусков фото с сеткой и обводкой")
    ap.add_argument("--img", required=True, help="Путь к исходному фото")
    ap.add_argument("--box", action="append", required=True, help="Прямоугольник x0,y0,x1,y1 (можно повторять)")
    ap.add_argument("--k", type=int, default=4, help="Коэффициент увеличения (по умолчанию 4)")
    ap.add_argument("--step", type=int, default=10, help="Шаг сетки в пикселях (по умолчанию 10)")
    ap.add_argument("--trace", help="Путь к JSON-файлу с трассировками")
    ap.add_argument("--closed", action="store_true", help="замкнуть обводку (контур выреза)")
    ap.add_argument("--out", required=True, help="Префикс выходного файла")
    
    args = ap.parse_args(argv)
    
    # Загрузка изображения
    if not os.path.isfile(args.img):
        ap.error(f"Файл не найден: {args.img}")
    try:
        img = Image.open(args.img).convert("RGB")
    except OSError as e:
        ap.error(f"Не удалось открыть изображение: {e}")
    
    # Загрузка traces
    traces = None
    if args.trace:
        if not os.path.isfile(args.trace):
            ap.error(f"Файл трассировки не найден: {args.trace}")
        with open(args.trace, "r", encoding="utf-8") as f:
            traces = json.load(f)
    
    # Обработка боксов
    try:
        clipped_boxes = [clip_box(parse_box(b), img.size) for b in args.box]
    except ValueError as e:
        ap.error(str(e))
    
    # Определение имён выходных файлов
    out_dir = os.path.dirname(args.out)
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    
    single_box = len(clipped_boxes) == 1
    out_files = []
    if single_box and args.out.endswith(".png"):
        out_files.append(args.out)
    else:
        for i, _ in enumerate(clipped_boxes, start=1):
            base, ext = os.path.splitext(args.out)
            if ext == ".png":
                out_files.append(f"{base}_{i}.png")
            else:
                out_files.append(f"{args.out}_{i}.png")
    
    # Генерация изображений
    for i, box in enumerate(clipped_boxes):
        zoomed = zoom(img, box, k=args.k, step=args.step, traces=traces, closed=args.closed)
        out_path = out_files[i]
        zoomed.save(out_path)
        print(f"{out_path} box={box[0]},{box[1]},{box[2]},{box[3]} k={args.k}")
    
    return 0


if __name__ == "__main__":
    sys.exit(main())
