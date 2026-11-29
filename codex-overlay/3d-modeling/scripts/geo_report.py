"""Отчёт по геометрии модели для выбора настроек печати (не заменяет слайсер).

Зачем: поддержки, кайму и скорость выбирают по форме детали. «На глаз» даёт лишние
поддержки или оторванную деталь. Скрипт измеряет то, что видно по сетке, и пишет JSON,
который читает print_settings.py.

Запуск (нужны trimesh, numpy, scipy; постоянный Python figkit подходит):
    python geo_report.py модель.stl [--out геометрия.json] [--threshold 30] [--json]
    python geo_report.py модель.stl --orient [--write-rotated 1 повёрнутая.stl]

Что считает (всё в мм, модель лежит так, как лежит в файле):
  preflight     единицы, габарит, замкнутость, число тел, минимальная стенка, объём
  overhang      площадь нависаний (угол от горизонтали меньше threshold) ДОПОЛНИТЕЛЬНО
                к граням, лежащим на столе: они не нависание и не считаются
  regions       отдельные области нависаний: площадь, угол, высота, размах, есть ли
                под ними модель (model_below, тогда поддержка ставится на деталь)
  ceilings      плоские потолки и Похожие-на-мосты области (эвристика, решает слайсер)
  holes         вертикальные (по сечениям Z) и горизонтальные (по сечениям X и Y)
                круглые отверстия: диаметр, центр, примерная длина
  tall_thin     высокая тонкая деталь: по сечениям, не по габариту
  orientation   варианты положения (6 осей + большие плоские грани) с ранжированием

Границы: сечения и лучи - выборочная проверка; угол нависания - по нормалям граней
ступенями (на грубой сетке плавная поверхность выглядит «лесенкой»). Финальное слово
за просмотром слайса.

Код возврата: 0 - отчёт готов, 1 - preflight не пройден (ошибки в отчёте), 2 - файл.
"""
from __future__ import annotations

from efficiency import evidence_fields, sha256

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import ConvexHull

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spec_check import PLANE_AXES, fit_circle, load_mesh, measure_wall_min, section_loops  # noqa: E402

BED_MM = 256.0
BOTTOM_TOL = 0.2
TWO_LINES = 0.84
BRIDGE_MM = 10.0
ANGLE_GROUPS = ((15, "менее 15"), (30, "15-30"), (45, "30-45"), (60, "45-60"), (90.1, "60-90"))


def r(x: float, n: int = 2) -> float:
    return round(float(x), n)


def face_angles(mesh: trimesh.Trimesh) -> np.ndarray:
    """Угол грани от горизонтали, градусы: 0 - потолок, 90 - вертикаль, 180 - пол."""
    return np.degrees(np.arccos(np.clip(-mesh.face_normals[:, 2], -1.0, 1.0)))


def face_groups(mesh: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray]:
    theta = face_angles(mesh)
    zmin = float(mesh.bounds[0, 2])
    on_bed = (mesh.triangles_center[:, 2] <= zmin + BOTTOM_TOL) & (theta < 90)
    return theta, on_bed


def face_components(mesh: trimesh.Trimesh, mask: np.ndarray) -> list[np.ndarray]:
    """Связные области граней, попавших в mask."""
    adj = mesh.face_adjacency[mask[mesh.face_adjacency].all(axis=1)]
    n = int(mask.sum())
    remap = np.full(len(mask), -1, int)
    remap[mask] = np.arange(n)
    if len(adj):
        import scipy.sparse as sp
        from scipy.sparse.csgraph import connected_components
        a = remap[adj[:, 0]]
        b = remap[adj[:, 1]]
        graph = sp.coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n))
        _, labels = connected_components(graph, directed=False)
    else:
        labels = np.arange(n)
    out = [[] for _ in range(labels.max() + 1)] if n else []
    for local, face in zip(labels, np.flatnonzero(mask)):
        out[local].append(int(face))
    return [np.array(faces) for faces in out if faces]


