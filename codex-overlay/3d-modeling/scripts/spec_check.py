"""Метрология против задания: измеряет готовый STL и сравнивает с требованиями spec.json.

Зачем: «код выполнился и выглядит похоже» не значит «размеры те» (тихие ошибки).
Скрипт даёт по каждому требованию таблицу: номинал / факт / отклонение в мм / PASS-FAIL.
Визуальная сверка (compare_ref) этот отчёт не заменяет и не может его опровергнуть.

Запуск (нужны trimesh, numpy, scipy, manifold3d; постоянный Python figkit подходит):
    python spec_check.py spec.json [--before parts-before.json] [--json] [--out отчёт.json]

parts-before.json сопоставляет имена деталей из spec.json с исходными STL.
Пути здесь относительны к самому parts-before.json. Детали без записи берутся из spec.json.

spec.json (пути к STL - относительно папки spec.json; все размеры в мм):
{
  "parts": {"крышка": "STL/крышка.stl"},
  "default_tol": 0.2,
  "requirements": [
    {"id": "габарит", "type": "bbox", "part": "крышка", "size": [100, 60, 10], "tol": 0.3},
    {"id": "отверстие", "type": "hole", "part": "крышка", "axis": "z",
     "at": [30, 20], "d": 8.0, "tol": 0.2, "pos_tol": 0.5, "section": 5.0},
    {"id": "межцентровое", "type": "hole_distance", "part": "крышка", "axis": "z",
     "at": [[30, 20], [90, 20]], "distance": 60.0, "tol": 0.2},
    {"id": "стенка", "type": "wall_min", "part": "крышка", "min": 2.0, "samples": 400},
    {"id": "посадка", "type": "gap", "parts": ["штырь", "гнездо"], "min": 0.1, "max": 0.4},
    {"id": "цельность", "type": "components", "part": "крышка", "count": 1}
  ]
}

Типы требований:
  bbox          габариты детали по X,Y,Z; tol - число или [tx,ty,tz].
  hole          сквозное отверстие вдоль оси axis (x|y|z): диаметр d и центр at
                (2 координаты в плоскости, перпендикулярной оси: z->[x,y], y->[x,z], x->[y,z]).
                section - координата вдоль оси, где резать (по умолчанию середина габарита).
                pos_tol - допуск положения центра (по умолчанию = tol). search - радиус поиска, мм.
                Некруглое отверстие бракуется по form_error (макс. отклонение контура от окружности).
  hole_distance расстояние между центрами двух отверстий (at - список из двух точек).
  wall_min      минимальная стенка: лучи внутрь из sampled точек поверхности; min - нижняя граница.
                Выборочная проверка: тонкое место между лучами не гарантируется.
  gap           зазор между двумя деталями: min/max границы; пересечение тел (manifold) - FAIL.
                Зазор приближённый (по выборке поверхности), для точных посадок мерить сечение.
  components    число отдельных тел в файле (count).

Код возврата: 0 - все PASS, 1 - есть FAIL/ERROR, 2 - spec/файлы не прочитаны.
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

AXES = {"x": 0, "y": 1, "z": 2}
PLANE_AXES = {0: (1, 2), 1: (0, 2), 2: (0, 1)}  # координаты плоскости сечения для оси x,y,z


def load_mesh(path: Path) -> trimesh.Trimesh:
    mesh = trimesh.load(str(path), force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise ValueError(f"{path}: пустая или непрочитанная сетка")
    return mesh


def section_loops(mesh: trimesh.Trimesh, axis: int, coord: float) -> list[np.ndarray]:
    """Замкнутые контуры сечения плоскостью, перпендикулярной оси, в 2D-координатах плоскости."""
    normal = np.zeros(3)
    normal[axis] = 1.0
    origin = np.zeros(3)
    origin[axis] = coord
    segs = trimesh.intersections.mesh_plane(mesh, normal, origin)
    if len(segs) == 0:
        return []
    ids: dict[tuple, int] = {}
    verts: list[tuple] = []
    edges: list[tuple[int, int]] = []
    for a, b in segs:
        pair = []
        for p in (a, b):
            key = tuple(round(float(v), 4) for v in p)
            if key not in ids:
                ids[key] = len(verts)
                verts.append(key)
            pair.append(ids[key])
        if pair[0] != pair[1]:
            edges.append((pair[0], pair[1]))
    adj: dict[int, list[int]] = {}
    for i, j in edges:
        adj.setdefault(i, []).append(j)
        adj.setdefault(j, []).append(i)
    if any(len(v) != 2 for v in adj.values()):
        raise ValueError("сечение не замкнуто (дырявая сетка или касание в точке)")
    keep = PLANE_AXES[axis]
    used: set[int] = set()
    loops = []
    for start in adj:
        if start in used:
            continue
        loop = [start]
        used.add(start)
        prev, cur = None, start
        while True:
            nxt = [v for v in adj[cur] if v != prev]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            if cur == start:
                break
            if cur in used:
                break
            used.add(cur)
            loop.append(cur)
        if len(loop) >= 3:
            loops.append(np.array([[verts[i][k] for k in keep] for i in loop], float))
    return loops


def point_in_poly(pt: np.ndarray, poly: np.ndarray) -> bool:
    x, y = float(pt[0]), float(pt[1])
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xin:
                inside = not inside
    return inside


def fit_circle(pts: np.ndarray) -> tuple[float, float, float, float]:
    """Kasa: центр (cx, cy), радиус r, form_error - макс. отклонение контура от окружности."""
    x, y = pts[:, 0], pts[:, 1]
    A = np.column_stack([x, y, np.ones(len(x))])
    b = x * x + y * y
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy = sol[0] / 2.0, sol[1] / 2.0
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    form = float(np.max(np.abs(np.hypot(x - cx, y - cy) - r)))
    return float(cx), float(cy), r, form


def find_hole(mesh: trimesh.Trimesh, axis: int, at: list[float], section: float | None,
              search: float) -> dict:
    if section is None:
        section = float(mesh.bounds[:, axis].mean())
    loops = section_loops(mesh, axis, section)
    if not loops:
        raise ValueError(f"сечение на {section:.2f} пустое - деталь там нет")
    # вложенность: контур отверстия лежит внутри другого контура (нечётная глубина)
    depth = []
    for i, li in enumerate(loops):
        depth.append(sum(1 for j, lj in enumerate(loops)
                         if i != j and point_in_poly(li[0], lj)))
    target = np.asarray(at, float)
    best = None
    for i, loop in enumerate(loops):
        if depth[i] % 2 == 0:
            continue  # наружный контур, не отверстие
        centroid = loop.mean(axis=0)
        dist = float(np.hypot(*(centroid - target)))
        if dist <= search and (best is None or dist < best[0]):
            best = (dist, loop)
    if best is None:
        raise ValueError(f"сквозное отверстие около {list(at)} не найдено "
                         "(глухое, другое сечение или не сквозное вдоль оси)")
    cx, cy, r, form = fit_circle(best[1])
    return {"center": [round(cx, 3), round(cy, 3)], "d": round(2 * r, 3),
            "form_error": round(form, 3), "section": round(section, 3)}


def measure_wall_min(mesh: trimesh.Trimesh, samples: int, seed: int | None = None) -> dict:
    points, fidx = trimesh.sample.sample_surface(mesh, samples, seed=seed)
    normals = mesh.face_normals[fidx]
    eps = 1e-3
    origins = points - normals * eps
    loc, ray_idx, _ = mesh.ray.intersects_location(origins, -normals, multiple_hits=False)
    if len(loc) == 0:
        raise ValueError("лучи не нашли противоположную стенку (открытая поверхность?)")
    dist = np.linalg.norm(loc - origins[ray_idx], axis=1) + eps
    k = int(np.argmin(dist))
    return {"min": round(float(dist[k]), 3),
            "at": [round(float(v), 2) for v in points[ray_idx[k]]]}


def measure_gap(a: trimesh.Trimesh, b: trimesh.Trimesh, samples: int,
                seed: int | None = None) -> dict:
    from scipy.spatial import cKDTree
    pa, _ = trimesh.sample.sample_surface(a, samples, seed=seed)
    pb, _ = trimesh.sample.sample_surface(b, samples, seed=None if seed is None else seed + 1)
    dist, _ = cKDTree(pb).query(pa, k=1)
    out = {"gap": round(float(dist.min()), 3), "collision_mm3": None}
    try:
        import manifold3d as m3

        def man(m):
            solid = m3.Manifold(m3.Mesh(vert_properties=np.asarray(m.vertices, np.float32),
                                      tri_verts=np.asarray(m.faces, np.uint32)))
            if solid.status() != m3.Error.NoError:
                raise ValueError(str(solid.status()))
            return solid

        inter = man(a) ^ man(b)
        if inter.status() != m3.Error.NoError:
            raise ValueError(str(inter.status()))
        out["collision_mm3"] = round(float(inter.volume()), 3)
    except Exception as exc:  # оценка зазора остаётся доступна
        out["collision_note"] = f"manifold не принял сетку: {exc}"
    return out


def check_requirement(req: dict, meshes: dict[str, trimesh.Trimesh], default_tol: float,
                      seed: int | None = None) -> dict:
    rid = req.get("id", req.get("type", "?"))
    rtype = req.get("type", "")
    res = {"id": rid, "type": rtype, "verdict": "ERROR", "note": ""}
    try:
        if rtype == "bbox":
            mesh = meshes[req["part"]]
            nominal = np.asarray(req["size"], float)
            measured = mesh.extents
            tols = np.broadcast_to(np.asarray(req.get("tol", default_tol), float), (3,))
            dev = measured - nominal
            ok = bool(np.all(np.abs(dev) <= tols + 1e-9))
            res.update(nominal=[round(float(v), 3) for v in nominal],
                       measured=[round(float(v), 3) for v in measured],
                       deviation=[round(float(v), 3) for v in dev],
                       verdict="PASS" if ok else "FAIL")
        elif rtype in ("hole", "hole_distance"):
            mesh = meshes[req["part"]]
            tol = float(req.get("tol", default_tol))
            axis = AXES[req.get("axis", "z")]
            search = float(req.get("search", 5.0))
            if rtype == "hole":
                m = find_hole(mesh, axis, req["at"], req.get("section"), search)
                pos_tol = float(req.get("pos_tol", tol))
                dev_d = m["d"] - float(req["d"])
                dev_pos = float(np.hypot(m["center"][0] - req["at"][0],
                                         m["center"][1] - req["at"][1]))
                ok = abs(dev_d) <= tol + 1e-9 and dev_pos <= pos_tol + 1e-9 \
                    and m["form_error"] <= tol + 1e-9
                res.update(nominal={"d": req["d"], "at": req["at"]}, measured=m,
                           deviation={"d": round(dev_d, 3), "pos": round(dev_pos, 3)},
                           tol=tol, pos_tol=pos_tol, verdict="PASS" if ok else "FAIL")
                if m["form_error"] > tol + 1e-9:
                    res["note"] = "контур не круглый (form_error > tol)"
            else:
                m1 = find_hole(mesh, axis, req["at"][0], req.get("section"), search)
                m2 = find_hole(mesh, axis, req["at"][1], req.get("section"), search)
                dist = float(np.hypot(m1["center"][0] - m2["center"][0],
                                      m1["center"][1] - m2["center"][1]))
                dev = dist - float(req["distance"])
                res.update(nominal=req["distance"], measured=round(dist, 3),
                           deviation=round(dev, 3), tol=tol,
                           centers=[m1["center"], m2["center"]],
                           verdict="PASS" if abs(dev) <= tol + 1e-9 else "FAIL")
        elif rtype == "wall_min":
            mesh = meshes[req["part"]]
            m = measure_wall_min(mesh, int(req.get("samples", 400)), seed)
            ok = m["min"] >= float(req["min"]) - 1e-9
            res.update(nominal=req["min"], measured=m["min"], at=m["at"],
                       verdict="PASS" if ok else "FAIL",
                       note="выборка лучей; тонкое место между лучами не гарантируется")
        elif rtype == "gap":
            a, b = (meshes[p] for p in req["parts"])
            m = measure_gap(a, b, int(req.get("samples", 3000)), seed)
            lo = float(req.get("min", 0.0))
            hi = float(req.get("max", math.inf))
            collision = m["collision_mm3"] is not None and m["collision_mm3"] > 0.01
            ok = lo - 1e-9 <= m["gap"] <= hi + 1e-9 and not collision
            verdict = "PASS" if ok else "FAIL"
            if ok and m["collision_mm3"] is None:
                verdict = "ERROR"
            res.update(nominal=[lo, None if math.isinf(hi) else hi], measured=m["gap"],
                       collision_mm3=m["collision_mm3"], verdict=verdict)
            if collision:
                res["note"] = "тела пересекаются - посадка невозможна"
            if "collision_note" in m:
                res["note"] = (res["note"] + "; " if res["note"] else "") + m["collision_note"]
            res["note"] = (res["note"] + "; " if res["note"] else "") + "зазор по выборке поверхности"
        elif rtype == "components":
            mesh = meshes[req["part"]]
            n = int(mesh.body_count)
            res.update(nominal=req["count"], measured=n,
                       verdict="PASS" if n == int(req["count"]) else "FAIL")
        else:
            res["note"] = f"неизвестный тип требования: {rtype!r}"
    except KeyError as exc:
        res["note"] = f"нет детали или поля {exc}"
    except Exception as exc:
        res["note"] = str(exc)
    return res


def measurement_delta(before, after):
    """Subtract measured values, preserving structure and unknowns."""
    if before is None or after is None:
        return None
    if isinstance(after, list):
        return [measurement_delta(a, b) for a, b in zip(before, after, strict=True)]
    if isinstance(after, dict):
        return {key: measurement_delta(before.get(key), value) for key, value in after.items()}
    return round(after - before, 3)


def compare_requirement(before: dict, after: dict) -> dict:
    before_verdict, after_verdict = before["verdict"], after["verdict"]
    complete = "ERROR" not in (before_verdict, after_verdict)
    if after["type"] == "gap":
        complete = complete and all(r.get("collision_mm3") is not None for r in (before, after))
    if before_verdict == "PASS" and after_verdict != "PASS":
        status = "regression"
    elif not complete:
        status = "unmeasured"
    elif after_verdict == "FAIL":
        status = "still_failing"
    elif before_verdict == "FAIL":
        status = "improved"
    else:
        status = "within_tolerance"
    result = {"id": after["id"], "type": after["type"], "status": status,
              "measurements_complete": complete, "before": before, "after": after,
              "delta": measurement_delta(before.get("measured"), after.get("measured"))}
    if after["type"] == "gap":
        result["collision_delta_mm3"] = measurement_delta(
            before.get("collision_mm3"), after.get("collision_mm3"))
    return result


def run(spec_path: Path, before_path: Path | None = None) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    paths = {name: spec_path.parent / rel for name, rel in spec.get("parts", {}).items()}
    if before_path is not None and any(path.suffix.lower() != ".stl" for path in paths.values()):
        raise ValueError("для сравнения через --before все итоговые файлы в parts должны быть STL")
    meshes = {name: load_mesh(path) for name, path in paths.items()}
    default_tol = float(spec.get("default_tol", 0.2))
    requirements = spec.get("requirements", [])
    sample_seed = 0 if before_path is not None else None
    results = [check_requirement(r, meshes, default_tol, sample_seed) for r in requirements]
    n_fail = sum(1 for r in results if r["verdict"] == "FAIL")
    n_err = sum(1 for r in results if r["verdict"] == "ERROR")
    evidence = evidence_fields("MEASURED", Path(__file__), sha256(spec_path), ['Ray and surface sampling can miss local extrema.'])
    mesh_hashes = {name: sha256(path) for name, path in paths.items()}
    evidence["mesh_sha256"] = mesh_hashes
    report = {**evidence, "verdict": "PASS" if results and not n_fail and not n_err else "FAIL",
              "summary": {"total": len(results),
                          "pass": sum(1 for r in results if r["verdict"] == "PASS"),
                          "fail": n_fail, "error": n_err},
              "requirements": results}
    if before_path is None:
        return report

    prior_parts = json.loads(before_path.read_text(encoding="utf-8-sig"))
    if not isinstance(prior_parts, dict) or not prior_parts:
        raise ValueError("в файле --before нужен непустой словарь «имя детали → исходный STL»")
    unknown = prior_parts.keys() - paths.keys()
    if unknown:
        raise ValueError(f"в файле --before указаны неизвестные детали: {', '.join(sorted(unknown))}")
    previous_meshes = meshes.copy()
    previous_hashes = mesh_hashes.copy()
    for name, rel in prior_parts.items():
        if not isinstance(rel, str) or not rel.strip():
            raise ValueError(f"в файле --before для детали {name!r} нужен путь к STL")
        path = before_path.parent / rel
        if path.suffix.lower() != ".stl":
            raise ValueError(f"в файле --before для детали {name!r} нужен путь к STL")
        previous_meshes[name] = load_mesh(path)
        previous_hashes[name] = sha256(path)
    before_results = [check_requirement(r, previous_meshes, default_tol, sample_seed)
                      for r in requirements]
    changes = [compare_requirement(before, after)
               for before, after in zip(before_results, results, strict=True)]
    report["comparison"] = {
        "before_manifest_sha256": sha256(before_path),
        "before_mesh_sha256": previous_hashes,
        "sample_seed": sample_seed,
        "requirements": changes,
        "regressions": [r["id"] for r in changes if r["status"] == "regression"],
        "unmeasured": [r["id"] for r in changes if not r["measurements_complete"]],
    }
    return report


def print_table(report: dict) -> None:
    print(f"{'ID':<16} {'тип':<14} {'номинал':<22} {'факт':<22} {'вердикт'}")
    for r in report["requirements"]:
        nom = json.dumps(r.get("nominal", ""), ensure_ascii=False)
        mea = json.dumps(r.get("measured", ""), ensure_ascii=False)
        line = f"{r['id']:<16} {r['type']:<14} {nom:<22} {mea:<22} {r['verdict']}"
        if r.get("deviation") not in (None, ""):
            line += f"  откл: {json.dumps(r['deviation'], ensure_ascii=False)}"
        print(line)
        if r.get("note"):
            print(f"{'':<16} {r['note']}")
    s = report["summary"]
    print(f"ИТОГ: {report['verdict']} ({s['pass']}/{s['total']} PASS, "
          f"{s['fail']} FAIL, {s['error']} ERROR)")
    if "comparison" in report:
        labels = {
            "regression": "перестало проходить",
            "unmeasured": "неполный замер",
            "still_failing": "по-прежнему вне допуска",
            "improved": "теперь в допуске",
            "within_tolerance": "оба в допуске",
        }
        print("До и после правки")
        for r in report["comparison"]["requirements"]:
            before, after = r["before"], r["after"]
            before_value = json.dumps(before.get("measured"), ensure_ascii=False)
            after_value = json.dumps(after.get("measured"), ensure_ascii=False)
            delta = json.dumps(r["delta"], ensure_ascii=False)
            print(f"  {r['id']}: {before['verdict']} {before_value} → {after['verdict']} "
                  f"{after_value} (изменение {delta}, {labels[r['status']]})")
            if before.get("note"):
                print(f"    До: {before['note']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Метрология STL против spec.json")
    ap.add_argument("spec", type=Path)
    ap.add_argument("--before", type=Path, help="JSON с путями к STL до правки по именам деталей")
    ap.add_argument("--json", action="store_true", help="JSON вместо таблицы")
    ap.add_argument("--out", type=Path, help="сохранить JSON-отчёт")
    args = ap.parse_args(argv)
    try:
        report = run(args.spec, args.before)
    except Exception as exc:
        print(f"spec/файлы не прочитаны: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_table(report)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
