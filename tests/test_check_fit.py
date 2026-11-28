import json
import os
import struct
import importlib
from pathlib import Path

import pytest

import check_fit  # noqa: E402  (путь к scripts/ — в conftest.py)


def write_box_stl(path: Path, w: float, d: float, h: float, binary: bool = True) -> None:
    """Пишет замкнутый прямоугольный ящик (12 треугольников) в STL."""
    hw, hd = w / 2.0, d / 2.0
    verts = [
        (-hw, -hd, 0.0), (hw, -hd, 0.0), (hw, hd, 0.0), (-hw, hd, 0.0),
        (-hw, -hd, h),  (hw, -hd, h),  (hw, hd,  h),  (-hw, hd,  h),
    ]
    # Поверхности: низ, верх, боковые грани. Обход против часовой снаружи.
    tris = [
        (0, 3, 2),  # низ (нормаль -Z)
        (0, 2, 1),
        (4, 5, 6),  # верх (нормаль +Z)
        (4, 6, 7),
        (0, 1, 5),  # перед (нормаль -Y)
        (0, 5, 4),
        (1, 2, 6),  # прав (нормаль +X)
        (1, 6, 5),
        (2, 3, 7),  # зад (нормаль +Y)
        (2, 7, 6),
        (3, 0, 4),  # лев (нормаль -X)
        (3, 4, 7),
    ]

    def normal(a, b, c):
        """Векторное произведение, нормаль к грани."""
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        nx = u[1] * v[2] - u[2] * v[1]
        ny = u[2] * v[0] - u[0] * v[2]
        nz = u[0] * v[1] - u[1] * v[0]
        length = (nx * nx + ny * ny + nz * nz) ** 0.5
        if length == 0.0:
            return (0.0, 0.0, 0.0)
        return (nx / length, ny / length, nz / length)

    if binary:
        header = b"binary STL written by test"  # 80 байт
        header = header.ljust(80, b"\x00")
        num_tri = len(tris)
        with open(path, "wb") as f:
            f.write(header)
            f.write(struct.pack("<I", num_tri))
            for t in tris:
                a, b, c = verts[t[0]], verts[t[1]], verts[t[2]]
                n = normal(a, b, c)
                f.write(struct.pack("<3f", *n))
                f.write(struct.pack("<3f3f3f", *a, *b, *c))
                f.write(struct.pack("<H", 0))  # attribute
    else:
        lines = ["solid box", ]
        for t in tris:
            a, b, c = verts[t[0]], verts[t[1]], verts[t[2]]
            n = normal(a, b, c)
            lines.append(f"  facet normal {n[0]:.6f} {n[1]:.6f} {n[2]:.6f}")
            lines.append("    outer loop")
            lines.append(f"      vertex {a[0]:.6f} {a[1]:.6f} {a[2]:.6f}")
            lines.append(f"      vertex {b[0]:.6f} {b[1]:.6f} {b[2]:.6f}")
            lines.append(f"      vertex {c[0]:.6f} {c[1]:.6f} {c[2]:.6f}")
            lines.append("    endloop")
            lines.append("  endfacet")
        lines.append("endsolid box")
        with open(path, "w", encoding="ascii") as f:
            f.write("\n".join(lines) + "\n")


def test_cube_binary(tmp_path):
    """Куб 20×20×20 в двоичном STL."""
    p = tmp_path / "cube.stl"
    write_box_stl(p, 20.0, 20.0, 20.0, binary=True)
    r = check_fit.check(p)
    assert r["ok"] is True
    assert r["size_mm"] == [20.0, 20.0, 20.0]
    assert r["volume_cm3"] == 8.0
    assert r["watertight"] is True
    assert r["base_area_mm2"] == 400.0
    assert r["inverted"] is False
    assert r["problems"] == []


def test_cube_ascii(tmp_path):
    """Тот же куб в ASCII STL."""
    p = tmp_path / "cube_ascii.stl"
    write_box_stl(p, 20.0, 20.0, 20.0, binary=False)
    r = check_fit.check(p)
    assert r["volume_cm3"] == 8.0


def test_corner_zone_fail(tmp_path):
    """Ящик 240×240×10 попадает в угловую зону."""
    p = tmp_path / "big.stl"
    write_box_stl(p, 240.0, 240.0, 10.0)
    r = check_fit.check(p)
    assert r["ok"] is False
    assert any("не помещается" in prob for prob in r["problems"])


def test_corner_zone_pass(tmp_path):
    """Ящик 245×190×10 помещается."""
    p = tmp_path / "fits.stl"
    write_box_stl(p, 245.0, 190.0, 10.0)
    r = check_fit.check(p)
    assert r["ok"] is True


def test_height_fail(tmp_path):
    """Ящик высотой 260 не помещается по высоте."""
    p = tmp_path / "tall.stl"
    write_box_stl(p, 20.0, 20.0, 260.0)
    r = check_fit.check(p)
    assert r["ok"] is False


