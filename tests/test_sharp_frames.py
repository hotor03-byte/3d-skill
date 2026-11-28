"""Тесты sharp_frames.py: разные ракурсы (--views), ссылка (--url) без сети."""
import subprocess
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")

import numpy as np  # noqa: E402

import sharp_frames as sf  # noqa: E402


def make_video(path: Path) -> Path:
    """60 кадров 160×120: тёмный круг на белом, кадры 0–29 слева, 30–59 справа."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30, (160, 120))
    for i in range(60):
        f = np.full((120, 160, 3), 255, np.uint8)
        cv2.circle(f, (40 if i < 30 else 120, 60), 25, (20, 20, 20), -1)
        vw.write(f)
    vw.release()
    return path


def test_thumb_shape():
    t = sf.thumb(np.random.randint(0, 256, (32, 32, 3), dtype=np.uint8))
    assert t.shape == (16, 16) and t.dtype == np.float32


def test_distinct_keeps_sharper_of_near_duplicates_sorted_by_time():
    base = np.zeros((16, 16), dtype=np.float32)
    thumbs = {1: base, 2: base + 2, 3: base + 80, 4: base + 150}
    rows = [(2, 0.2, 40.0), (4, 0.4, 30.0), (1, 0.1, 20.0), (3, 0.3, 10.0)]   # по убыванию резкости
    sel = sf.distinct(rows, thumbs, n=4, diff=12.0)
    assert [r[0] for r in sel] == [2, 3, 4]          # из пары 1–2 взят более резкий 2; по секунде


def test_distinct_skips_zero_sharpness():
    thumbs = {5: np.zeros((16, 16), np.float32), 6: np.full((16, 16), 100, np.float32)}
    sel = sf.distinct([(6, 0.6, 5.0), (5, 0.5, 0.0)], thumbs, n=2, diff=10.0)
    assert [r[0] for r in sel] == [6]


def test_views_on_video_takes_one_frame_per_view(tmp_path):
    video = make_video(tmp_path / "turn.avi")
    out = tmp_path / "out"
    assert sf.main(["--video", str(video), "--views", "2", "--step", "2", "--out", str(out)]) == 0
    views = sorted(out.glob("view_*.jpg"))
    assert len(views) == 2
    frames = [int(p.stem.split("_")[1]) for p in views]
    assert frames[0] < 30 <= frames[1]
    assert not list(out.glob("sharp_*.jpg"))          # с --views — только ракурсы


def test_video_or_url_exactly_one(tmp_path):
    assert sf.main(["--out", str(tmp_path)]) == 2
    assert sf.main(["--video", "a.mp4", "--url", "http://x", "--out", str(tmp_path)]) == 2
    assert sf.main(["--video", "a.mp4", "--step", "0", "--out", str(tmp_path)]) == 2


def test_yt_dlp_cmd(monkeypatch):
    monkeypatch.setattr(sf.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="нет yt-dlp"):
        sf.yt_dlp_cmd()
    monkeypatch.setattr(sf.shutil, "which", lambda name: "uvx" if name == "uvx" else None)
    assert sf.yt_dlp_cmd() == ["uvx", "yt-dlp"]


class Done:
    def __init__(self, code, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_download_returns_last_line(monkeypatch, tmp_path):
    monkeypatch.setattr(sf, "yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(sf.subprocess, "run", lambda *a, **k: Done(0, "лог\nC:/x/abc.mp4\n\n"))
    assert sf.download("http://x", tmp_path) == Path("C:/x/abc.mp4")


def test_download_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(sf, "yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(sf.subprocess, "run", lambda *a, **k: Done(1, err="x" * 5000 + "ERROR: 404"))
    with pytest.raises(RuntimeError, match="404") as exc:
        sf.download("http://x", tmp_path)
    assert len(str(exc.value)) < 2000                  # хвост stderr, не весь

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("yt-dlp", 600)

    monkeypatch.setattr(sf.subprocess, "run", slow)
    with pytest.raises(RuntimeError, match="не скачал"):
        sf.download("http://x", tmp_path)
