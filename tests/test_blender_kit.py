"""Тесты blender_kit.py и blender_run.py. Части с Blender пропускаются, если его нет."""
import io
import json
import textwrap
from pathlib import Path

import pytest

import blender_run as br

BLENDER = br.find_blender()
needs_blender = pytest.mark.skipif(BLENDER is None, reason="нет Blender")

# Скрипт внутри Blender: каждое свойство набора — запись в словарь, в конце строка RESULT {json}.
KIT_SCRIPT = textwrap.dedent(r'''
    import json
    import blender_kit as bk
    src, out, png = bk.args()[:3]
    res = {}
    body = bk.load(src)
    v0 = bk.volume(body)
    res['load_volume'] = round(v0, 1)

    # призма с обходом по часовой — объём всё равно положительный (нормали пересчитаны)
    pr = bk.prism('slot', [(-2, 18), (-2, 22), (2, 22), (2, 18)][::-1], axis='x', span=(-30, 30))
    res['prism_volume'] = round(bk.volume(pr), 1)
    bk.cut(body, pr)
    res['after_slot'] = round(bk.volume(body), 1)

    # резак мимо модели — громкая ошибка, а не тихий промах
    try:
        bk.cut(body, bk.box('far', (2, 2, 2), (100, 100, 100)))
        res['noop_raises'] = False
    except bk.KitError:
        res['noop_raises'] = True
    bk.cut(body, bk.box('far2', (2, 2, 2), (100, 100, 100)), allow_noop=True)
    res['noop_allowed'] = True

    # глаз: яблоко + веко добавляют объём, зрачок — ямка
    before_eye = bk.volume(body)
    bk.eye(body, (0, -10, 5), 2.0)
    res['eye_adds'] = bk.volume(body) > before_eye

    # прядь-трубка с сужением и её зеркальная копия
    t = bk.tube('strand', [(3, -9, 10), (5, -11, 13), (6, -13, 16)], [0.8, 0.6, 0.3])
    m = bk.mirror(t, 'x', 0.0)
    res['tube_volume'] = round(bk.volume(t), 2)
    res['mirror_x'] = round(float(bk.bounds(m)[1][0]), 2)
    bk.add(body, t, m)

    # ужатие по оси с закреплённой стороной
    c = bk.box('c', (10, 4, 4), (0, 30, 0))
    bk.shrink(c, 'x', 1.0, keep='max')
    lo, hi = bk.bounds(c)
    res['shrink_x'] = [round(float(lo[0]), 2), round(float(hi[0]), 2)]
    bk.remove(c)

    # сглаживание не трогает вершины ниже pin_below_z
    z_lo_before = float(bk.bounds(body)[0][2])
    bk.smooth(body, iterations=3, pin_below_z=z_lo_before + 0.5)
    res['base_kept'] = abs(float(bk.bounds(body)[0][2]) - z_lo_before) < 1e-6

    bk.snap(png, [body], azims=(-90, 0), size=96)
    res['stats'] = bk.save(body, out)
    print('RESULT ' + json.dumps(res))
''')


def run_kit(tmp_path):
    import trimesh

    src, out, png = tmp_path / "in.stl", tmp_path / "out.stl", tmp_path / "snap.png"
    trimesh.creation.box(extents=(20, 20, 20)).apply_translation((0, 0, 10)).export(src)
    script = tmp_path / "kit_case.py"
    script.write_text(KIT_SCRIPT, encoding="utf-8")
    buf = io.StringIO()
    code = br.run(str(script), [str(src), str(out), str(png)], out=buf)
    text = buf.getvalue()
    assert code == 0, text[-3000:]
    line = next(ln for ln in text.splitlines() if ln.startswith("RESULT "))
    return json.loads(line[7:]), out, png, text


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    if BLENDER is None:
        pytest.skip("нет Blender")
    pytest.importorskip("trimesh")
    return run_kit(tmp_path_factory.mktemp("kit"))


