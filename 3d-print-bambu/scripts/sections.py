#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сечения STL с сеткой в мм — координаты для правки фигурки (рот, глаза, лоб) числами, а не «на глаз».

  python sections.py модель.stl --axis x|y|z --at 17,20.5,23 --out лист.png [--box a0,a1,b0,b1] [--step 2] [--json]

Оси картинки: axis=x → y вправо, z вверх; axis=y → x, z; axis=z → x, y. Каждая 5-я линия сетки темнее.
Печатает пределы контура по каждой плоскости (`--json` — списком). Лист ≤ 1568 px. Ошибки ввода — код 2.
Написан помощником fl-code, доделаны код 2 для неверной оси и сетка (10.11.2026).
"""

import argparse
import json
import math
import os
import sys
from typing import List, Tuple, Optional, Union

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import trimesh


def section_loops(mesh: trimesh.Trimesh, axis: str, at: float) -> List[np.ndarray]:
    """
    Получить контуры сечения модели плоскостью, перпендикулярной заданной оси.

    :param mesh: STL-модель.
    :param axis: ось ('x', 'y' или 'z').
    :param at: координата вдоль оси, где провести сечение.
    :return: список массивов точек контуров (N, 2), в координатах картинки (a, b).
    """
    normal_map = {'x': [1, 0, 0], 'y': [0, 1, 0], 'z': [0, 0, 1]}
    origin_map = {'x': [at, 0, 0], 'y': [0, at, 0], 'z': [0, 0, at]}

    if axis not in normal_map:
        raise ValueError(f"Ось должна быть 'x', 'y' или 'z', получено '{axis}'")

    plane_normal = normal_map[axis]
    plane_origin = origin_map[axis]

    section = mesh.section(plane_origin=plane_origin, plane_normal=plane_normal)
    if section is None:
        return []

    # Преобразовать в дискретные контуры
    contours = section.discrete
    if not contours:
        return []

    # Преобразовать координаты в систему (a, b) — оси картинки
    coord_map = {
        'x': (1, 2),  # y, z
        'y': (0, 2),  # x, z
        'z': (0, 1),  # x, y
    }
    i_a, i_b = coord_map[axis]

    result = []
    for contour in contours:
        points_ab = contour[:, [i_a, i_b]]
        result.append(points_ab)
    return result


def extents(loops: List[np.ndarray]) -> Optional[Tuple[float, float, float, float]]:
    """
    Найти габариты всех контуров.

    :param loops: список контуров.
    :return: (a_min, a_max, b_min, b_max) или None, если контуров нет.
    """
    if not loops:
        return None

    all_points = np.vstack(loops)
    a_min, b_min = all_points.min(axis=0)
    a_max, b_max = all_points.max(axis=0)
    return (a_min, a_max, b_min, b_max)


def draw(sheet_items: List[dict], out: str, box: Optional[Tuple[float, float, float, float]], step: float):
    """
    Нарисовать сечения в файл.

    :param sheet_items: список словарей с ключами 'axis', 'at', 'loops'.
    :param out: путь к выходному PNG-файлу.
    :param box: (a0, a1, b0, b1) — пределы по осям; если None — автоматически.
    :param step: шаг сетки в мм.
    """
    n_sections = len(sheet_items)
    if n_sections == 0:
        raise ValueError("Нет секций для отрисовки")

    axis = sheet_items[0]['axis']
    axis_labels = {
        'x': ('y, мм', 'z, мм'),
        'y': ('x, мм', 'z, мм'),
        'z': ('x, мм', 'y, мм'),
    }
    xlabel, ylabel = axis_labels[axis]

    # Автоматический размер box, если не задан
    if box is None:
        all_extents = [extents(item['loops']) for item in sheet_items]
        valid_extents = [e for e in all_extents if e is not None]
        if valid_extents:
            a_mins, a_maxs, b_mins, b_maxs = zip(*valid_extents)
            a0 = min(a_mins) - 1
            a1 = max(a_maxs) + 1
            b0 = min(b_mins) - 1
            b1 = max(b_maxs) + 1
            box = (a0, a1, b0, b1)
        else:
            # Если все секции пустые, используем стандартный диапазон
            box = (-10, 10, -10, 10)

    a0, a1, b0, b1 = box

    # Определить количество колонок и строк
    cols = min(3, n_sections)
    rows = math.ceil(n_sections / cols)

    fig_width = min(1568, cols * 500) / 100.0
    fig_height = min(1568, rows * 500) / 100.0
    dpi = 100

    fig, axs = plt.subplots(rows, cols, figsize=(fig_width, fig_height), dpi=dpi)
    axs = np.atleast_1d(axs).flatten()

    for idx, item in enumerate(sheet_items):
        ax = axs[idx]
        loops = item['loops']
        value = item['at']

        if not loops:
            ax.text(0.5, 0.5, 'нет сечения', transform=ax.transAxes, ha='center', va='center')
        else:
            for loop in loops:
                ax.plot(loop[:, 0], loop[:, 1], 'k-', lw=0.8)

        ax.set_xlim(a0, a1)
        ax.set_ylim(b0, b1)
        ax.set_aspect('equal')
        ax.set_xlabel(xlabel, fontsize=8)
        ax.set_ylabel(ylabel, fontsize=8)
        ax.tick_params(labelsize=6)

        # сетка на кратных step; каждая 5-я линия (кратная 5·step) темнее
        xt = np.arange(math.ceil(a0 / step) * step, a1 + 1e-9, step)
        yt = np.arange(math.ceil(b0 / step) * step, b1 + 1e-9, step)
        ax.set_xticks(xt)
        ax.set_yticks(yt)
        for v in xt:
            dark = round(v / step) % 5 == 0
            ax.axvline(v, color='#777' if dark else '#ccc', lw=0.7 if dark else 0.4, zorder=0)
        for v in yt:
            dark = round(v / step) % 5 == 0
            ax.axhline(v, color='#777' if dark else '#ccc', lw=0.7 if dark else 0.4, zorder=0)

        ax.set_title(f'{axis} = {value:.1f}', fontsize=10)

    # Скрыть лишние оси
    for idx in range(n_sections, len(axs)):
        axs[idx].set_visible(False)

    plt.tight_layout()
    plt.savefig(out, dpi=dpi)
    plt.close(fig)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Создание сечений STL-модели.")
    parser.add_argument("model", help="Путь к STL-файлу")
    parser.add_argument("--axis", choices=['x', 'y', 'z'], required=True, help="Ось сечения")
    parser.add_argument("--at", required=True, help="Координаты сечений через запятую")
    parser.add_argument("--out", required=True, help="Выходной PNG-файл")
    parser.add_argument("--box", help="Границы в формате a0,a1,b0,b1")
    parser.add_argument("--step", type=float, default=2.0, help="Шаг сетки в мм (по умолчанию 2)")
    parser.add_argument("--json", action="store_true", help="Вывести JSON в stdout")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:          # argparse сам печатает причину; main() возвращает код, а не выходит
        return 2 if exc.code else 0
    if args.step <= 0:
        print("Ошибка: --step должен быть > 0.", file=sys.stderr)
        return 2

    if not os.path.isfile(args.model):
        print(f"Ошибка: файл '{args.model}' не найден.", file=sys.stderr)
        return 2

    try:
        values = [float(v.strip()) for v in args.at.split(",") if v.strip()]
        if not values:
            print("Ошибка: не указаны координаты сечений.", file=sys.stderr)
            return 2
    except ValueError as e:
        print(f"Ошибка в значении --at: {e}", file=sys.stderr)
        return 2

    box = None
    if args.box:
        try:
            box_values = [float(v.strip()) for v in args.box.split(",")]
            if len(box_values) != 4:
                raise ValueError("Нужно 4 значения")
            box = tuple(box_values)
        except Exception as e:
            print(f"Ошибка в значении --box: {e}", file=sys.stderr)
            return 2

    try:
        mesh = trimesh.load(args.model, force='mesh')
    except Exception as e:
        print(f"Ошибка загрузки STL-файла: {e}", file=sys.stderr)
        return 2

    results = []
    sheet_items = []

    # Определяем метки осей заранее для вывода текста
    axis_labels_text = {
        'x': ('y', 'z'),
        'y': ('x', 'z'),
        'z': ('x', 'y'),
    }

    for value in values:
        try:
            loops = section_loops(mesh, args.axis, value)
            ext = extents(loops)
            is_empty = (ext is None)

            result_item = {
                "axis": args.axis,
                "at": round(value, 1),
                "empty": is_empty,
            }

            if not is_empty:
                a_min, a_max, b_min, b_max = ext
                result_item.update({
                    "loops": len(loops),
                    "a": [round(a_min, 2), round(a_max, 2)],
                    "b": [round(b_min, 2), round(b_max, 2)]
                })
            else:
                result_item["loops"] = 0
                result_item["a"] = [None, None]
                result_item["b"] = [None, None]

            results.append(result_item)
            sheet_items.append({
                "axis": args.axis,
                "at": value,
                "loops": loops
            })

            if not args.json:
                if is_empty:
                    print(f"{args.axis}={value:.1f}: нет сечения")
                else:
                    a_min, a_max, b_min, b_max = ext
                    label_a, label_b = axis_labels_text[args.axis]
                    print(f"{args.axis}={value:.1f}: {label_a} {a_min:.2f}…{a_max:.2f}, "
                          f"{label_b} {b_min:.2f}…{b_max:.2f}, петель {len(loops)}")

        except Exception as e:
            print(f"Ошибка при обработке сечения {args.axis}={value}: {e}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps(results, ensure_ascii=False))

    try:
        draw(sheet_items, args.out, box, args.step)
    except Exception as e:
        print(f"Ошибка при создании изображения: {e}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
