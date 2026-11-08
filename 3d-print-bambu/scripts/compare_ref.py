"""Сравнение модели с фото-референсом: лист «фото | модель | наложение» и замеры в цифрах.

Зачем: глазом по памяти фото переносится плохо (маска с трещинами, 04.11.2026: пять версий «не как на фото» —
пропорции, место и форма глаз, острые углы, расстояние от прорези до глаза). Скрипт:
  * ставит фото и модель рядом в одном масштабе по высоте, с сеткой по 10 % высоты;
  * печатает ширину силуэта на каждом уровне и разницу с фото;
  * накладывает контур модели (красный) и её вырезы (зелёный) прямо на фото (контур фото — синий),
    считает IoU силуэтов и, если вырезы на фото видны фоном, IoU каждого выреза;
  * сверяет контрольные точки (углы глаз, концы прорезей…) в миллиметрах;
  * даёт крупные куски наложения (--detail) — форма углов и зазоры видны без догадок.

Модель — STL (рисуется скриптом в ортопроекции, без перспективы и настроек камеры) или готовый снимок PNG.

Запуск:
  python compare_ref.py --ref фото.webp --ref-crop 105,45,480,495 --ref-mode dark \
      --stl STL/маска.stl --stl-view x,y --points tmp/points.json \
      --detail 0.05,0.30,0.55,0.58 --out tmp/cmp_front.png [--json]
  python compare_ref.py --ref фото.jpg --render tmp/front.png --label "модель" --out tmp/cmp.png

--ref-crop   x0,y0,x1,y1 — ОДИН вид предмета на фото (без подписей и стрелок размеров).
--stl-view   оси картинки «вправо,вверх» из x, y, z со знаком: x,z — вид спереди при Z вверх (по умолчанию),
             x,y — при Y вверх (маска: лицо смотрит в +Z), -y,z — вид сбоку слева, y,z — справа, x,-y — сверху.
--stl-turn   поворот модели вокруг вертикали картинки (градусы) или auto — подобрать по IoU: «вид сбоку» на
             карточке товара часто снят вполоборота, и чистый профиль с ним не сравнить.
--points     JSON {"имя": {"ref": [px, py], "model": [a, b]}}: ref — пиксели ИСХОДНОГО фото (до --ref-crop),
             model — мм модели по осям --stl-view (вправо, вверх). Пиксели читать на кусках ref_zoom.py.
--detail     x0,y0,x1,y1 в долях рамки силуэта на фото (0–1), можно повторять: увеличенный кусок наложения.
--ref-holes  искать вырезы на фото автоматически (если сквозь них виден фон);
--ref-trace  вырезы, обведённые вручную (JSON как у ref_zoom.py --trace), — если фон сквозь них не виден.
             Вырезы сравниваются с моделью: IoU и наибольшее расхождение контура в мм (острый угол виден).
Выравнивание: при ≥ 2 точках — подгонка «сдвиг + масштаб + поворот» по точкам (снимает наклон снимка и
неровную рамку, например пряжки ремня в силуэте); иначе по рамке силуэта.
Наложение: модель масштабируется под высоту силуэта фото, верх к верху, середина к середине — поэтому разница
в ширине и в положении деталей видна прямо. Совпадение по высоте предполагается (масштаб — по высоте).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

LEVELS = [i / 10 for i in range(1, 10)]
PANEL_H = 700
OVERLAY_H = 1400          # высота силуэта на наложении, px: тонкие детали (углы, прорези) видны
DETAIL_H = 420
MIN_HOLE = 0.0004         # вырез меньше этой доли площади силуэта — шум
BLUE, RED, GREEN, YELLOW = (0, 140, 255), (235, 40, 40), (0, 210, 0), (255, 220, 0)
TOL_WIDTH = 0.05          # |разница ширины| / высоту — заметно глазу
TOL_IOU = 0.95
TOL_POINT_MM = 2.0
TOL_HOLE_MM = 1.5         # контур выреза: скруглённый острый угол даёт 1,6–2 мм, верный — до 1,3 мм
TOL_HOLE_PCT = 1.0        # то же для снимка PNG без мм — % высоты
BRIGHT_OVER_BG = 60       # режим dark: пиксель светлее фона на столько — блик/рисунок на предмете
AXES = {"x": 0, "y": 1, "z": 2}


def _font(size: int):
    try:
        return ImageFont.truetype("arial.ttf", size)  # шрифт по умолчанию без кириллицы
    except OSError:
        return ImageFont.load_default()


# ---------- силуэты ----------
def object_mask(img: Image.Image, tol: float | None = None,
                mode: str = "auto", clean: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """(силуэт без дыр, силуэт с вырезами) предмета на ровном фоне.

    auto  — пиксели, далёкие от медианного цвета рамки кадра (рендер на ровном фоне), tol — по умолчанию 40;
    dark  — предмет темнее фона: яркость < tol (по умолчанию auto_level) — тёмная вещь на сером фото;
    light — предмет светлее фона: яркость > tol.
    В dark/light блики и рисунок «с другой стороны» от фона (серебро на чёрном) — тоже предмет.
    Тонкие линии (стрелки размеров) убираются размыканием, остаётся самая большая область. Силуэт без дыр
    заливается после широкого замыкания: блик или трещина, выходящие на край, не оставляют «канал» внутрь.
    Вырезы видны, только если сквозь них виден фон.
    clean (фото «в деле»: интерьер, тень на стене) — порог между предметом и тенью (auto_level), и тонкие полосы,
    уходящие за край кадра (щель дверей, провод, край стола), — не предмет.
    """
    from scipy import ndimage

    a = np.asarray(img.convert("RGB"), dtype=float)
    lum = a.mean(axis=2)
    bg = float(np.median(np.concatenate([lum[0], lum[-1], lum[:, 0], lum[:, -1]])))
    if mode == "dark":
        m = (lum < (tol if tol is not None else auto_level(lum, bg, -1, clean))) | (lum > bg + BRIGHT_OVER_BG)
    elif mode == "light":
        m = (lum > (tol if tol is not None else auto_level(lum, bg, +1, clean))) | (lum < bg - BRIGHT_OVER_BG)
    else:
        border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        m = np.linalg.norm(a - np.median(border, axis=0), axis=2) > (tol if tol is not None else 40.0)
    r = max(2, min(m.shape) // 150)
    if clean:
        m = drop_border_strips(m, 2 * r)
    m = ndimage.binary_opening(m, iterations=r)
    lab, n = ndimage.label(m)
    if n == 0:
        raise SystemExit("силуэт не найден — проверь --ref-crop / --tol / --ref-mode")
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    # вырезы — без широкого замыкания: оно скругляет острые углы выреза, а их и проверяем
    raw = ndimage.binary_closing(lab == (1 + int(np.argmax(sizes))), iterations=1)
    pad = 3 * r   # замыкание у края кадра иначе съедает силуэт
    wide = ndimage.binary_closing(np.pad(raw, pad), iterations=3 * r)[pad:-pad, pad:-pad]
    return ndimage.binary_fill_holes(wide | raw), raw


def drop_border_strips(m: np.ndarray, r: int) -> np.ndarray:
    """Убрать тонкие (уже 2r) полосы, касающиеся края кадра: щель, провод, край стола за предметом.

    Тонкие части самого предмета (лапы, крючок) края кадра не касаются, если кадр взят с полями.
    """
    from scipy import ndimage

    thin = m & ~ndimage.binary_opening(m, iterations=r)
    lab, n = ndimage.label(thin)
    if n == 0:
        return m
    edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    strips = np.isin(lab, edge[edge > 0])
    # «пенёк» полосы у самого предмета размыкание оставляет — срезаем на r; вмятину закроет замыкание
    return m & ~ndimage.binary_dilation(strips, iterations=r, mask=m)


def otsu(values: np.ndarray) -> float:
    """Порог Оцу по яркости 0–255."""
    h, _ = np.histogram(values, 256, (0, 256))
    p = h / max(1, h.sum())
    w, mu = np.cumsum(p), np.cumsum(p * np.arange(256))
    between = (mu[-1] * w - mu) ** 2 / (w * (1 - w) + 1e-12)
    return float(np.argmax(between))


def auto_level(lum: np.ndarray, bg: float, side: int, shadow: bool = False) -> float:
    """Порог dark/light: середина между типичной яркостью предмета и фоном.

    shadow — на фото тень предмета на фоне (вешалка на двери: предмет 15–50, тень 85–120, фон 190): пиксели
    по эту сторону середины ещё раз делятся по Оцу на «предмет» и «тень», порог — между ними.

    Оцу один отрезает освещённую фактуру тёмного предмета (маска: 63 — «каналы» до глаз), фиксированный
    отступ от фона захватывает тень на фоне. Середина «предмет … фон» держит и то, и другое.
    """
    v = lum[lum < bg + BRIGHT_OVER_BG] if side < 0 else lum[lum > bg - BRIGHT_OVER_BG]
    t = otsu(v)
    obj = v[v <= t] if side < 0 else v[v > t]   # Оцу: класс 0 — яркость ≤ t
    if not len(obj):
        return t
    level = (float(np.median(obj)) + bg) / 2
    if shadow:
        near = lum[lum < level] if side < 0 else lum[lum > level]
        if len(near):
            t2 = otsu(near)
            return t2 + 0.5 if side < 0 else t2   # Оцу: класс «предмет» — яркость ≤ t2 (dark)
    return level


def silhouette(img: Image.Image, tol: float | None = None, mode: str = "auto",
               clean: bool = False) -> np.ndarray:
    """Силуэт без дыр (вырезы глаз и т. п. закрыты — сравниваем контур)."""
    return object_mask(img, tol, mode, clean)[0]


def parse_view(view: str) -> list[tuple[int, float]]:
    """'x,z' / '-y,z' -> [(индекс оси, знак), (…)] для осей картинки «вправо», «вверх»."""
    out = []
    for part in view.lower().replace(" ", "").split(","):
        sign = -1.0 if part.startswith("-") else 1.0
        name = part.lstrip("+-")
        if name not in AXES:
            raise ValueError(f"--stl-view: ось «{part}» — нужны x, y, z со знаком, например x,z")
        out.append((AXES[name], sign))
    if len(out) != 2 or out[0][0] == out[1][0]:
        raise ValueError("--stl-view: нужны две разные оси «вправо,вверх», например x,z")
    return out


def stl_raster(path, view: str, height_px: int, turn: float = 0.0) -> tuple[np.ndarray, dict]:
    """Ортопроекция STL: маска с вырезами (True — материал) высотой height_px и перевод мм -> px.

    turn — поворот модели вокруг вертикали картинки, градусы (снимок «вполоборота»: вид сбоку на карточке
    часто показывает и лицевую сторону). path — путь или уже загруженная сетка trimesh.
    """
    import trimesh

    mesh = path if isinstance(path, trimesh.Trimesh) else trimesh.load(path, force="mesh")
    (ia, sa), (ib, sb) = parse_view(view)
    ic = 3 - ia - ib                                     # ось взгляда
    a = np.radians(turn)
    u = np.cos(a) * sa * mesh.vertices[:, ia] + np.sin(a) * mesh.vertices[:, ic]
    v = sb * mesh.vertices[:, ib]
    if float(v.max() - v.min()) < 1e-6:
        raise SystemExit(f"--stl-view {view}: у модели нет высоты по оси «вверх» — выбери другие оси")
    s = (height_px - 1) / float(v.max() - v.min())
    px, py = (u - u.min()) * s, (v.max() - v) * s
    img = Image.new("L", (int(np.ceil(px.max())) + 1, int(np.ceil(py.max())) + 1), 0)
    d = ImageDraw.Draw(img)
    for tri in np.stack([px[mesh.faces], py[mesh.faces]], -1).tolist():
        d.polygon([tuple(p) for p in tri], fill=255)
    tf = {"scale": s, "umin": float(u.min()), "vmax": float(v.max()), "turn": turn,
          "size_mm": [round(float(u.max() - u.min()), 2), round(float(v.max() - v.min()), 2)]}
    return np.asarray(img) > 127, tf


def find_turn(path, view: str, ref_fill: np.ndarray, height: int = 300) -> tuple[float, float]:
    """Ракурс снимка: поворот модели вокруг вертикали с наибольшим IoU силуэтов (шаг 5°, затем 1°)."""
    import trimesh
    from scipy import ndimage

    mesh = trimesh.load(path, force="mesh")
    rb = bbox(ref_fill)
    k = height / (rb[3] - rb[1])
    small = np.asarray(Image.fromarray(ref_fill.astype(np.uint8) * 255).resize(
        (max(1, round(ref_fill.shape[1] * k)), max(1, round(ref_fill.shape[0] * k))), Image.NEAREST)) > 127

    def score(t: float) -> float:
        fill = ndimage.binary_fill_holes(stl_raster(mesh, view, height, t)[0])
        return iou(small, place(fill, bbox_sim(bbox(fill), bbox(small)), small.shape))

    coarse = max(range(-90, 91, 5), key=score)
    best = max(range(coarse - 4, coarse + 5), key=score)
    return float(best), score(best)


def bbox(m: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(m)
    if len(xs) == 0:
        raise SystemExit("силуэт не найден — проверь --ref-crop / --tol")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def profile(m: np.ndarray) -> dict:
    x0, y0, x1, y1 = bbox(m)
    h, w = y1 - y0, x1 - x0
    widths, centers = [], []
    for f in LEVELS:
        xs = np.nonzero(m[y0 + int(f * (h - 1))])[0]
        widths.append(round((xs.max() - xs.min() + 1) / h, 3) if len(xs) else 0.0)
        centers.append(round(((xs.max() + xs.min()) / 2 - x0) / w, 3) if len(xs) else 0.0)
    return {"aspect_w_h": round(w / h, 3), "width_at_level": widths, "center_at_level": centers,
            "bbox": [x0, y0, x1, y1]}


def holes(filled: np.ndarray, raw: np.ndarray) -> list[np.ndarray]:
    """Вырезы внутри силуэта (крупнее шума), слева направо."""
    from scipy import ndimage

    h = ndimage.binary_opening(filled & ~raw, iterations=1)
    lab, n = ndimage.label(h)
    out = [lab == i for i in range(1, n + 1) if (lab == i).sum() > MIN_HOLE * filled.sum()]
    return sorted(out, key=lambda m: np.nonzero(m)[1].mean())


def hole_info(m: np.ndarray, sil_box) -> dict:
    """Вырез в долях силуэта: середина (x от центра, y от верха), ширина, высота."""
    x0, y0, x1, y1 = sil_box
    w, h = x1 - x0, y1 - y0
    hx0, hy0, hx1, hy1 = bbox(m)
    return {"center": [round(((hx0 + hx1) / 2 - (x0 + x1) / 2) / w, 3), round(((hy0 + hy1) / 2 - y0) / h, 3)],
            "size": [round((hx1 - hx0) / w, 3), round((hy1 - hy0) / h, 3)]}


def contour_gap(a: np.ndarray, b: np.ndarray) -> float:
    """Наибольшее расстояние между контурами двух вырезов, px (Хаусдорф).

    Площадь (IoU) почти не чувствует острый угол, срезанный скруглением, — расстояние от кончика на фото
    до контура модели чувствует сразу.
    """
    from scipy import ndimage

    ea, eb = outline(a), outline(b)
    if not ea.any() or not eb.any():
        return float("inf")
    da, db = ndimage.distance_transform_edt(~ea), ndimage.distance_transform_edt(~eb)
    return float(max(db[ea].max(), da[eb].max()))


def iou(a: np.ndarray, b: np.ndarray) -> float:
    u = (a | b).sum()
    return round(float((a & b).sum() / u), 3) if u else 0.0


def outline(m: np.ndarray, width: int = 1) -> np.ndarray:
    from scipy import ndimage

    return m & ~ndimage.binary_erosion(m, iterations=width)


# ---------- панели ----------
def panel(img: Image.Image, m: np.ndarray, title: str) -> Image.Image:
    x0, y0, x1, y1 = bbox(m)
    pad = int(0.04 * (y1 - y0))
    box = (max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad))
    crop = img.convert("RGB").crop(box)
    k = PANEL_H / crop.height
    crop = crop.resize((max(1, int(crop.width * k)), PANEL_H))
    edge = Image.fromarray((m[box[1]:box[3], box[0]:box[2]] * 255).astype(np.uint8)).resize(crop.size)
    arr = np.asarray(crop).copy()
    arr[outline(np.asarray(edge) > 127, 2)] = RED
    out = Image.fromarray(arr)
    d = ImageDraw.Draw(out)
    top, bot = (y0 - box[1]) * k, (y1 - box[1]) * k
    for f in [0.0, *LEVELS, 1.0]:
        y = top + f * (bot - top)
        d.line([(0, y), (out.width, y)], fill=BLUE, width=1)
        d.text((3, y - 12), f"{int(f * 100)}%", fill=(0, 90, 200))
    cx = ((x0 + x1) / 2 - box[0]) * k
    d.line([(cx, 0), (cx, out.height)], fill=BLUE, width=1)
    d.text((8, 8), title, fill=(0, 0, 0), font=_font(22))
    return out


def bbox_sim(m_box, r_box) -> tuple[float, np.ndarray, np.ndarray]:
    """Выравнивание по рамке: масштаб по высоте силуэта, верх к верху, середина к середине."""
    k = (r_box[3] - r_box[1]) / (m_box[3] - m_box[1])
    t = np.array([(r_box[0] + r_box[2]) / 2 - (m_box[0] + m_box[2]) / 2 * k, r_box[1] - m_box[1] * k])
    return k, np.eye(2), t


def apply_sim(sim, pts) -> np.ndarray:
    """Точки модели (px растра) -> px наложения: s·R·p + t."""
    s, rot, t = sim
    return s * np.asarray(pts, float) @ rot.T + t


def place(model: np.ndarray, sim, shape) -> np.ndarray:
    """Маска модели в кадре фото по преобразованию sim (масштаб, поворот, сдвиг)."""
    s, rot, t = sim
    inv = rot.T / s                       # p_модели = inv · (p_фото − t)
    c = -inv @ t
    img = Image.fromarray(model.astype(np.uint8) * 255)
    out = img.transform((shape[1], shape[0]), Image.AFFINE,
                        (inv[0, 0], inv[0, 1], c[0], inv[1, 0], inv[1, 1], c[1]), Image.NEAREST)
    return np.asarray(out) > 127


def draw_overlay(photo: Image.Image, ref_fill, mod_fill, mod_holes, ref_holes, pts) -> Image.Image:
    """Фото притушено; синий — контур фото и его вырезы, красный — контур модели, зелёный — вырезы модели."""
    arr = (np.asarray(photo.convert("RGB"), dtype=float) * 0.55 + 60).astype(np.uint8)
    w = max(2, ref_fill.shape[0] // 500)
    for m in ref_holes:
        arr[outline(m, w)] = BLUE
    arr[outline(ref_fill, w)] = BLUE
    arr[outline(mod_fill, w)] = RED
    for m in mod_holes:
        arr[outline(m, w)] = GREEN
    out = Image.fromarray(arr)
    d = ImageDraw.Draw(out)
    r, font = 4 * w, _font(10 * w)
    for i, (pr, pm) in enumerate(pts, 1):
        d.line([pr, pm], fill=YELLOW, width=w)
        d.ellipse([pr[0] - r, pr[1] - r, pr[0] + r, pr[1] + r], outline=BLUE, width=w)
        d.line([(pm[0] - r, pm[1] - r), (pm[0] + r, pm[1] + r)], fill=RED, width=w)
        d.line([(pm[0] - r, pm[1] + r), (pm[0] + r, pm[1] - r)], fill=RED, width=w)
        d.text((pr[0] + r + 2, pr[1] - r - 2), str(i), fill=YELLOW, font=font)
    return out


def details(over: Image.Image, r_box, boxes: list[str]) -> list[Image.Image]:
    """Крупные куски наложения; рамка — в долях рамки силуэта фото."""
    x0, y0, x1, y1 = r_box
    out = []
    for i, s in enumerate(boxes, 1):
        f = [float(v) for v in s.split(",")]
        box = (int(x0 + f[0] * (x1 - x0)), int(y0 + f[1] * (y1 - y0)),
               int(x0 + f[2] * (x1 - x0)), int(y0 + f[3] * (y1 - y0)))
        c = over.crop(box)
        k = DETAIL_H / max(1, c.height)
        c = c.resize((max(1, int(c.width * k)), DETAIL_H), Image.LANCZOS)
        ImageDraw.Draw(c).text((6, 4), f"кусок {i}: {s}", fill=YELLOW, font=_font(18))
        out.append(c)
    return out


# ---------- сборка ----------
def read_points(path: Path | None, crop_xy, s_ref: float, tf: dict) -> list[dict]:
    """Контрольные точки: фото (px наложения) и модель (px растра модели)."""
    if not path:
        return []
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for name, p in data.items():
        if not (isinstance(p, dict) and len(p.get("ref", [])) == 2 and len(p.get("model", [])) == 2):
            raise SystemExit(f'--points: у точки «{name}» нужны "ref": [px, py] и "model": [мм, мм]')
    return [{"name": name,
             "ref_px": np.array([(p["ref"][0] - crop_xy[0]) * s_ref, (p["ref"][1] - crop_xy[1]) * s_ref]),
             "model_px": np.array([(p["model"][0] - tf["umin"]) * tf["scale"],
                                   (tf["vmax"] - p["model"][1]) * tf["scale"]])}
            for name, p in data.items()]


def umeyama(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """dst ≈ s·R·src + t (подобие без отражения, 2D, наименьшие квадраты)."""
    sc, dc = src - src.mean(0), dst - dst.mean(0)
    u, sv, vt = np.linalg.svd(dc.T @ sc / len(src))
    d = np.sign(np.linalg.det(u @ vt)) or 1.0
    rot = u @ np.diag([1, d]) @ vt
    s = (sv * [1, d]).sum() / max((sc ** 2).sum() / len(src), 1e-12)
    return float(s), rot, dst.mean(0) - s * src.mean(0) @ rot.T


def similarity_fit(model: np.ndarray, photo: np.ndarray) -> dict:
    """Подгонка photo ≈ s·R·model + t по точкам (Y вверх). Остаток — ошибка формы, а не съёмки.

    Сдвиг и поворот снимают наклон фото и неровную рамку (пряжки ремня в силуэте), масштаб — неточную
    подпись размера. Остаток — в мм модели.
    """
    s, rot, t = umeyama(model, photo)
    return {"scale": round(s, 3), "rotation_deg": round(float(np.degrees(np.arctan2(rot[1, 0], rot[0, 0]))), 1),
            "residual": (photo - (s * model @ rot.T + t)) / s}


def align(pts: list[dict], bbox_s) -> tuple[tuple, dict]:
    """Преобразование модель -> фото: по точкам (≥ 2), иначе по рамке силуэта."""
    if len(pts) < 2:
        return bbox_s, {"by": "рамке силуэта"}
    sim = umeyama(np.array([p["model_px"] for p in pts]), np.array([p["ref_px"] for p in pts]))
    rot = sim[1]
    return sim, {"by": f"{len(pts)} точкам",
                 # px — Y вниз: угол со знаком минус = поворот снимка против часовой стрелки
                 "rotation_deg": round(-float(np.degrees(np.arctan2(rot[1, 0], rot[0, 0]))), 1),
                 "scale_vs_height": round(sim[0] / bbox_s[0], 3)}


def ref_tol(a) -> float | None:
    """Порог для фото: --ref-tol; иначе в auto — --tol, в dark/light — от яркости фона."""
    if a.ref_tol is not None:
        return a.ref_tol
    return a.tol if a.ref_mode == "auto" else None


def traced(path: Path | None, crop_xy, s_ref: float, shape) -> list[np.ndarray]:
    """Вырезы, обведённые по фото вручную (JSON {"имя": [[px, py], …]} в пикселях исходного фото, как у
    ref_zoom.py --trace): нужны, когда сквозь вырез фон не виден (глаза маски — тёмная сетка)."""
    if not path:
        return []
    out = []
    for poly in json.loads(Path(path).read_text(encoding="utf-8")).values():
        img = Image.new("L", (shape[1], shape[0]), 0)
        ImageDraw.Draw(img).polygon([((x - crop_xy[0]) * s_ref, (y - crop_xy[1]) * s_ref) for x, y in poly],
                                    fill=255)
        out.append(np.asarray(img) > 127)
    return out


def compare_overlay(ref_img, crop_xy, a, model_raw, tf=None) -> tuple[Image.Image, dict, list]:
    """Наложение модели на фото в крупном масштабе; вернуть картинку, отчёт и куски."""
    from scipy import ndimage

    rf, _ = object_mask(ref_img, ref_tol(a), a.ref_mode, a.ref_clean)
    s_ref = OVERLAY_H / (bbox(rf)[3] - bbox(rf)[1])
    big = ref_img.convert("RGB").resize((round(ref_img.width * s_ref), round(ref_img.height * s_ref)),
                                        Image.LANCZOS)
    r_fill, r_raw = object_mask(big, ref_tol(a), a.ref_mode, a.ref_clean)
    r_box = bbox(r_fill)
    m_fill = ndimage.binary_fill_holes(model_raw)
    pts = read_points(a.points, crop_xy, s_ref, tf) if tf else []
    sim, how = align(pts, bbox_sim(bbox(m_fill), r_box))
    on_fill, on_raw = place(m_fill, sim, r_fill.shape), place(model_raw, sim, r_fill.shape)
    m_holes = holes(on_fill, on_raw)
    r_holes = (holes(r_fill, r_raw) if a.ref_holes else []) + traced(a.ref_trace, crop_xy, s_ref, r_fill.shape)
    rep = {"aligned_by": how, "iou": iou(r_fill, on_fill),
           "model_holes": [hole_info(h, r_box) for h in m_holes],
           "photo_holes": [hole_info(h, r_box) for h in r_holes]}
    px_per_mm = sim[0] * tf["scale"] if tf else 1.0
    if r_holes:
        best = [max(m_holes, key=lambda g: iou(h, g)) if m_holes else None for h in r_holes]
        rep["hole_iou"] = [round(iou(h, g), 3) if g is not None else 0.0 for h, g in zip(r_holes, best)]
        unit = px_per_mm if tf else (r_box[3] - r_box[1]) / 100      # мм или % высоты
        rep["hole_gap"] = [round(contour_gap(h, g) / unit, 1) if g is not None else None
                           for h, g in zip(r_holes, best)]
        rep["hole_gap_unit"] = "мм" if tf else "% высоты"
    for p in pts:
        p["pred_px"] = apply_sim(sim, p["model_px"][None])[0]
        dx, dy = (p["ref_px"] - p["pred_px"]) / px_per_mm
        p["photo_minus_model_mm"] = [round(float(dx), 1), round(float(-dy), 1)]
        p["dist_mm"] = round(float(np.hypot(dx, dy)), 1)
    if pts:
        rep["points"] = [{k: v for k, v in p.items() if not k.endswith("_px")} for p in pts]
    over = draw_overlay(big, r_fill, on_fill, m_holes, r_holes,
                        [(tuple(p["ref_px"]), tuple(p["pred_px"])) for p in pts])
    return over, rep, details(over, r_box, a.detail)


def build_sheet(panels: list[Image.Image], extra: list[Image.Image], out: Path) -> None:
    row1 = sum(p.width for p in panels) + 10 * (len(panels) + 1)
    row2 = sum(p.width for p in extra) + 10 * (len(extra) + 1) if extra else 0
    H = PANEL_H + 20 + (DETAIL_H + 10 if extra else 0)
    sheet = Image.new("RGB", (max(row1, row2), H), (255, 255, 255))
    x = 10
    for p in panels:
        sheet.paste(p, (x, 10))
        x += p.width + 10
    x = 10
    for p in extra:
        sheet.paste(p, (x, PANEL_H + 20))
        x += p.width + 10
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)


def problems(name: str, r: dict) -> list[str]:
    """Что править: расхождения сверх порогов (пустой список — модель совпадает с фото)."""
    out = [f"{name}: ширина на {int(f * 100)} % высоты {d:+.2f}"
           for f, d in zip(LEVELS, r.get("diff_width", [])) if abs(d) > TOL_WIDTH]
    ov = r.get("overlay") or {}
    if ov and ov["iou"] < TOL_IOU:
        out.append(f"{name}: IoU силуэтов {ov['iou']:.3f} < {TOL_IOU}")
    tol_hole = TOL_HOLE_MM if ov.get("hole_gap_unit") == "мм" else TOL_HOLE_PCT
    for i, g in enumerate(ov.get("hole_gap", []), 1):
        if g is None or g > tol_hole:
            out.append(f"{name}: вырез фото {i} — " + ("нет выреза в модели" if g is None else
                       f"контур расходится на {g:.1f} {ov['hole_gap_unit']}"))
    pts = ov.get("points", [])
    if len(pts) >= 3:
        out += [f"{name}: точка «{p['name']}» на {p['dist_mm']:.1f} мм от фото"
                for p in pts if p["dist_mm"] > TOL_POINT_MM]
    return out


def mirror_pairs(hs: list[dict]) -> list[tuple[int, int, float]]:
    """Пары вырезов фото, зеркальных относительно середины (глаза), с разницей ширины больше 8 %."""
    out = []
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            (xi, yi), (xj, yj) = hs[i]["center"], hs[j]["center"]
            if abs(xi + xj) < 0.06 and abs(yi - yj) < 0.04 and min(abs(xi), abs(xj)) > 0.05:
                wi, wj = hs[i]["size"][0], hs[j]["size"][0]
                d = abs(wi - wj) / ((wi + wj) / 2)
                if d > 0.08:
                    out.append((i + 1, j + 1, d))
    return out


def print_report(report: dict, out: Path) -> None:
    print(f"лист: {out}")
    print("уровень (% высоты сверху):", " ".join(f"{int(f*100):>5}" for f in LEVELS))
    todo = []
    for name, r in report.items():
        print(f"{name[:22]:22s} ш/в={r['aspect_w_h']:.2f}  ширина/высоту:",
              " ".join(f"{v:5.2f}" for v in r["width_at_level"]))
        if "diff_width" in r:
            print(f"{'  разница с фото':22s}            ", " ".join(f"{v:+5.2f}" for v in r["diff_width"]))
        if "size_mm" in r:
            print(f"  габарит модели в проекции: {r['size_mm'][0]} × {r['size_mm'][1]} мм"
                  + (f" (повёрнута на {r['turn']:+.0f}°)" if r.get("turn") else ""))
        todo += r.get("problems", [])
        ov = r.get("overlay")
        if not ov:
            continue
        how = ov["aligned_by"]
        line = f"  наложение по {how['by']}: IoU силуэтов {ov['iou']:.3f}"
        if "rotation_deg" in how:
            line += (f"; поворот снимка {how['rotation_deg']:+.1f}°, масштаб по точкам / по высоте "
                     f"{how['scale_vs_height']:.3f} (≠ 1 — в силуэт фото попало лишнее или высота другая)")
        print(line)
        for tag, key in (("модели", "model_holes"), ("фото", "photo_holes")):
            for i, h in enumerate(ov[key], 1):
                print(f"  вырез {tag} {i}: середина x{h['center'][0]:+.3f} y{h['center'][1]:.3f}, "
                      f"размер {h['size'][0]:.3f} × {h['size'][1]:.3f} (доли силуэта)")
        for i, j, d in mirror_pairs(ov["photo_holes"]):
            print(f"  фото несимметрично: вырезы {i} и {j} (зеркальная пара) различаются по ширине на {d:.0%} — "
                  "снимок под углом; симметричную модель строить по среднему, остаток ≈ половина разницы")
        if "hole_iou" in ov:
            print("  вырезы фото ↔ модели: IoU", ", ".join(f"{v:.2f}" for v in ov["hole_iou"]),
                  f"; наибольшее расхождение контура, {ov['hole_gap_unit']}:",
                  ", ".join("нет пары" if v is None else f"{v:.1f}" for v in ov["hole_gap"]))
        pts = ov.get("points", [])
        if len(pts) == 2:
            print("  2 точки — только выравнивание (остаток всегда 0); для проверки формы нужно ≥ 3")
        for i, p in enumerate(pts, 1):
            dx, dy = p["photo_minus_model_mm"]
            print(f"  точка {i} «{p['name']}»: фото − модель = {dx:+.1f} мм вправо, {dy:+.1f} мм вверх "
                  f"(|{p['dist_mm']:.1f}| мм)")
    if todo:
        print("ИТОГ — ПРАВИТЬ:")
        for t in todo:
            print("  -", t)
    else:
        print(f"ИТОГ: в пределах порогов (ширина ±{TOL_WIDTH}, IoU ≥ {TOL_IOU}, вырезы ≤ {TOL_HOLE_MM} мм, "
              f"точки ≤ {TOL_POINT_MM} мм). Лист всё равно посмотреть: пороги не видят рельеф и цвет.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="фото | модель | наложение: один масштаб, замеры")
    ap.add_argument("--ref", required=True, type=Path)
    ap.add_argument("--ref-crop", help="x0,y0,x1,y1 — один вид предмета на фото")
    ap.add_argument("--render", type=Path, action="append", default=[], help="снимок модели PNG")
    ap.add_argument("--label", action="append", default=[])
    ap.add_argument("--stl", type=Path, help="модель STL: рисуется скриптом в ортопроекции")
    ap.add_argument("--stl-view", default="x,z", help="оси картинки «вправо,вверх», напр. x,z / x,y / -y,z")
    ap.add_argument("--stl-turn", help="поворот модели вокруг вертикали, градусы, или auto — подобрать ракурс снимка")
    ap.add_argument("--points", type=Path, help='JSON {"имя": {"ref": [px, py], "model": [мм, мм]}}')
    ap.add_argument("--detail", action="append", default=[], help="x0,y0,x1,y1 в долях силуэта фото")
    ap.add_argument("--tol", type=float, default=40.0, help="порог для рендера: отличие от фона (0–441)")
    ap.add_argument("--ref-mode", choices=["auto", "dark", "light"], default="auto",
                    help="как выделять предмет на фото: dark — тёмный на светлом фоне")
    ap.add_argument("--ref-tol", type=float, help="порог для фото (яркость 0–255 в dark/light)")
    ap.add_argument("--ref-clean", action="store_true",
                    help="фото «в деле»: тень на стене и тонкие полосы за край кадра (щель, провод) — не предмет")
    ap.add_argument("--ref-holes", action="store_true",
                    help="искать вырезы на фото (только если сквозь них виден фон)")
    ap.add_argument("--ref-trace", type=Path,
                    help='вырезы, обведённые по фото: JSON {"имя": [[px, py], …]} (как ref_zoom.py --trace)')
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1251
    if not a.render and not a.stl:
        ap.error("нужна модель: --stl или --render")
    if a.points and not a.stl:
        ap.error("--points работает только с --stl (точки модели в мм)")
    if a.points and a.stl_turn not in (None, "0"):
        ap.error("--points — только без --stl-turn (точки модели заданы в плоскости вида)")
    if a.stl_turn not in (None, "auto"):
        try:
            float(a.stl_turn)
        except ValueError:
            ap.error("--stl-turn: число градусов или auto")
    try:
        parse_view(a.stl_view)
    except ValueError as e:
        ap.error(str(e))
    for d in a.detail:
        f = d.split(",")
        try:
            ok = len(f) == 4 and float(f[0]) < float(f[2]) and float(f[1]) < float(f[3])
        except ValueError:
            ok = False
        if not ok:
            ap.error(f"--detail {d}: нужно x0,y0,x1,y1 в долях силуэта (0–1), x0 < x1, y0 < y1")

    ref = Image.open(a.ref).convert("RGB")
    crop_xy = (0, 0)
    if a.ref_crop:
        box = tuple(int(v) for v in a.ref_crop.split(","))
        ref, crop_xy = ref.crop(box), box[:2]
    ref_fill = silhouette(ref, ref_tol(a), a.ref_mode, a.ref_clean)
    report = {"фото": profile(ref_fill)}
    panels, extra = [panel(ref, ref_fill, "фото")], []

    models = []  # (имя, маска с вырезами, картинка для панели, перевод мм->px или None)
    if a.stl:
        turn = 0.0
        if a.stl_turn == "auto":
            turn, best = find_turn(a.stl, a.stl_view, ref_fill)
            print(f"ракурс снимка: модель повёрнута на {turn:+.0f}° вокруг вертикали (IoU {best:.3f})")
        elif a.stl_turn:
            turn = float(a.stl_turn)
        raw, tf = stl_raster(a.stl, a.stl_view, OVERLAY_H, turn)
        img = Image.fromarray(np.where(raw, 90, 238).astype(np.uint8)).convert("RGB")
        models.append((a.label[0] if a.label else f"модель {a.stl.stem}", raw, img, tf))
    for i, p in enumerate(a.render):
        img = Image.open(p).convert("RGB")
        name = a.label[i + bool(a.stl)] if i + bool(a.stl) < len(a.label) else p.stem
        models.append((name, object_mask(img, a.tol)[1], img, None))

    for n, (name, raw, img, tf) in enumerate(models):
        from scipy import ndimage
        fill = ndimage.binary_fill_holes(raw)
        r = profile(fill)
        r["diff_width"] = [round(m - f, 3) for m, f in zip(r["width_at_level"], report["фото"]["width_at_level"])]
        r["diff_aspect"] = round(r["aspect_w_h"] - report["фото"]["aspect_w_h"], 3)
        if tf:
            r["size_mm"], r["turn"] = tf["size_mm"], tf["turn"]
        panels.append(panel(img, fill, name))
        if n == 0:  # наложение — для первой модели
            over, r["overlay"], extra = compare_overlay(ref, crop_xy, a, raw, tf)
            k = PANEL_H / over.height
            ov = over.resize((max(1, int(over.width * k)), PANEL_H), Image.LANCZOS)
            ImageDraw.Draw(ov).text((8, 8), "наложение", fill=YELLOW, font=_font(22))
            panels.append(ov)
        r["problems"] = problems(name, r)
        report[name] = r

    build_sheet(panels, extra, a.out)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print_report(report, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