def loop_area(loop: np.ndarray) -> float:
    x, y = loop[:, 0], loop[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)


def loop_perimeter(loop: np.ndarray) -> float:
    return float(np.linalg.norm(loop - np.roll(loop, -1, axis=0), axis=1).sum())


def loop_depth(loops: list[np.ndarray], i: int) -> int:
    from spec_check import point_in_poly
    return sum(1 for j, other in enumerate(loops)
               if j != i and point_in_poly(loops[i][0], other))


def preflight(mesh: trimesh.Trimesh, samples: int) -> dict:
    size = mesh.extents
    max_dim = float(size.max())
    issues: list[dict] = []

    def add(level: str, code: str, text: str) -> None:
        issues.append({"level": level, "code": code, "text": text})

    out = {"units_ok": 2.0 <= max_dim <= BED_MM, "bbox": [r(v) for v in size],
           "max_dim": r(max_dim), "watertight": bool(mesh.is_watertight),
           "winding_consistent": bool(mesh.is_winding_consistent),
           "positive_volume": bool(mesh.volume > 0),
           "shells": len(mesh.split(only_watertight=False)),
           "volume_cm3": r(abs(float(mesh.volume)) / 1000.0, 2),
           "fits_bed": bool(size[0] <= BED_MM and size[1] <= BED_MM and size[2] <= BED_MM),
           "min_wall": None, "issues": issues}
    if max_dim < 2.0:
        add("error", "units", "модель меньше 2 мм: похоже, файл не в миллиметрах")
    if max_dim > BED_MM:
        add("error", "bed", f"деталь {max_dim:.0f} мм не влезает на стол {BED_MM:.0f}x{BED_MM:.0f}")
    if not out["watertight"]:
        add("error", "watertight", "сетка не замкнута: слайсер чинит наугад, объем и сечения недостоверны")
    elif not out["winding_consistent"]:
        add("error", "winding", "направления граней несогласованы: исправить ориентацию сетки до слайсинга")
    elif not out["positive_volume"]:
        add("error", "orientation", "отрицательный объём: нормали граней смотрят внутрь, перевернуть сетку")
    if out["shells"] != 1:
        add("warning", "shells", f"в файле {out['shells']} отдельных тела: печать одним файлом, проверить расстояние")
    if out["volume_cm3"] <= 0:
        add("error", "volume", "нулевой объём")
    if samples > 0 and out["watertight"]:
        try:
            wall = measure_wall_min(mesh, samples)
            out["min_wall"] = wall
            if wall["min"] < TWO_LINES:
                add("warning", "thin_wall",
                    f"стенка {wall['min']:.2f} мм тоньше двух линий по 0.42: уточнить профиль и проверить траектории в предпросмотре")
        except ValueError as exc:
            add("info", "min_wall", f"стенку измерить не удалось: {exc}")
    return out


def overhang(mesh: trimesh.Trimesh, threshold: float) -> dict:
    theta, on_bed = face_groups(mesh)
    area = np.asarray(mesh.area_faces)
    down = (theta < 90) & ~on_bed
    over = down & (theta < threshold)
    total_free = float(area[~on_bed].sum())
    groups = {}
    lower = 0.0
    for limit, name in ANGLE_GROUPS:
        groups[name] = r(float(area[down & (theta >= lower) & (theta < limit)].sum()), 1)
        lower = limit
    return {
        "threshold_deg": threshold,
        "area_mm2": r(float(area[over].sum()), 1),
        "share": r(float(area[over].sum()) / total_free, 3) if total_free else 0.0,
        "bottom_excluded_mm2": r(float(area[on_bed].sum()), 1),
        "slope_30_45_mm2": r(float(area[down & (theta >= 30) & (theta < 45)].sum()), 1),
        "area_by_angle_mm2": groups,
    }