def test_parse_keeps_script_args():
    opts, script, args = br.parse(["--timeout", "30", "s.py", "a.stl", "--box", "1,2"])
    assert opts["timeout"] == 30 and script == "s.py" and args == ["a.stl", "--box", "1,2"]
    with pytest.raises(ValueError):
        br.parse(["--wat", "s.py"])


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_wrapper_help_and_script_help_are_distinct(flag, monkeypatch, capsys):
    launched = []
    monkeypatch.setattr(br, "run", lambda script, args, **_: launched.append((script, args)) or 0)
    assert br.main(["--verbose", flag, "s.py"]) == 0
    assert "python blender_run.py" in capsys.readouterr().out
    assert launched == []

    assert br.main(["s.py", flag]) == 0
    assert launched == [("s.py", [flag])]


def test_command_has_exit_code_and_kit_path():
    cmd = br.command("blender", "s.py", ["x"])
    assert cmd[cmd.index("--python-exit-code") + 1] == "1"
    assert repr(str(br.SCRIPTS)) in cmd[cmd.index("--python-expr") + 1]
    assert cmd[-2:] == ["--", "x"]


def test_missing_script_is_code_2(tmp_path):
    assert br.run(str(tmp_path / "нет.py"), [], blender=BLENDER or "x") == 2


@needs_blender
def test_script_error_is_not_zero(tmp_path):
    """Без --python-exit-code Blender вернул бы 0 и ошибка потерялась."""
    script = tmp_path / "boom.py"
    script.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    buf = io.StringIO()
    assert br.run(str(script), [], out=buf) != 0
    assert "boom" in buf.getvalue()
    script.write_text("raise RuntimeError('русский текст')\n", encoding="utf-8")
    buf = io.StringIO()
    br.run(str(script), [], out=buf)
    assert "русский текст" in buf.getvalue()
    assert "Blender quit" not in buf.getvalue()           # шум отсеян


def test_prism_any_winding_cuts(kit):
    res = kit[0]
    assert res["prism_volume"] == pytest.approx(4 * 4 * 60, rel=1e-3)
    assert res["after_slot"] == pytest.approx(8000 - 4 * 2 * 20, rel=1e-3)   # щель z 18…22, куб до z 20


def test_noop_cut_raises_unless_allowed(kit):
    assert kit[0]["noop_raises"] is True and kit[0]["noop_allowed"] is True


def test_eye_tube_mirror_shrink(kit):
    res = kit[0]
    assert res["eye_adds"] is True
    assert res["tube_volume"] > 0
    assert res["mirror_x"] == pytest.approx(-3 + 0.8, abs=0.3)   # зеркало первой точки x=3 с радиусом 0,8
    assert res["shrink_x"] == [-4.0, 5.0]                         # −5…5 ужато на 1 мм, сторона +x на месте


def test_smooth_keeps_base_and_result_is_one_closed_piece(kit):
    res, out, png, _ = kit
    assert res["base_kept"] is True
    assert res["stats"]["pieces"] == 1 and res["stats"]["open_edges"] == 0
    import trimesh

    mesh = trimesh.load(out, force="mesh")
    assert mesh.is_watertight
    from PIL import Image

    assert Image.open(png).size == (192, 96)


@needs_blender
def test_blender_views_relative_out_and_no_tiles(tmp_path, monkeypatch):
    """Относительный путь листа — от текущей папки, не от корня диска; временных кадров рядом нет."""
    import trimesh

    trimesh.creation.icosphere(subdivisions=2, radius=5).export(tmp_path / "s.stl")
    monkeypatch.chdir(tmp_path)
    buf = io.StringIO()
    code = br.run(str(br.SCRIPTS / "blender_views.py"), ["s.stl", "v.png", "--azims=-90", "--size", "64"], out=buf)
    assert code == 0, buf.getvalue()[-2000:]
    assert (tmp_path / "v.png").is_file()
    assert sorted(p.name for p in Path(tmp_path).iterdir()) == ["s.stl", "v.png"]
