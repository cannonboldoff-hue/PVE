"""A dip next to a collage is a full-frame matte: a track transition would dip one box and blank the others."""
from app import convert, ir


def test_a_dip_beside_a_collage_covers_the_whole_frame():
    boxes = [ir.Box(x=0, y=0, w=1, h=0.5), ir.Box(x=0, y=0.5, w=1, h=0.5)]
    t = ir.Template(v=1, key="d", n_frames=60, slots=[
        ir.Slot(id="s01", start=0, end=30, layout=ir.F[ir.Layout](value="split_v"), layout_boxes=boxes),
        ir.Slot(id="s02", start=30, end=60)],
        transitions=[ir.Transition(after_slot="s01", start=24, end=36, type=ir.F[ir.TransitionType](value="dip_to_black"))])
    proj, report = convert.to_project(t)
    tracks = [tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", [])]
    assert not any(tr["transitions"] for tr in tracks) and not [r for r in report if r["kind"] == "transition"]
    dip = next(tr for tr in tracks if tr["name"] == "Dip s01")["items"][0]
    keys = dip["effects"][1]["params"]["opacity"]["keyframes"]
    assert (dip["start"], dip["duration"]) == (convert.tk(24), convert.tk(12))
    assert [(k["time"], k["value"]["Float"]) for k in keys] == [(0, 0.0), (convert.tk(6), 100.0), (convert.tk(11), 0.0)]