def anchored_ends(mesh: trimesh.Trimesh, pts: np.ndarray, center: np.ndarray, axis: np.ndarray,
                  length: float) -> int | None:
    """Сколько коротких концов области примыкают к материалу (2 - мост между опорами, 1 - консоль)."""
    try:
        axial = (pts - center) @ axis
        counted = 0
        for sign in (-1.0, 1.0):
            near = np.abs(axial - sign * length / 2) < max(length * 0.15, 0.5)
            base = pts[near] if near.any() else np.array([center + axis * sign * length / 2])
            side = base - center - np.outer((base - center) @ axis, axis)
            probes = center + axis * sign * (length / 2 + 0.6) + side[:12] * 0.6
            probes = probes + np.array([0.0, 0.0, 0.3])
            if float(mesh.contains(probes).mean()) >= 0.5:
                counted += 1
        return counted
    except Exception:
        return None


def region_info(mesh: trimesh.Trimesh, theta: np.ndarray, faces: np.ndarray) -> dict:
    area = np.asarray(mesh.area_faces)
    sub = mesh.submesh([faces], append=True)
    pts = np.asarray(sub.vertices)
    fa = area[faces]
    mean_theta = float((theta[faces] * fa).sum() / fa.sum())
    center = pts.mean(axis=0)
    _, vectors = np.linalg.eigh(np.cov((pts - center).T))
    axes = vectors[:, ::-1]
    proj = (pts - center) @ axes
    extents = proj.max(axis=0) - proj.min(axis=0)
    try:
        hull = pts[ConvexHull(pts).vertices]
        if len(hull) > 400:
            step = len(hull) // 400 + 1
            hull = hull[::step]
        span = float(np.linalg.norm(hull[:, None] - hull[None], axis=2).max())
    except Exception:
        span = float(np.linalg.norm(extents))
    normals = mesh.face_normals[faces]
    n_samples = min(40, max(5, len(faces)))
    samples, fidx = trimesh.sample.sample_surface(sub, n_samples)
    origins = samples + normals[fidx] * 1e-2
    try:
        loc, _, _ = mesh.ray.intersects_location(origins, np.tile([0.0, 0.0, -1.0], (len(origins), 1)),
                                                  multiple_hits=False)
        above_model = len(loc) / len(origins)
    except Exception:
        above_model = None
    lo = pts.min(axis=0)
    hi = pts.max(axis=0)
    length, width = float(extents[0]), float(extents[1])
    anchored = anchored_ends(mesh, pts, center, axes[:, 0], length)
    across = anchored_ends(mesh, pts, center, axes[:, 1], width)
    bridge_like = min(length, width) <= BRIDGE_MM and (anchored == 2 or across == 2)
    return {
        "area_mm2": r(float(fa.sum()), 1),
        "mean_angle_deg": r(mean_theta, 1),
        "z_range": [r(lo[2]), r(hi[2])],
        "bbox": [r(v) for v in (hi - lo)],
        "max_span_mm": r(span),
        "length_mm": r(length),
        "width_mm": r(width),
        "model_below": None if above_model is None else r(above_model, 2),
        "anchored_ends": anchored,
        "bridge_like": bool(bridge_like),
        "center": [r(v, 1) for v in center],
    }


def overhang_regions(mesh: trimesh.Trimesh, threshold: float, limit: int = 25) -> list[dict]:
    theta, on_bed = face_groups(mesh)
    mask = (theta < threshold) & ~on_bed
    out = []
    for faces in face_components(mesh, mask):
        info = region_info(mesh, theta, faces)
        info["small"] = info["area_mm2"] < 5.0
        out.append(info)
    out.sort(key=lambda d: -d["area_mm2"])
    return out[:limit]


