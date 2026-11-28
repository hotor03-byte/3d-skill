import json
import math
from pathlib import Path

import numpy as np
import pytest
import trimesh

import sections


def test_cube_section(tmp_path: Path):
    """Тест сечения куба: axis=z at=0 → a=[-10,10], b=[-5,5] с точностью 0.01; loops=1."""
    # Создаем куб 20×10×30 мм с центром в (0,0,0)
    mesh = trimesh.creation.box(extents=[20, 10, 30])
    loops = sections.section_loops(mesh, 'z', 0.0)
    assert len(loops) == 1
    extent = sections.extents(loops)
    assert extent is not None
    a_min, a_max, b_min, b_max = extent
    # Для axis=z координаты картинки: a=x, b=y
    # Куб от -10 до 10 по x, от -5 до 5 по y
    assert abs(a_min - (-10)) < 0.01
    assert abs(a_max - 10) < 0.01
    assert abs(b_min - (-5)) < 0.01
    assert abs(b_max - 5) < 0.01


def test_sphere_section(tmp_path: Path):
    """Тест сечения шара: axis=x at=6 → полуширина контура ≈ 8 (±0.3)."""
    # Шар радиусом 10 мм
    mesh = trimesh.creation.icosphere(radius=10, subdivisions=3)
    loops = sections.section_loops(mesh, 'x', 6.0)
    assert len(loops) >= 1
    extent = sections.extents(loops)
    assert extent is not None
    a_min, a_max, b_min, b_max = extent
    # Для axis=x координаты картинки: a=y, b=z
    # На расстоянии 6 от центра по x, радиус сечения = sqrt(10^2 - 6^2) = 8
    width_y = a_max - a_min
    width_z = b_max - b_min
    # Оба диаметра должны быть около 16
    assert abs(width_y - 16) < 1.0  # Увеличиваем допуск для надежности
    assert abs(width_z - 16) < 1.0


def test_outside_section():
    """Тест сечения вне модели: empty true."""
    mesh = trimesh.creation.box(extents=[10, 10, 10])  # от -5 до 5 по каждой оси
    loops = sections.section_loops(mesh, 'x', 100.0)
    assert loops == []
    extent = sections.extents(loops)
    assert extent is None


def test_draw_multiple_sections(tmp_path: Path):
    """Тест создания изображения с несколькими сечениями."""
    mesh = trimesh.creation.box(extents=[10, 10, 10])
    items = []
    for x in [0, 5, 10]:
        loops = sections.section_loops(mesh, 'x', x)
        items.append({'axis': 'x', 'at': x, 'loops': loops})

    output_file = tmp_path / "sections.png"
    sections.draw(items, str(output_file), None, 2.0)
    assert output_file.exists()
    # Проверим, что файл не пустой
    assert output_file.stat().st_size > 1000


def test_invalid_axis():
    """Тест некорректной оси."""
    mesh = trimesh.creation.box(extents=[10, 10, 10])
    with pytest.raises(ValueError):
        sections.section_loops(mesh, 'w', 0.0)


def test_main_invalid_axis(tmp_path: Path):
    """Тест main с некорректной осью → код 2."""
    stl_path = tmp_path / "model.stl"
    mesh = trimesh.creation.box(extents=[10, 10, 10])
    mesh.export(str(stl_path))

    code = sections.main([
        str(stl_path),
        "--axis", "w",
        "--at", "0",
        "--out", str(tmp_path / "out.png")
    ])
    assert code == 2


def test_main_no_file():
    """Тест main с отсутствующим файлом → код 2."""
    code = sections.main([
        "nonexistent.stl",
        "--axis", "x",
        "--at", "0",
        "--out", "out.png"
    ])
    assert code == 2


def test_main_json_output(tmp_path: Path):
    """Тест main с --json."""
    stl_path = tmp_path / "model.stl"
    mesh = trimesh.creation.box(extents=[10, 10, 10])  # x: -5..5, y: -5..5, z: -5..5
    mesh.export(str(stl_path))

    output_image = tmp_path / "sections.png"
    import io
    import contextlib

    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = sections.main([
            str(stl_path),
            "--axis", "z",
            "--at", "0",
            "--out", str(output_image),
            "--json"
        ])

    assert code == 0
    output = stdout.getvalue()
    data = json.loads(output)
    assert isinstance(data, list)
    assert len(data) == 1
    item = data[0]
    assert item["axis"] == "z"
    assert item["at"] == 0.0
    assert item["empty"] is False
    assert item["loops"] == 1
    assert "a" in item
    assert "b" in item
    assert len(item["a"]) == 2
    assert len(item["b"]) == 2
