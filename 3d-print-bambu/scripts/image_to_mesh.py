# /// script
# requires-python = ">=3.11"
# dependencies = ["gradio_client", "trimesh", "scipy", "networkx", "fast-simplification", "manifold3d", "pillow"]
# ///
"""Картинка персонажа/фигурки → печатная сетка STL через нейросеть image-to-3D (Hunyuan3D-2 на Hugging Face).

Запуск (зависимости uv ставит сам):
    uv run --no-project --python 3.13 "$S/image_to_mesh.py" --img ref.jpg --out STL/фигурка.stl --height-mm 120
        [--base-mm 3] [--seed 1234] [--octree 384] [--faces 200000] [--keep-glb tmp/raw.glb]
    Готовая сетка другого сервиса (Hyper3D Rodin, Meshy, Tripo — скачана в браузере) вместо генерации:
    uv run ... image_to_mesh.py --mesh raw.glb --out STL/фигурка.stl --height-mm 120 [--up auto|y|z]

Что делает: фон убирает сам сервис; сетка Y-вверх → Z-вверх, лицом к −Y (вид «спереди» = как на картинке);
склейка вершин, только самый крупный кусок (мелкий мусор — прочь), заделка дыр, упрощение до --faces граней,
масштаб по высоте, на стол, по центру. --base-mm T — круглая подставка толщиной T мм (диаметр — по габариту
низа, фигурка врезается в неё на 1 мм; объединение manifold3d). Итог печатает: замкнута ли, сколько кусков
выброшено, объём, площадь опоры. Код 1 — сетка не замкнута или сервис не ответил.

Сервис бесплатный (ZeroGPU), дневная квота на IP; кончилась — пробует следующее пространство из --space,
с токеном Hugging Face (переменная HF_TOKEN, пользователь задаёт сам) квота больше. Генерация 10–60 с.
Разные --seed дают разные варианты: плохо вышло лицо или поза — попробовать 2–3 seed и выбрать по снимку.
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import shutil
import sys
import time

from format_preflight import MESH_FORMATS, inspect_model

SPACES = ("tencent/Hunyuan3D-2", "tencent/Hunyuan3D-2.1", "frogleo/Image-to-3D")


def generate(img: str, spaces: list[str], seed: int, octree: int) -> str:
    """Путь к GLB от первого ответившего пространства."""
    from gradio_client import Client, handle_file

    errors = []
    for space in spaces:
        try:
            t = time.time()
            token = os.environ.get("HF_TOKEN")
            client = Client(space, verbose=False, **({"token": token} if token else {}))
            # по именам: у Hunyuan3D-2.1 нет поля caption, порядок полей другой (позиционно — «provide a caption»)
            res = client.predict(image=handle_file(img), steps=30, guidance_scale=5.0, seed=seed,
                                 octree_resolution=octree, check_box_rembg=True, num_chunks=8000,
                                 randomize_seed=False, api_name="/shape_generation")
            path = res[0]
            if isinstance(path, dict):
                path = path.get("value") or path.get("path")
            print(f"сетка: {space}, {time.time() - t:.0f} с")
            return path
        except Exception as e:  # noqa: BLE001 — сервис чужой, причины разные; пробуем следующий
            msg = str(e)
            hint = " (квота ZeroGPU на сегодня кончилась)" if "quota" in msg.lower() or "zerogpu" in msg.lower() else ""
            errors.append(f"{space}: {msg[:200]}{hint}")
            print(f"не вышло: {errors[-1]}", file=sys.stderr)
    raise RuntimeError("ни одно пространство не ответило:\n  " + "\n  ".join(errors))


def clean(mesh, faces: int):
    """Склейка, самый крупный кусок, заделка дыр, упрощение. Возвращает (сетка, выброшено кусков)."""
    import trimesh

    mesh.merge_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()
    parts = mesh.split(only_watertight=False)
    main = max(parts, key=lambda p: len(p.faces))
    if not main.is_watertight:
        trimesh.repair.fill_holes(main)
        trimesh.repair.fix_normals(main)
    if len(main.faces) > faces:
        main = main.simplify_quadric_decimation(face_count=faces)
        main.merge_vertices()
    return main, len(parts) - 1


def up_axis(path: str, up: str) -> str:
    """Ось «вверх» входной сетки: glTF/GLB/OBJ по стандарту Y-вверх, STL/3MF — Z-вверх (auto)."""
    if up in ("y", "z"):
        return up
    if up != "auto":
        raise ValueError(f"--up: auto, y или z, а не {up!r}")
    return "z" if os.path.splitext(path)[1].lower() in (".stl", ".3mf", ".ply") else "y"


def place(mesh, height: float, up: str = "y"):
    """Z-вверх, лицом к −Y, масштаб по высоте, на стол и по центру. up="y" — сетка Y-вверх (glTF)."""
    import trimesh

    if up == "y":
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [1, 0, 0]))
    if mesh.extents[2] < 1e-6:
        raise ValueError("сетка плоская по высоте: другой --up или другой вариант сетки")
    mesh.apply_scale(height / mesh.extents[2])
    lo, hi = mesh.bounds
    mesh.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    return mesh


def add_base(mesh, thickness: float, height: float):
    """Круглая подставка под низом фигурки; фигурка врезается на 1 мм, итог снова высотой height."""
    import trimesh

    low = mesh.vertices[mesh.vertices[:, 2] < height * 0.15]
    radius = float(max(abs(low[:, 0]).max(), abs(low[:, 1]).max())) * 1.15 + 3
    disk = trimesh.creation.cylinder(radius=radius, height=thickness, sections=128)
    disk.apply_translation([0, 0, thickness / 2])
    fig = mesh.copy()
    fig.apply_translation([0, 0, thickness - 1])
    joined = trimesh.boolean.union([disk, fig], engine="manifold")
    return place_on_table(joined, height)


def place_on_table(mesh, height: float):
    mesh.apply_scale(height / mesh.extents[2])
    lo, hi = mesh.bounds
    mesh.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    return mesh


def finalize(mesh):
    """Сетка, которая останется замкнутой и после записи в STL: координаты float32 (как в STL), склейка,
    затем проход через manifold3d (гарантирует многообразие). Без этого check_fit.py находил 2–3 «незамкнутых
    ребра» (стенд 05.11.2026: все фигурки)."""
    import manifold3d
    import numpy as np
    import trimesh

    m = trimesh.Trimesh(mesh.vertices.astype(np.float32).astype(np.float64), mesh.faces, process=True)
    man = manifold3d.Manifold(manifold3d.Mesh(vert_properties=np.asarray(m.vertices, dtype=np.float32),
                                              tri_verts=np.asarray(m.faces, dtype=np.uint32)))
    if man.status() != manifold3d.Error.NoError:
        return m
    # микрорёбра (< 0,01 мм) схлопывает сам manifold3d, сохраняя замкнутость; check_fit склеивает вершины
    # ближе 0,0001 мм, и без этого шага на сетках нейросети находил 2–6 «незамкнутых рёбер»
    out = man.simplify(0.01).to_mesh()
    return trimesh.Trimesh(np.asarray(out.vert_properties, dtype=np.float32)[:, :3].astype(np.float64),
                           np.asarray(out.tri_verts), process=True)


def footprint(mesh) -> float:
    """Площадь граней, лежащих на столе (z < 0,2 мм, нормаль вниз), мм²."""
    import numpy as np

    tri_z = mesh.triangles[:, :, 2].max(axis=1)
    down = mesh.face_normals[:, 2] < -0.95
    return float(np.sum(mesh.area_faces[(tri_z < 0.2) & down]))


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # консоль Windows по умолчанию cp1251: «×», «³» роняли скрипт ПОСЛЕ записи STL (код 1)
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--img", help="картинка: один персонаж, лучше на однотонном фоне, целиком")
    src.add_argument("--mesh", help="готовая сетка (GLB/OBJ/STL) другого сервиса: без генерации, только обработка")
    ap.add_argument("--up", default="auto", choices=("auto", "y", "z"),
                    help="ось «вверх» в --mesh: auto — GLB/OBJ Y, STL Z")
    ap.add_argument("--out", required=True, help="итоговый STL")
    ap.add_argument("--height-mm", type=float, required=True)
    ap.add_argument("--base-mm", type=float, default=0.0, help="толщина круглой подставки (0 — не добавлять)")
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--octree", type=int, default=384, help="детальность 256–512 (больше — мельче детали)")
    ap.add_argument("--faces", type=int, default=200_000, help="граней после упрощения")
    ap.add_argument("--space", default=",".join(SPACES), help="пространства Hugging Face по порядку")
    ap.add_argument("--keep-glb", help="сохранить сырую сетку сервиса")
    a = ap.parse_args(argv)

    if a.mesh:
        if not os.path.isfile(a.mesh):
            print(f"нет файла сетки: {a.mesh}", file=sys.stderr)
            return 1
        glb, up = a.mesh, up_axis(a.mesh, a.up)
    else:
        try:
            glb = generate(a.img, [s for s in a.space.split(",") if s], a.seed, a.octree)
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 1
        up = "y"
    path = Path(glb)
    kind = path.suffix.lower().removeprefix(".")
    if kind in MESH_FORMATS:
        report = inspect_model(path)
        summary = report["summary"]
        if report["status"] != "ok":
            for issue in summary["issues"]:
                print(f"{issue['code']}: {issue['message']}", file=sys.stderr)
            return 1
        if kind == "3mf" and not summary["trimesh_model_part_supported"]:
            print("Этот импортёр 3MF ожидает главную модель по пути 3D/3dmodel.model", file=sys.stderr)
            return 1
        unit = summary["unit"]["name"] or "нет указания"
        print(f"Вход: {kind.upper()}, единицы: {unit}, размеры модели по --height-mm")
        if summary.get("not_in_stl"):
            print("STL не хранит: " + ", ".join(summary["not_in_stl"]))
    if not a.mesh and a.keep_glb:
        os.makedirs(os.path.dirname(os.path.abspath(a.keep_glb)), exist_ok=True)
        shutil.copy(glb, a.keep_glb)

    import trimesh

    try:
        raw = trimesh.load(glb, force="mesh")
    except Exception as e:  # noqa: BLE001 — чужой файл: формат, пустая сцена
        print(f"сетка не читается: {glb}: {e}", file=sys.stderr)
        return 1
    if len(raw.faces) == 0:
        print(f"в файле нет треугольников: {glb}", file=sys.stderr)
        return 1
    mesh, dropped = clean(raw, a.faces)
    try:
        mesh = place(mesh, a.height_mm, up)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if a.base_mm > 0:
        mesh = add_base(mesh, a.base_mm, a.height_mm)
    mesh = finalize(mesh)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    mesh.export(a.out)
    if not os.path.isfile(a.out) or os.path.getsize(a.out) == 0:
        print(f"STL не записан: {a.out}", file=sys.stderr)
        return 1
    ext = mesh.extents
    print(f"STL: {a.out}\n  габарит {ext[0]:.1f} × {ext[1]:.1f} × {ext[2]:.1f} мм, граней {len(mesh.faces)}, "
          f"выброшено мелких кусков {dropped}\n  замкнута: {'да' if mesh.is_watertight else 'НЕТ'}"
          + (f", объём {mesh.volume / 1000:.1f} см³" if mesh.is_watertight else "")
          + f", опора на столе {footprint(mesh):.0f} мм²")
    if footprint(mesh) < 150:
        print("  ВНИМАНИЕ: опора меньше 150 мм² — фигурка может упасть или оторваться: --base-mm 3")
    return 0 if mesh.is_watertight else 1


if __name__ == "__main__":
    raise SystemExit(main())