def holes_axis(mesh: trimesh.Trimesh, axis: int, count: int) -> tuple[list[dict], str | None]:
    axis_name = "xyz"[axis]
    lo, hi = mesh.bounds[:, axis]
    pad = (hi - lo) * 0.02
    spacing = (hi - lo - 2 * pad) / max(count - 1, 1)
    found: dict[tuple, list] = {}
    error = None
    for coord in np.linspace(lo + pad, hi - pad, count):
        try:
            loops = section_loops(mesh, axis, float(coord))
        except Exception as exc:
            error = str(exc)
            continue
        depths = [loop_depth(loops, i) for i in range(len(loops))]
        for i, loop in enumerate(loops):
            if depths[i] % 2 == 0:
                continue
            a = loop_area(loop)
            per = loop_perimeter(loop)
            if a <= 1e-6 or per <= 0:
                continue
            circ = 4 * math.pi * a / (per * per)
            _, _, radius, _ = fit_circle(loop)
            d_eq = 2 * math.sqrt(a / math.pi)
            if max(d_eq, 2 * radius) < 1.0:
                continue
            centroid = np.zeros(3)
            centroid[list(PLANE_AXES[axis])] = loop.mean(axis=0)
            centroid[axis] = coord
            key = tuple(round(float(centroid[k]), 1) for k in PLANE_AXES[axis])
            found.setdefault(key, []).append(
                {"coord": float(coord), "d": float(d_eq), "circ": float(circ), "c": centroid})
    holes = []
    for items in found.values():
        items.sort(key=lambda it: it["coord"])
        ds = [it["d"] for it in items]
        circ = float(np.mean([it["circ"] for it in items]))
        c = np.mean([it["c"] for it in items], axis=0)
        circular = circ >= 0.8
        holes.append({
            "axis": axis_name,
            "shape": "round" if circular else "other",
            "d_min": r(min(ds)),
            "d_max": r(max(ds)),
            "sections": len(items),
            "center": [r(v, 1) for v in c],
            "z": r(c[2]) if axis == 2 else None,
            "length_est": r((len(items)) * spacing) if len(items) >= 2 else None,
            "circularity": r(circ),
            "part_extent_mm": r(float(hi - lo)),
        })
    holes.sort(key=lambda h: h["d_max"])
    return holes, error


def tall_thin(mesh: trimesh.Trimesh, levels: int = 24) -> dict:
    lo, hi = mesh.bounds[:, 2]
    best, at_z, width = 0.0, None, None
    for z in np.linspace(lo + 0.5, hi - 0.01, levels):
        if hi - z <= 0.5:
            continue
        try:
            loops = section_loops(mesh, 2, float(z))
        except Exception:
            continue
        if not loops:
            continue
        big = max(loops, key=loop_area)
        if loop_area(big) < 0.5:
            continue
        ext = big.max(axis=0) - big.min(axis=0)
        w = float(ext.min())
        if w <= 0:
            continue
        s = float(hi - z) / w
        if s > best:
            best, at_z, width = s, float(z), w
    return {"tall_thin": best > 3.0, "slenderness": r(best), "at_z": r(at_z) if at_z is not None else None,
            "width_mm": r(width) if width else None}


def planar_normals(mesh: trimesh.Trimesh, limit: int = 8) -> list[np.ndarray]:
    """Нормали больших плоских граней (кумулятивная площадь по направлению нормали)."""
    area = np.asarray(mesh.area_faces)
    key = np.round(mesh.face_normals, 2)
    uniq, inverse = np.unique(key, axis=0, return_inverse=True)
    total = float(area.sum())
    sums = np.zeros(len(uniq))
    np.add.at(sums, inverse, area)
    keep = np.argsort(-sums)
    out = []
    for idx in keep[:limit]:
        if sums[idx] / total < 0.02:
            break
        out.append(uniq[idx].astype(float))
    return out


