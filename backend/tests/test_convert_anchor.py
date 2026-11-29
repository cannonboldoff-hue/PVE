"""A shot of another size than the frame is anchored at its own centre (so it is drawn centred, not top-left)."""
from pathlib import Path

from app import convert, ir


def anchor_of(monkeypatch, sw, sh, fit="native"):
    monkeypatch.setattr(convert, "probe", lambda p: {"video": {"width": sw, "height": sh}, "duration": convert.tk(300)})
    t = ir.Template(v=1, key="a", n_frames=30, narrative={"source": {"width": 540, "height": 960}},
                    slots=[ir.Slot(id="s01", start=0, end=30, fit=fit)])
    proj = convert.to_project(t, fill=Path("shot.mp4"))[0]
    clips = [c for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", []) for c in tr["items"]]
    return clips[0]["effects"][0]["params"]["anchor"]["value"]["Vec2"]


def test_anchor_is_the_source_centre(monkeypatch):
    assert anchor_of(monkeypatch, 1080, 1350) == {"x": 540, "y": 675}


def test_a_frame_sized_shot_and_a_fitted_one_keep_the_frame_centre(monkeypatch):
    assert anchor_of(monkeypatch, 540, 960) == {"x": 270, "y": 480}
    assert anchor_of(monkeypatch, 1080, 1350, fit="fit") == {"x": 270, "y": 480}
