"""Набор для правки фигурок в Blender без окна (импортируется скриптом, который запущен внутри Blender).

Скрипт проекта (src/<имя>_blender.py) запускается так:
  python blender_run.py src/юлий_глаза.py -- вход.stl выход.stl
и начинается с
  import blender_kit as bk
  src, out = bk.args()[:2]
  body = bk.load(src)
  ...                                  # примитивы, булевы, детали
  bk.snap(out + '.png', [body], box=(x0, x1, y0, y1, z0, z1))   # проверка после шага
  bk.save(body, out)

Правила, за которые набор отвечает сам (reference/pitfalls.md, «Blender без окна»):
- сетка из bmesh всегда с пересчитанными нормалями; резак с объёмом ≤ 0 — ошибка, а не тихий промах;
- каждая булева операция печатает объём до и после; пустой результат, рост объёма при вычитании и операция,
  которая ничего не изменила, — исключение KitError (ничего не изменила намеренно — allow_noop=True);
- резаки — по одному (соединённые и пересекающиеся резаки EXACT превращает в пустоту);
- модификаторы применяются через вычисленную сетку, без bpy.ops и активного объекта;
- все пути — абсолютные (относительный путь Blender пишет от корня диска).
Морда фигурки смотрит к −Y, верх — +Z (так кладёт image_to_mesh.py); азимут −90 — вид спереди.
"""
from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
from collections import deque

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

MAX_SIDE = 1568            # больше Claude ужимает картинку (reference/vision.md)
CLAY = (0.85, 0.72, 0.6)   # цвет «глины» на снимке
OPS = {'cut': 'DIFFERENCE', 'difference': 'DIFFERENCE', 'sub': 'DIFFERENCE',
       'add': 'UNION', 'union': 'UNION', 'intersect': 'INTERSECT', 'and': 'INTERSECT'}
AXES = {'x': 0, 'y': 1, 'z': 2}
PLANE = {'x': (1, 2), 'y': (0, 2), 'z': (0, 1)}   # оси точек pts у prism: x → (y, z), y → (x, z), z → (x, y)


class KitError(RuntimeError):
    """Операция дала заведомо неверный результат (пусто, вывернуто, ничего не изменилось)."""


def log(*parts) -> None:
    print('BK', *parts, flush=True)


def args() -> list[str]:
    """Аргументы скрипта: всё после '--' в строке запуска Blender."""
    return sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []


# ---------- сцена, файлы, измерения ----------

def reset() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _link(name: str, bm: bmesh.types.BMesh) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def _import(path: str) -> None:
    ext = os.path.splitext(path)[1].lower()
    if ext == '.stl':
        bpy.ops.wm.stl_import(filepath=path)
    elif ext == '.obj':
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == '.ply':
        bpy.ops.wm.ply_import(filepath=path)
    elif ext in ('.glb', '.gltf'):
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        raise KitError(f'не умею читать {ext}: нужен STL, OBJ, PLY или GLB')