def test_not_watertight(tmp_path):
    """Удаление одного треугольника нарушает замкнутость."""
    p = tmp_path / "open.stl"
    write_box_stl(p, 20.0, 20.0, 20.0, binary=True)
    # Переписываем с одним треугольником меньше
    data = p.read_bytes()
    # 80 байт заголовок + 4 байта count + count * 50 байт
    num = struct.unpack("<I", data[80:84])[0]
    assert num == 12
    # убираем первый треугольник и правим счётчик
    new_data = data[:80] + struct.pack("<I", num - 1) + data[84 + 50:]
    p.write_bytes(new_data)
    r = check_fit.check(p)
    assert r["watertight"] is False
    assert any("не замкнута" in prob for prob in r["problems"])


def test_inverted_normals(tmp_path):
    """Вывернутые нормали."""
    p = tmp_path / "inverted.stl"
    write_box_stl(p, 20.0, 20.0, 20.0, binary=True)
    data = p.read_bytes()
    num = struct.unpack("<I", data[80:84])[0]
    new_tris = []
    for i in range(num):
        off = 84 + i * 50
        n = data[off:off + 12]
        v = data[off + 12:off + 12 + 36]
        attr = data[off + 48:off + 50]
        # Меняем порядок вершин: a, b, c -> a, c, b (разворачиваем треугольник)
        # Порядок float: a (3), b (3), c (3)
        a = v[0:12]
        b = v[12:24]
        c = v[24:36]
        new_v = a + c + b
        new_tris.append(n + new_v + attr)
    new_data = data[:84] + b"".join(new_tris)
    p.write_bytes(new_data)
    r = check_fit.check(p)
    assert any("вывернуты" in w for w in r["warnings"])
    assert r["ok"] is True


def test_tall_thin_warning(tmp_path):
    """Высокий тонкий столбик 3×3×40."""
    p = tmp_path / "thin.stl"
    write_box_stl(p, 3.0, 3.0, 40.0)
    r = check_fit.check(p)
    assert any("опоры" in w for w in r["warnings"])


def test_garbage_file(tmp_path):
    """Пустой/мусорный файл."""
    p = tmp_path / "garbage.stl"
    p.write_bytes(b"hello")
    rc = check_fit.main([str(p)])
    assert rc == 2


def test_main_json(tmp_path, capsys):
    """main с хорошим кубом и --json."""
    p = tmp_path / "good.stl"
    write_box_stl(p, 20.0, 20.0, 20.0)
    rc = check_fit.main([str(p), "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["ok"] is True


def test_env_printer_bed(monkeypatch):
    """Переменная окружения PRINTER_BED."""
    monkeypatch.setenv("PRINTER_BED", "100,100,100")
    importlib.reload(check_fit)
    assert check_fit.BED_X == 100.0
    assert check_fit.BED_Y == 100.0
    assert check_fit.BED_Z == 100.0

    monkeypatch.delenv("PRINTER_BED", raising=False)
    importlib.reload(check_fit)
    assert check_fit.BED_X == 250.0  # значение по умолчанию


def test_env_printer_bed_bad(monkeypatch):
    """Неверное значение PRINTER_BED."""
    monkeypatch.setenv("PRINTER_BED", "abc")
    with pytest.raises(SystemExit):
        importlib.reload(check_fit)
    monkeypatch.delenv("PRINTER_BED", raising=False)
    importlib.reload(check_fit)


def test_plate_with_empty_corner_fits(tmp_path):
    """Стол из двух деталей: габарит задевает угловую зону, но сам угол пуст — точная проверка пропускает."""
    from conftest import box_triangles, write_stl
    tris = box_triangles(150, 236, 5, x0=90, y0=0) + box_triangles(60, 150, 5, x0=0, y0=86)
    p = write_stl(tmp_path / "plate.stl", tris)
    r = check_fit.check(p)
    assert r["placement"]["variants"][0]["hits_corner_zone"] is False
    assert r["ok"] is True
    # а сплошной ящик того же габарита в угол попадает
    solid = write_stl(tmp_path / "solid.stl", box_triangles(240, 236, 5))
    assert check_fit.check(solid)["ok"] is False

@pytest.mark.parametrize("size", [(246.004, 10, 10), (10, 10, 250.004)])
def test_dimensions_above_limit_do_not_round_into_fit(tmp_path, size):
    path = tmp_path / "oversize.stl"
    write_box_stl(path, *size)
    assert not check_fit.check(path)["ok"]


def test_small_nonzero_volume_is_valid(tmp_path):
    path = tmp_path / "small.stl"
    write_box_stl(path, 1, 1, 1)
    assert check_fit.check(path)["ok"]


@pytest.mark.parametrize("binary", [False, True])
def test_malformed_stl_does_not_stop_batch(tmp_path, capsys, binary):
    broken = tmp_path / "broken.stl"
    if binary:
        write_box_stl(broken, 20, 20, 20)
        payload = bytearray(broken.read_bytes())
        struct.pack_into("<f", payload, 84 + 12, float("inf"))
        broken.write_bytes(payload)
    else:
        broken.write_text("solid invalid\nvertex 0 0\nvertex 1 0 0\nvertex 0 1 0\nendsolid\n")
    good = tmp_path / "good.stl"
    write_box_stl(good, 20, 20, 20)
    assert check_fit.main([str(broken), str(good), "--json"]) == 2
    bad_result, good_result = json.loads(capsys.readouterr().out)
    assert not bad_result["ok"] and good_result["ok"]
