from app.clients import ff
from helpers import clip


def test_probe_count_decode(tmp_path):
    a = clip(tmp_path / "a.mp4", size="320x240", rate=30, seconds=1.5, audio=False)
    assert ff.video_stream(ff.probe(a))["r_frame_rate"] == "30/1"
    assert ff.fps(a) == 30.0
    assert ff.count_frames(a) == 45
    frames = ff.decode(a, 32, 24)
    assert frames.shape == (45, 24, 32, 3)
    assert ff.decode(a, 32, 24, gray=True).shape == (45, 24, 32)


def test_run_raises_with_stderr(tmp_path):
    try:
        ff.run(["-i", str(tmp_path / "missing.mp4"), str(tmp_path / "x.mp4")])
    except RuntimeError as e:
        assert "missing.mp4" in str(e)
    else:
        raise AssertionError("expected failure")
