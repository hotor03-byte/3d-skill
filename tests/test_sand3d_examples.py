"""sand3d_examples.py: поиск примеров в датасете sand3d — на маленьком parquet, без сети."""
import pytest

duckdb = pytest.importorskip("duckdb")

import sand3d_examples as se  # noqa: E402

ROWS = [
    ("1", "bowl", "tableware", 0.95, "a=1\nb=2\nc=3", b"png1"),
    ("2", "bowl", "tableware", 0.95, "\n".join(["x"] * 10), b"png2"),
    ("3", "soup_bowl", "tableware", 0.99, "x=1", b"png3"),
    ("4", "lamp", "lighting", 0.97, "# shade like a bowl", b"png4"),
    ("5", "cup", "tableware", 0.5, "bowl-ish", b"png5"),
    ("6", "chair/2", "furniture", 0.92, "seat", b"png6"),
]


@pytest.fixture
def ds(tmp_path, monkeypatch):
    path = tmp_path / "data.parquet"
    con = duckdb.connect()
    con.execute("CREATE TABLE t (id VARCHAR, entry VARCHAR, family VARCHAR, f_score DOUBLE, program VARCHAR, "
                "render STRUCT(bytes BLOB))")
    for r in ROWS:
        con.execute("INSERT INTO t VALUES (?, ?, ?, ?, ?, {'bytes': ?})", list(r))
    con.execute(f"COPY t TO '{path.as_posix()}' (FORMAT PARQUET)")
    monkeypatch.setattr(se, "source", lambda dataset, split="train": path.as_posix())
    return duckdb.connect()


def test_source_paths_and_unknown():
    assert se.source("objaverse").startswith("hf://datasets/Sandflow/sand3d-objaverse/")
    assert "/data/cad/" in se.source("cad", "validation")
    with pytest.raises(ValueError):
        se.source("nope")


def test_order_entry_first_then_score_then_short(ds):
    rows = se.search(ds, ["bowl"], None, 0.9, 10, "objaverse")
    assert [r["id"] for r in rows] == ["3", "1", "2", "4"]
    assert rows[-1]["by_entry"] is False


def test_min_f_family_and_any_word(ds):
    assert [r["id"] for r in se.search(ds, ["bowl"], "lighting", 0.9, 5, "objaverse")] == ["4"]
    assert "5" in [r["id"] for r in se.search(ds, ["bowl"], None, 0.4, 10, "objaverse")]
    assert {r["id"] for r in se.search(ds, ["seat", "lamp"], None, 0.9, 10, "objaverse")} == {"4", "6"}


def test_words_go_only_as_parameters(ds):
    sql, params = se.build_query(["bo'wl"], "x'y", 0.9, 5, "file.parquet")
    assert "bo'wl" not in sql and "x'y" not in sql and "%bo'wl%" in params
    assert se.search(ds, ["bo'wl"], None, 0.9, 5, "objaverse") == []
    for top in (0, 51):
        with pytest.raises(ValueError):
            se.build_query(["a"], None, 0.9, top, "f.parquet")


def test_save_files_with_header_and_render(ds, tmp_path):
    rows = se.search(ds, ["seat"], None, 0.9, 5, "objaverse")
    files = se.save(rows, tmp_path / "out", se.fetch_renders(ds, ["6"], "objaverse"))
    assert [p.name for p in files] == ["1_chair_2.py", "1_chair_2.png"]
    text = files[0].read_text(encoding="utf-8")
    assert text.startswith("# Sandflow/sand3d-objaverse id=6, f_score=0.920, CC BY 4.0") and text.endswith("seat")
    assert files[1].read_bytes() == b"png6"


def test_main_codes(ds, tmp_path, capsys, monkeypatch):
    assert se.main(["--query", "zzz"]) == 1
    assert se.main(["--query", "bowl", "--top", "2", "--out", str(tmp_path / "o"), "--renders"]) == 0
    out = capsys.readouterr().out
    assert "soup_bowl" in out and (tmp_path / "o" / "1_soup_bowl.png").is_file()
    assert se.main(["--family", "list"]) == 0
    assert "tableware" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        se.main(["--query", " , "])

    def broken(dataset, split="train"):
        raise duckdb.IOException("нет сети")
    monkeypatch.setattr(se, "source", broken)
    assert se.main(["--query", "bowl"]) == 2
    assert "датасет недоступен" in capsys.readouterr().err