def orientation_candidates(mesh: trimesh.Trimesh, threshold: float, top: int = 6) -> list[dict]:
    size = mesh.extents
    if float(size.max()) > BED_MM:
        return []
    axes = []
    for axis in range(3):
        for sign in (-1.0, 1.0):
            v = np.zeros(3)
            v[axis] = sign
            axes.append(v)
    seen = [tuple(np.round(v, 2)) for v in axes]
    for normal in planar_normals(mesh):
        key = tuple(np.round(normal, 2))
        if key not in seen:
            seen.append(key)
            axes.append(normal)
    out = []
    for normal in axes:
        transform = trimesh.geometry.align_vectors(normal, [0.0, 0.0, -1.0])
        moved = mesh.copy()
        moved.apply_transform(transform)
        moved.apply_translation([0.0, 0.0, -float(moved.bounds[0, 2])])
        theta, on_bed = face_groups(moved)
        area = np.asarray(moved.area_faces)
        free = float(area[~on_bed].sum())
        over = float(area[(theta < threshold) & ~on_bed].sum())
        ext = moved.extents
        out.append({
            "normal": [r(v) for v in normal],
            "fits_bed": bool(ext[0] <= BED_MM and ext[1] <= BED_MM and ext[2] <= BED_MM),
            "overhang_area_mm2": r(over, 1),
            "overhang_share": r(over / free, 3) if free else 0.0,
            "bottom_area_mm2": r(float(area[on_bed].sum()), 1),
            "size": [r(v) for v in ext],
            "rotation": [[r(v, 5) for v in row] for row in transform],
        })
    out.sort(key=lambda d: (not d["fits_bed"], d["overhang_share"], -d["bottom_area_mm2"]))
    for rank, cand in enumerate(out[:top], 1):
        cand["rank"] = rank
    return out[:top]


def build_report(mesh: trimesh.Trimesh, threshold: float, *, orient: bool, with_holes: bool,
                 samples: int) -> dict:
    pre = preflight(mesh, samples)
    theta, on_bed = face_groups(mesh)
    area = np.asarray(mesh.area_faces)
    regions = overhang_regions(mesh, threshold)
    report = {
        "units": "mm",
        "preflight": pre,
        "overhang": overhang(mesh, threshold),
        "overhang_regions": regions,
        "ceilings": [reg for reg in regions if reg["bridge_like"] or reg["mean_angle_deg"] < 10],
        "holes": {"vertical": [], "horizontal": [], "note": ""},
        "tall_thin": tall_thin(mesh),
        "flat": {"bottom_area_mm2": r(float(area[on_bed].sum()), 1),
                 "top_area_mm2": r(float(area[theta > 170].sum()), 1)},
    }
    if with_holes:
        report["holes"]["vertical"], err_z = holes_axis(mesh, 2, 10)
        along_x, err_x = holes_axis(mesh, 0, 8)
        along_y, err_y = holes_axis(mesh, 1, 8)
        report["holes"]["horizontal"] = sorted(along_x + along_y, key=lambda h: h["d_max"])[:30]
        report["holes"]["note"] = err_z or err_x or err_y or ""
    if orient:
        report["orientation"] = orientation_candidates(mesh, threshold)
    report["preflight"]["ok"] = not any(i["level"] == "error" for i in pre["issues"])
    return report


def write_rotated(mesh: trimesh.Trimesh, candidates: list[dict], rank: int, path: Path) -> None:
    cand = next((c for c in candidates if c["rank"] == rank), None)
    if cand is None:
        raise ValueError(f"варианта с номером {rank} нет (есть 1..{len(candidates)})")
    moved = mesh.copy()
    moved.apply_transform(np.array(cand["rotation"]))
    moved.apply_translation([0.0, 0.0, -float(moved.bounds[0, 2])])
    moved.export(str(path))
    print(f"сохранено: {path}")