def load(path: str, name: str = 'body', reset_scene: bool = True) -> bpy.types.Object:
    """Сетка из файла одним объектом в мировых координатах (несколько сеток GLB сливаются)."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise KitError(f'нет файла {path}')
    if reset_scene:
        reset()
    before = set(bpy.data.objects)
    _import(path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == 'MESH']
    if not meshes:
        raise KitError(f'в {path} нет сетки')
    bm = bmesh.new()
    for o in meshes:
        tmp = o.data.copy()
        tmp.transform(o.matrix_world)
        bm.from_mesh(tmp)
        bpy.data.meshes.remove(tmp)
    for o in new:
        bpy.data.objects.remove(o, do_unlink=True)
    ob = _link(name, bm)
    log('load', os.path.basename(path), stats(ob, count_pieces=False))
    return ob


def save(ob: bpy.types.Object, path: str) -> dict:
    """STL только этого объекта; печатает грани, габарит, объём, открытые рёбра и число кусков."""
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for o in bpy.context.view_layer.objects:
        o.select_set(o is ob)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.wm.stl_export(filepath=path, export_selected_objects=True, apply_modifiers=True)
    info = stats(ob)
    log('save', os.path.basename(path), info)
    return info


def verts(ob: bpy.types.Object) -> np.ndarray:
    """Вершины (n, 3) в мировых координатах."""
    co = np.empty(len(ob.data.vertices) * 3, dtype=np.float64)
    ob.data.vertices.foreach_get('co', co)
    co = co.reshape(-1, 3)
    m = np.array(ob.matrix_world)
    return co @ m[:3, :3].T + m[:3, 3]


def in_box(pts: np.ndarray, box) -> np.ndarray:
    x0, x1, y0, y1, z0, z1 = box
    return ((pts[:, 0] >= x0) & (pts[:, 0] <= x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1)
            & (pts[:, 2] >= z0) & (pts[:, 2] <= z1))


def bounds(ob: bpy.types.Object, box=None) -> tuple[np.ndarray, np.ndarray]:
    """Габарит (lo, hi) всех вершин или только вершин в коробке (x0, x1, y0, y1, z0, z1)."""
    pts = verts(ob)
    if box is not None:
        pts = pts[in_box(pts, box)]
        if len(pts) == 0:
            raise KitError(f'в коробке {box} нет вершин {ob.name}')
    return pts.min(0), pts.max(0)


def volume(ob: bpy.types.Object) -> float:
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    v = bm.calc_volume(signed=True)
    bm.free()
    return v


def count_islands(bm: bmesh.types.BMesh) -> int:
    """Число несвязанных кусков сетки (обход по рёбрам)."""
    seen = set()
    count = 0
    for start in bm.verts:
        if start.index in seen:
            continue
        count += 1
        queue = deque([start])
        seen.add(start.index)
        while queue:
            v = queue.popleft()
            for e in v.link_edges:
                w = e.other_vert(v)
                if w.index not in seen:
                    seen.add(w.index)
                    queue.append(w)
    return count


def stats(ob: bpy.types.Object, count_pieces: bool = True) -> dict:
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bm.verts.index_update()
    lo, hi = bounds(ob) if len(ob.data.vertices) else (np.zeros(3), np.zeros(3))
    info = {'faces': len(bm.faces), 'size': [round(float(v), 2) for v in hi - lo],
            'volume': round(bm.calc_volume(signed=True), 2),
            'open_edges': sum(1 for e in bm.edges if not e.is_manifold)}
    if count_pieces:
        info['pieces'] = count_islands(bm)
    bm.free()
    return info


# ---------- примитивы-резаки (нормали наружу, мировые координаты) ----------

def _finish(name: str, bm: bmesh.types.BMesh) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    ob = _link(name, bm)
    if volume(ob) <= 0:
        raise KitError(f'{name}: объём ≤ 0 — сетка не замкнута или вырождена')
    return ob


def prism(name: str, pts, axis: str = 'x', span=(0.0, 1.0)) -> bpy.types.Object:
    """Призма: многоугольник pts в плоскости двух других осей, вытянутый вдоль axis от span[0] до span[1].
    axis x → pts = (y, z); y → (x, z); z → (x, y). Порядок обхода любой — нормали пересчитываются."""
    if len(pts) < 3:
        raise KitError(f'{name}: нужно ≥ 3 точек')
    ia, (i1, i2) = AXES[axis], PLANE[axis]
    bm = bmesh.new()
    rings = []
    for a in span:
        ring = []
        for p in pts:
            co = [0.0, 0.0, 0.0]
            co[ia], co[i1], co[i2] = a, p[0], p[1]
            ring.append(bm.verts.new(co))
        rings.append(ring)
    lo, hi = rings
    n = len(pts)
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    return _finish(name, bm)


def box(name: str, size, centre, rot=(0.0, 0.0, 0.0)) -> bpy.types.Object:
    """Коробка size (dx, dy, dz) с центром centre, поворот rot — углы Эйлера XYZ в радианах."""
    bm = bmesh.new()
    m = Matrix.LocRotScale(Vector(centre), Euler(rot), Vector(size))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)
    return _finish(name, bm)


def sphere(name: str, r: float, centre, seg: int = 48) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(seg // 2, 8), radius=r,
                              matrix=Matrix.Translation(Vector(centre)))
    return _finish(name, bm)


def cylinder(name: str, r: float, p0, p1, seg: int = 48, r1: float | None = None) -> bpy.types.Object:
    """Цилиндр (или конус, если задан r1 — радиус у p1) от точки p0 до p1."""
    a, b = Vector(p0), Vector(p1)
    d = b - a
    if d.length <= 0:
        raise KitError(f'{name}: p0 и p1 совпадают')
    rot = Vector((0, 0, 1)).rotation_difference(d.normalized())
    m = Matrix.LocRotScale((a + b) / 2, rot, Vector((1, 1, 1)))
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r,
                          radius2=r if r1 is None else r1, depth=d.length, matrix=m)
    return _finish(name, bm)


def _catmull(pts: np.ndarray, per: int) -> np.ndarray:
    """Сглаженная линия через все точки (Катмулл-Ром), per отрезков между соседними точками."""
    p = np.vstack([2 * pts[0] - pts[1], pts, 2 * pts[-1] - pts[-2]])
    out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for t in np.linspace(0, 1, per, endpoint=False):
            out.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2
                              + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
    out.append(pts[-1])
    return np.array(out)


def tube(name: str, pts, r, seg: int = 16, per: int = 6) -> bpy.types.Object:
    """Трубка по точкам с закрытыми концами: прядь, бровь, валик века, борозда (резать ею).
    r — число или список радиусов по точкам (сужение пряди к кончику)."""
    pts = np.asarray(pts, dtype=float)
    if len(pts) < 2:
        raise KitError(f'{name}: нужно ≥ 2 точек')
    radii = np.full(len(pts), float(r)) if np.isscalar(r) else np.asarray(r, dtype=float)
    if len(radii) != len(pts) or (radii <= 0).any():
        raise KitError(f'{name}: радиусов должно быть столько же, сколько точек, и все > 0')
    if len(pts) > 2:
        line = _catmull(pts, per)
        t = np.linspace(0, len(pts) - 1, len(line))
        rad = np.interp(t, np.arange(len(pts)), radii)
    else:
        line, rad = pts, radii
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.bevel_depth, cu.bevel_resolution, cu.use_fill_caps = 1.0, max(seg // 4 - 1, 1), True
    sp = cu.splines.new('POLY')
    sp.points.add(len(line) - 1)
    for p, (co, rr) in enumerate(zip(line, rad)):
        sp.points[p].co = (*co, 1.0)
        sp.points[p].radius = rr
    tmp = bpy.data.objects.new(name + '_curve', cu)
    bpy.context.scene.collection.objects.link(tmp)
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(tmp, do_unlink=True)
    bpy.data.curves.remove(cu)
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)   # шов колпачков — иначе сетка не замкнута
    return _finish(name, bm)


def copy(ob: bpy.types.Object, name: str) -> bpy.types.Object:
    new = ob.copy()
    new.data = ob.data.copy()
    new.name = name
    bpy.context.scene.collection.objects.link(new)
    return new


def mirror(ob: bpy.types.Object, axis: str = 'x', at: float = 0.0, name: str | None = None) -> bpy.types.Object:
    """Зеркальная копия относительно плоскости axis = at (вторая бровь, второй глаз)."""
    new = copy(ob, name or ob.name + '_m')
    i = AXES[axis]
    bm = bmesh.new()
    bm.from_mesh(new.data)
    for v in bm.verts:
        v.co[i] = 2 * at - v.co[i]
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(new.data)
    bm.free()
    return new


def remove(*obs: bpy.types.Object) -> None:
    for o in obs:
        me = o.data if o.type == 'MESH' else None
        bpy.data.objects.remove(o, do_unlink=True)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)


# ---------- модификаторы и булевы ----------

def _apply(ob: bpy.types.Object, mod: bpy.types.Modifier) -> None:
    """Применить модификатор через вычисленную сетку (без bpy.ops и активного объекта)."""
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    ob.modifiers.remove(mod)
    old = ob.data
    ob.data = me
    if old.users == 0:
        bpy.data.meshes.remove(old)


def boolean(target: bpy.types.Object, tool: bpy.types.Object, op: str = 'cut', solver: str = 'EXACT',
            keep_tool: bool = False, allow_noop: bool = False) -> float:
    """Булева операция с проверкой объёма; возвращает изменение объёма, мм³."""
    mode = OPS.get(op.lower(), op.upper())
    if mode not in ('DIFFERENCE', 'UNION', 'INTERSECT'):
        raise KitError(f'операция {op}: нужна cut, add или intersect')
    v_tool = volume(tool)
    if v_tool <= 0:
        raise KitError(f'{tool.name}: объём резака {v_tool:.3f} ≤ 0 — вывернутые нормали или дыра')
    v0 = volume(target)
    m = target.modifiers.new(f'{mode}_{tool.name}', 'BOOLEAN')
    m.operation, m.object, m.solver = mode, tool, solver
    _apply(target, m)
    v1 = volume(target)
    log(f'{mode} {tool.name}: {v0:.2f} → {v1:.2f} мм³')
    if not keep_tool:
        remove(tool)
    eps = max(1e-3, 1e-6 * abs(v0))
    if v1 <= eps:
        raise KitError(f'{mode} {getattr(tool, "name", "")}: результат пустой — резаки не должны пересекаться '
                       'между собой, сетка цели должна быть замкнута')
    if (mode == 'DIFFERENCE' and v1 > v0 + eps) or (mode == 'UNION' and v1 < v0 - eps) \
            or (mode == 'INTERSECT' and v1 > v0 + eps):
        raise KitError(f'{mode}: объём изменился не в ту сторону ({v0:.2f} → {v1:.2f})')
    if abs(v1 - v0) <= eps and not allow_noop:
        raise KitError(f'{mode}: объём не изменился — резак не задел цель (координаты? нормали?)')
    return v1 - v0


def cut(target: bpy.types.Object, *tools: bpy.types.Object, **kw) -> None:
    for t in tools:                       # по одному: соединённые резаки EXACT превращает в пустоту
        boolean(target, t, 'cut', **kw)


def add(target: bpy.types.Object, *tools: bpy.types.Object, **kw) -> None:
    for t in tools:
        boolean(target, t, 'add', **kw)


def shrink(ob: bpy.types.Object, axis: str, mm: float, keep: str = 'centre') -> None:
    """Ужать вдоль оси на mm с каждой подвижной стороны: keep='centre' — обе стороны внутрь,
    'max' — сторона с большей координатой на месте, 'min' — с меньшей. Так утапливают зубы за губы
    (Displace по нормалям выворачивает тонкое)."""
    i = AXES[axis]
    co = verts(ob)[:, i]
    lo, hi = float(co.min()), float(co.max())
    size = hi - lo
    moving = 2 if keep == 'centre' else 1
    if size - moving * mm <= 0:
        raise KitError(f'{ob.name}: по {axis} всего {size:.2f} мм — ужать на {mm} нельзя')
    k = (size - moving * mm) / size
    pivot = {'centre': (lo + hi) / 2, 'max': hi, 'min': lo}[keep]
    for v in ob.data.vertices:
        v.co[i] = pivot + (v.co[i] - pivot) * k
    ob.data.update()


def smooth(ob: bpy.types.Object, iterations: int = 5, factor: float = 0.5, box=None,
           pin_below_z: float | None = None) -> int:
    """Лапласово сглаживание с сохранением объёма: только вершины в коробке (если задана) и выше
    pin_below_z (плоское дно подставки не скругляется). Возвращает число сдвигаемых вершин."""
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    pick = []
    for v in bm.verts:
        p = v.co
        if pin_below_z is not None and p.z < pin_below_z:
            continue
        if box is not None and not (box[0] <= p.x <= box[1] and box[2] <= p.y <= box[3] and box[4] <= p.z <= box[5]):
            continue
        pick.append(v)
    for _ in range(iterations):
        bmesh.ops.smooth_laplacian_vert(bm, verts=pick, lambda_factor=factor, lambda_border=0.0,
                                        use_x=True, use_y=True, use_z=True, preserve_volume=True)
    bm.to_mesh(ob.data)
    bm.free()
    log(f'smooth {ob.name}: вершин {len(pick)}, проходов {iterations}')
    return len(pick)


def remesh(ob: bpy.types.Object, voxel: float = 0.1) -> None:
    """Пересборка вокселями: сливает касания и самопересечения после объединений в один замкнутый кусок.
    0,1 мм — мельче слоя; на фигурке 100 мм даёт ~1–3 млн граней (потом decimate)."""
    m = ob.modifiers.new('remesh', 'REMESH')
    m.mode, m.voxel_size, m.adaptivity = 'VOXEL', voxel, 0.0
    _apply(ob, m)
    log(f'remesh {ob.name} {voxel} мм: граней {len(ob.data.polygons)}')


def decimate(ob: bpy.types.Object, ratio: float) -> None:
    m = ob.modifiers.new('decimate', 'DECIMATE')
    m.ratio = ratio
    _apply(ob, m)
    log(f'decimate {ob.name} ×{ratio}: граней {len(ob.data.polygons)}')


# ---------- детали фигурок ----------

def eye(body: bpy.types.Object, centre, r: float, look=(0.0, -1.0, -0.2), lid: float = 0.35,
        lid_cut: float = 0.25, lid_tilt: float = 0.35, pupil_r: float | None = None,
        pupil_depth: float = 0.5) -> None:
    """Глаз мультяшной фигурки: яблоко-шар R, веко-колпачок (шар R+lid над наклонной плоскостью на высоте
    lid_cut·R, наклон вперёд-вниз lid_tilt рад) и зрачок-ямка pupil_depth в направлении взгляда look.
    lid=0 — без века, pupil_r=0 — без зрачка. Морда смотрит к −Y (Юлий v4: R 2,2, lid 0,35, ямка 0,5)."""
    c = Vector(centre)
    add(body, sphere('eye', r, c))
    if lid > 0:
        cap = sphere('lid', r + lid, c)
        top = box('lid_top', (3 * r, 3 * r, 2 * r), c + Vector((0, 0, lid_cut * r + r)), rot=(lid_tilt, 0, 0))
        boolean(cap, top, 'intersect')
        add(body, cap, allow_noop=True)       # веко может целиком уйти в лоб — это не ошибка
    pr = 0.36 * r if pupil_r is None else pupil_r
    if pr > 0:
        d = Vector(look).normalized()
        cut(body, sphere('pupil', pr, c + d * (r + pr - pupil_depth), seg=32))


def eyes(body: bpy.types.Object, mid, spread: float, r: float, look=(0.0, -1.0, -0.2),
         to_nose: float = 0.15, **kw) -> None:
    """Пара глаз: центры mid ± (spread, 0, 0); зрачки чуть к носу (to_nose) — взгляд «собран»."""
    m, lk = Vector(mid), Vector(look).normalized()
    for sx in (-1, 1):
        eye(body, m + Vector((sx * spread, 0, 0)), r, look=lk + Vector((-sx * to_nose, 0, 0)), **kw)


# ---------- снимок для проверки после шага ----------

def _setup_render(size: int) -> bpy.types.Object:
    sc = bpy.context.scene
    sc.render.engine = 'BLENDER_WORKBENCH'
    sh = sc.display.shading
    sh.light, sh.color_type, sh.single_color = 'MATCAP', 'SINGLE', CLAY
    sh.show_cavity, sh.cavity_type = True, 'BOTH'
    sh.cavity_ridge_factor, sh.cavity_valley_factor = 1.0, 1.5
    sh.show_object_outline = True
    sc.render.resolution_x = sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = 'PNG'
    if sc.world is None:
        sc.world = bpy.data.worlds.new('w')
    cam = sc.camera or bpy.data.objects.get('bk_cam')
    if cam is None:
        cam = bpy.data.objects.new('bk_cam', bpy.data.cameras.new('bk_cam'))
        sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = 'ORTHO'
    return cam


def _render_tile(cam, centre: Vector, span: float, elev: float, azim: float, path: str) -> np.ndarray:
    el, az = math.radians(elev), math.radians(azim)
    eye_dir = Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)))
    cam.location = centre + eye_dir * span * 3
    cam.rotation_euler = (-eye_dir).to_track_quat('-Z', 'Y').to_euler()
    cam.data.ortho_scale = span * 1.02
    cam.data.clip_end = span * 10
    sc = bpy.context.scene
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)[::-1, :, :3]


def snap(path: str, obs=None, azims=(-90, -45, 0, 90, 180), elev: float = 10, size: int = 512,
         box=None) -> str:
    """Лист видов (глина-matcap + затенение впадин) только этих объектов; box — камера на область крупно.
    Вызывать после каждого шага правки и смотреть Read'ом — главный рост качества (reference/vision.md, п. 6)."""
    path = os.path.abspath(path)
    sc = bpy.context.scene
    obs = list(obs) if obs else [o for o in sc.objects if o.type == 'MESH']
    pts = np.vstack([verts(o) for o in obs])
    if box is not None:
        pts = pts[in_box(pts, box)]
        if len(pts) == 0:
            raise KitError(f'в коробке {box} нет вершин')
    lo, hi = pts.min(0), pts.max(0)
    centre, span = Vector(((lo + hi) / 2).tolist()), float(np.linalg.norm(hi - lo))
    hidden = {o: o.hide_render for o in sc.objects}
    for o in sc.objects:
        o.hide_render = o.type == 'MESH' and o not in obs
    cam = _setup_render(size)
    tmp = tempfile.mkdtemp(prefix='bk_snap_')
    try:
        tiles = [_render_tile(cam, centre, span, elev, az, os.path.join(tmp, f'v{i}.png'))
                 for i, az in enumerate(azims)]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        for o, flag in hidden.items():
            o.hide_render = flag
    sheet = np.concatenate(tiles, axis=1)
    h, w = sheet.shape[:2]
    out = bpy.data.images.new('bk_sheet', w, h)
    rgba = np.concatenate([sheet[::-1], np.ones((h, w, 1), dtype=np.float32)], axis=2)
    out.pixels.foreach_set(rgba.ravel())
    out.filepath_raw, out.file_format = path, 'PNG'
    os.makedirs(os.path.dirname(path), exist_ok=True)
    out.save()
    bpy.data.images.remove(out)
    log(f'snap {path}: {w}×{h} px, видов {len(azims)}'
        + (' — больше 1568 px, Claude ужмёт' if max(w, h) > MAX_SIDE else ''))
    return path
