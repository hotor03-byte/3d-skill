"""Общие настройки тестов: путь к скриптам навыка и генератор простых STL."""
import struct
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "3d-print-bambu" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def box_triangles(w: float, d: float, h: float, x0: float = 0.0, y0: float = 0.0):
    """12 треугольников замкнутого ящика w×d×h с углом в (x0, y0, 0), нормали наружу."""
    v = [(x0, y0, 0), (x0 + w, y0, 0), (x0 + w, y0 + d, 0), (x0, y0 + d, 0),
         (x0, y0, h), (x0 + w, y0, h), (x0 + w, y0 + d, h), (x0, y0 + d, h)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return [tuple(v[i] for i in f) for f in faces]


def write_stl(path: Path, tris) -> Path:
    """Двоичный STL из списка треугольников."""
    with open(path, "wb") as f:
        f.write(b"\0" * 80)
        f.write(struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for p in t:
                f.write(struct.pack("<3f", *p))
            f.write(b"\0\0")
    return path