def text_report(rep: dict) -> str:
    pre = rep["preflight"]
    over = rep["overhang"]
    lines = ["Геометрия (мм):", f"  габарит {pre['bbox']}  объём {pre['volume_cm3']} см3  "
             f"тел: {pre['shells']}  замкнута: {'да' if pre['watertight'] else 'НЕТ'}"]
    if pre.get("min_wall"):
        lines.append(f"  мин. стенка {pre['min_wall']['min']} мм у {pre['min_wall']['at']}")
    for issue in pre["issues"]:
        lines.append(f"  [{issue['level']}] {issue['code']}: {issue['text']}")
    lines.append(f"Нависания (угол < {over['threshold_deg']:.0f}°, грань на столе не считается): "
                 f"{over['area_mm2']} мм2 = {over['share'] * 100:.1f} % боковой и верхней поверхности")
    for name, val in over["area_by_angle_mm2"].items():
        lines.append(f"  {name}°: {val} мм2")
    tt = rep["tall_thin"]
    lines.append(f"Высокая тонкая: {'ДА' if tt['tall_thin'] else 'нет'} "
                 f"(высота/ширина {tt['slenderness']}, сечение у z={tt['at_z']})")
    lines.append(f"Области нависаний: {len(rep['overhang_regions'])}")
    for i, reg in enumerate(rep["overhang_regions"][:8], 1):
        lines.append(f"  {i}. {reg['area_mm2']} мм2, угол {reg['mean_angle_deg']}°, z {reg['z_range']}, "
                     f"размах {reg['max_span_mm']} мм, модель под ней: {reg['model_below']}"
                     + ("  (мелкая)" if reg["small"] else "")
                     + ("  (похожа на мост)" if reg["bridge_like"] else ""))
    holes = rep["holes"]
    if holes["vertical"] or holes["horizontal"]:
        def hlist(items):
            return "; ".join(f"{'круглое' if h['shape'] == 'round' else 'отв.'} "
                             f"{h['d_min']}-{h['d_max']} мм у {h['center']}" for h in items[:6]) or "нет"
        lines.append(f"Отверстия вдоль Z: {hlist(holes['vertical'])}")
        lines.append(f"Отверстия вдоль X/Y: {hlist(holes['horizontal'])}")
    if holes.get("note"):
        lines.append(f"  сечения: {holes['note']}")
    for cand in rep.get("orientation", []):
        lines.append(f"Положение {cand['rank']}: грань с нормалью {cand['normal']} вниз, "
                     f"нависание {cand['overhang_share'] * 100:.1f} %, размер {cand['size']}, "
                     f"{'влезает' if cand['fits_bed'] else 'НЕ влезает'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Отчёт по геометрии STL для выбора настроек печати")
    parser.add_argument("model", type=Path)
    parser.add_argument("--out", type=Path, help="сохранить JSON сюда")
    parser.add_argument("--json", action="store_true", help="печатать JSON вместо таблицы")
    parser.add_argument("--threshold", type=float, default=30.0, help="порог нависания из пресета, градусы")
    parser.add_argument("--no-holes", action="store_true", help="не искать отверстия (быстрее)")
    parser.add_argument("--orient", action="store_true", help="посчитать варианты положения")
    parser.add_argument("--write-rotated", nargs=2, metavar=("N", "STL"),
                        help="сохранить STL в варианте положения N")
    parser.add_argument("--samples", type=int, default=400, help="число лучей для мин. стенки")
    args = parser.parse_args(argv)
    try:
        mesh = load_mesh(args.model)
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 2
    want_rotate = args.write_rotated is not None
    try:
        report = build_report(mesh, args.threshold, orient=args.orient or want_rotate,
                              with_holes=not args.no_holes, samples=args.samples)
    except Exception as exc:
        print(f"ERROR: не удалось измерить сетку: {exc}")
        return 2
    report.update(evidence_fields("MEASURED", Path(__file__), sha256(args.model),
                                  ['Minimum wall uses ray samples. Overhangs, bridges and candidate orientations are estimates.']))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"JSON: {args.out}")
    if want_rotate:
        try:
            write_rotated(mesh, report["orientation"], int(args.write_rotated[0]), args.write_rotated[1])
        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}")
            return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else text_report(report))
    return 0 if report["preflight"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
