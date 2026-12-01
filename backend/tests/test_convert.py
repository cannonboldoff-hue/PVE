"""The shared core: colours per asset, the loss report, the rendered label and the slots-only switch.

Hand-built templates with exact ground truth. Rendering is in test_render_ids.py (`pytest -m render`)."""
import colorsys
import json

import pytest

from app import convert, ir

BOX = ir.Box(x=0.1, y=0.7, w=0.8, h=0.1)
KEY = ir.Key(frame=0, box=BOX)


def template(n_slots=4, **extra) -> ir.Template:
    """Four 45-frame slots (a 180-frame reel)."""
    slots = [ir.Slot(id=f"s{i + 1:02d}", start=i * 45, end=(i + 1) * 45) for i in range(n_slots)]
    return ir.Template(v=1, key="check", n_frames=n_slots * 45, slots=slots, **extra)


def lossy() -> ir.Template:
    t = template(
        transitions=[ir.Transition(after_slot="s01", type=ir.F[ir.TransitionType](value="other", raw="ink bleed"), start=39, end=51),
                     ir.Transition(after_slot="s02", type="cut", start=90, end=90)],
        effects=[ir.Effect(id="e01", type="ec.stylize.glow", start=100, end=130)],
        overlays=[ir.Overlay(id="o01", kind="sticker", start=0, end=180, keys=[KEY])],
        texts=[ir.TextEvent(id="t01", start=60, end=110, text="HELLO", keys=[KEY], anim_in="typewriter", anim_out="fadeOut",
                            anim_in_frames=6, anim_out_frames=8),
               ir.TextEvent(id="t02", start=0, end=20, text="no box")],
        layers=[ir.Layer(id="l01", kind="cutout", start=0, end=180, keys=[KEY])],
        unsupported=["no ink shader"])
    s = t.slots[2]
    s.speed, s.reverse, s.freeze = [(0.0, 1.0), (0.5, 2.0)], True, [(5, 9)]
    s.camera, s.camera_path = ir.F[ir.CameraMove](value="zoom_in"), [KEY]
    s.layout = ir.F[ir.Layout](value="split_v")  # no boxes: the layout cannot be drawn
    return t


def sequence(p: dict) -> dict:
    return next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]


def rows(report: list[dict]) -> set[tuple[str, str]]:
    return {(r["kind"], r["id"]) for r in report}


def test_asset_colours_are_seeded_and_apart():
    a = [convert.asset_colour("k", n) for n in range(12)]
    assert a == [convert.asset_colour("k", n) for n in range(12)]  # same input, same colour
    assert a != [convert.asset_colour("other", n) for n in range(12)]  # another template, another colours
    hues = [colorsys.rgb_to_hsv(*c)[0] for c in a]
    gap = lambda x, y: min(abs(x - y), 1 - abs(x - y))  # noqa: E731  (distance on the colour wheel)
    assert min(gap(hues[i], hues[j]) for i in range(12) for j in range(i)) > 0.02  # 12 slots, 12 colours
    assert all(gap(hues[i], hues[i + 1]) > 0.35 for i in range(11))  # neighbours far apart


def test_continuing_tile_keeps_its_asset():
    t = template(3)
    for s in t.slots:
        s.layout, s.layout_boxes, s.tiles = ir.F[ir.Layout](value="split_v"), [BOX, BOX], [ir.Tile(box=0), ir.Tile(box=1)]
    t.slots[1].tiles[0].continues = True
    assert convert.assets(t) == [[0, 1], [0, 2], [3, 4]]


def test_slots_get_their_own_colour():
    p, report = convert.to_project(template())
    mattes = [v["kind"]["Media"]["media"]["Generator"]["ColorMatte"]["color"] for v in p["items"].values()
              if "Media" in v["kind"]]
    assert mattes == [[*convert.asset_colour("check", n), 1.0] for n in range(4)] and report == []


def test_report_lists_every_part_it_did_not_draw():
    p, report = convert.to_project(lossy())
    assert rows(report) == {
        ("transition", "s01"), ("effect", "e01"), ("overlay", "o01"), ("layer", "l01"), ("text", "t02"),
        ("text_preset", "t01:in"),  # fadeOut is keyed, typewriter is not
        ("tiles", "s03"), ("unsupported", "")}  # speed, reverse, freeze and the camera path of s03 are drawn
    assert len(report) == 8 and all(r["reason"] for r in report)
    first = next(r for r in report if r["kind"] == "transition")
    assert first == {"kind": "transition", "id": "s01", "value": "other", "start": 39, "end": 51,
                     "reason": convert.LOSS_NO_WRITER}
    # a part that is not drawn is a marker, so nothing is hidden
    names = [m["name"] for m in sequence(p)["markers"]]
    assert any(n.startswith("transition other") for n in names) and any(n.startswith("fx ec.stylize.glow") for n in names)
    assert not sequence(p)["video_tracks"][0]["transitions"]  # "other" has no FilmCraft id to write


def test_a_clean_template_has_no_report_and_an_equal_label():
    t = template(texts=[ir.TextEvent(id="t01", start=0, end=30, text="Hi", keys=[KEY], anim_in="fadeIn", anim_in_frames=6)])
    _, report = convert.to_project(t)
    assert report == [] and convert.rendered_label(t, report) == t


def test_rendered_label_is_what_the_pixels_show():
    t = lossy()
    _, report = convert.to_project(t)
    label = convert.rendered_label(t, report)
    assert label is not t and t.transitions[0].type.value == "other"  # the source is untouched
    tr = label.transitions[0]
    assert (tr.type.value, tr.start, tr.end, tr.params) == ("cut", 45, 45, {})  # a hard cut at the slot boundary
    assert label.transitions[1] == t.transitions[1]  # a cut stays as it was
    assert not label.effects and not label.overlays and not label.layers  # ec.* effects have no writer
    assert [x.id for x in label.texts] == ["t01"]  # the text with no box is not on screen
    x = label.texts[0]
    assert (x.anim_in.value, x.anim_in_frames) == ("none", 0) and (x.anim_out.value, x.anim_out_frames) == ("fadeOut", 8)
    s = label.slots[2]
    assert (s.layout.value, s.layout_boxes, s.tiles) == ("single", [], [])  # the boxes are not drawn yet
    assert (s.speed, s.reverse, s.freeze, s.camera.value, s.camera_path) == (
        [(0.0, 1.0), (0.5, 2.0)], True, [(5, 9)], "zoom_in", [KEY])  # these are
    # no frame moves: slots tile the reel as before and the text keeps its frames
    assert [(a.start, a.end) for a in label.slots] == [(a.start, a.end) for a in t.slots]
    assert (x.start, x.end) == (60, 110) and label.unsupported == t.unsupported


def test_slots_only_switches_everything_else_off():
    t = lossy()
    t.texts = t.texts[:1]
    t.layers = [ir.Layer(id="l02", kind="shape_mask", start=0, end=180, keys=[ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1))],
                         bg="#112233")]
    p, _ = convert.to_project(t, slots_only=True)
    tracks = sequence(p)["video_tracks"]
    assert [x["name"] for x in tracks] == ["Slots", "Layer l02", "Text t01"]
    assert [x["enabled"] for x in tracks] == [True, False, False]
    assert all(x["enabled"] for x in sequence(convert.to_project(t)[0])["video_tracks"])


def test_a_template_with_no_keys_does_not_crash():
    t = template(texts=[ir.TextEvent(id="t01", start=0, end=30, text="x")], layers=[ir.Layer(id="l01", kind="cutout", start=0, end=30)])
    p, report = convert.to_project(t)
    assert rows(report) == {("text", "t01"), ("layer", "l01")}
    json.dumps(p)  # the project is plain JSON


def slot_clips(p: dict) -> list[dict]:
    return sequence(p)["video_tracks"][0]["items"]


def test_transitions_are_written_natively():
    t = template(transitions=[ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51),
                              ir.Transition(after_slot="s02", type="push", start=85, end=95, params={"direction": "From East", "match_cut": True}),
                              ir.Transition(after_slot="s03", type="flash", start=135, end=135 + 6, params={"color": "#FF0000"}),
                              ir.Transition(after_slot="s02", type="cut", start=90, end=90)])
    p, report = convert.to_project(t)
    assert report == []  # nothing lost, and no marker either
    assert not sequence(p)["markers"]
    c = slot_clips(p)
    got = sequence(p)["video_tracks"][0]["transitions"]
    assert [(g["effect"]["effect"], g["start"], g["duration"], g["from"], g["to"], g["align"]) for g in got] == [
        ("cross_dissolve", convert.tk(39), convert.tk(12), c[0]["id"], c[1]["id"], "CenterAtCut"),
        ("push", convert.tk(85), convert.tk(10), c[1]["id"], c[2]["id"], "CenterAtCut"),
        ("flash", convert.tk(135), convert.tk(6), c[2]["id"], c[3]["id"], "CenterAtCut")]
    assert len({g["id"] for g in got}) == 3
    assert got[0]["effect"]["params"] == {} and got[1]["effect"]["params"] == {"direction": convert.P("Choice", 1)}
    assert got[2]["effect"]["params"] == {"color": convert.P("Color", [1.0, 0.0, 0.0, 1.0])}
    # the incoming shot gets frames before its cut, so the blend has something to draw
    assert [x["source_in"] for x in c] == [0, convert.tk(45 - 39), convert.tk(90 - 85), convert.tk(135 - 135)]
    assert convert.rendered_label(t, report) == t  # drawn, so the label keeps it


def test_a_transition_that_cannot_be_drawn_exactly_is_reported():
    t = template(transitions=[ir.Transition(after_slot="s01", type="cross_dissolve", start=20, end=100, params={"direction": "From East", "x": 1}),
                              ir.Transition(after_slot="s02", type="flash", start=90, end=90),
                              ir.Transition(after_slot="s04", type="flash", start=170, end=180)])
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("transition_window", "s01", convert.LOSS_CLAMPED), ("transition_param", "s01:direction", convert.LOSS_NO_PARAM),
        ("transition_param", "s01:x", convert.LOSS_NO_PARAM), ("transition", "s02", convert.LOSS_NO_ROOM),
        ("transition", "s04", convert.LOSS_NO_ROOM)]
    got = sequence(p)["video_tracks"][0]["transitions"]
    assert len(got) == 1 and (got[0]["start"], got[0]["duration"]) == (convert.tk(20), convert.tk(70))  # 20..90, inside s01 and s02
    label = convert.rendered_label(t, report)
    a, b, c = label.transitions
    assert (a.type.value, a.start, a.end, a.params) == ("cross_dissolve", 20, 90, {})
    assert [(x.type.value, x.start, x.end) for x in (b, c)] == [("cut", 90, 90), ("cut", 180, 180)]
    assert not sequence(p)["video_tracks"][0]["transitions"][0]["effect"]["params"]


def test_capability_decides_whether_a_writer_counts(monkeypatch):
    assert convert.drawn("transition", "cross_dissolve")  # a writer, and measured to render
    assert not convert.drawn("overlay", "sticker")  # no licensed source for it
    monkeypatch.setattr(convert, "capability", lambda: {("transition", "cross_dissolve"): {"renders": False}})
    assert not convert.drawn("transition", "cross_dissolve") and convert.why("transition", "cross_dissolve") == convert.LOSS_NOT_RENDERING
    p, report = convert.to_project(template(transitions=[ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51)]))
    assert [r["reason"] for r in report] == [convert.LOSS_NOT_RENDERING] and not sequence(p)["video_tracks"][0]["transitions"]


def test_effects_are_adjustment_layers_over_their_frames():
    t = template(effects=[ir.Effect(id="e01", type="invert", start=10, end=40, strength=0.5),
                          ir.Effect(id="e02", type="gaussian_blur", start=50, end=60, strength=0.25, params={"amount": 80, "foo": 1}),
                          ir.Effect(id="e03", type="strobe", start=70, end=90, params={"color": "#00FF00"}),
                          ir.Effect(id="e04", type="vignette", start=-10, end=20),
                          ir.Effect(id="e05", type="noise", start=200, end=210)])
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("effect_param", "e02:foo", convert.LOSS_NO_EFFECT_PARAM), ("effect_window", "e04", convert.LOSS_EFFECT_CLAMPED),
        ("effect", "e05", convert.LOSS_EFFECT_WINDOW)]
    tracks = sequence(p)["video_tracks"]
    assert [x["name"] for x in tracks] == ["Slots", "Fx e01", "Fx e02", "Fx e03", "Fx e04"]
    c = [x["items"][0] for x in tracks[1:]]
    assert [(x["start"], x["duration"]) for x in c] == [(convert.tk(10), convert.tk(30)), (convert.tk(50), convert.tk(10)),
                                                         (convert.tk(70), convert.tk(20)), (0, convert.tk(20))]
    assert len({x["item"] for x in c}) == 1  # one adjustment layer item serves every effect
    assert sum("AdjustmentLayer" in v["kind"] for v in p["items"].values()) == 1
    fx = [x["effects"][-1] for x in c]
    assert fx[0] == {"effect": "invert", "enabled": True, "params": {"blend": convert.P("Float", 50.0)}}  # halfway from 100 to 0
    assert fx[1]["params"] == {"blurriness": convert.P("Float", 20.0)}  # amount 80 at strength 0.25
    assert fx[2]["params"] == {"blend": convert.P("Float", 0.0), "color": convert.P("Color", [0.0, 1.0, 0.0, 1.0])}
    assert fx[3]["params"] == {"amount": convert.P("Float", -50.0)}
    assert [m["name"] for m in sequence(p)["markers"]] == ["fx noise: "]  # only the effect that could not be placed
    label = convert.rendered_label(t, report)
    assert [(e.id, e.start, e.end, e.params) for e in label.effects] == [
        ("e01", 10, 40, {}), ("e02", 50, 60, {"amount": 80}), ("e03", 70, 90, {"color": "#00FF00"}), ("e04", 0, 20, {})]
    off = sequence(convert.to_project(t, slots_only=True)[0])["video_tracks"]
    assert [x["enabled"] for x in off] == [True, False, False, False, False]


def test_every_scaled_effect_has_a_primary_parameter_in_range():
    assert set(convert.EFFECT_PRIMARY) <= set(convert.EFFECTS)
    # the C4 effects (convert.PROMOTED) have no strength scale: a template sets their params directly (convert.effect_params)
    assert [i for i in convert.EFFECTS if i not in convert.EFFECT_PRIMARY and i not in convert.PROMOTED] == [
        "black_white", "color_pass", "mirror", "brush_strokes", "horizontal_flip", "vertical_flip"]


def test_slot_pieces_speed_freeze_reverse():
    s = ir.Slot(id="s01", start=100, end=130, speed=[(0.0, 1.0), (0.5, 2.0)])
    pieces, end = convert.slot_pieces(s, 0, {"speed"})
    assert [(p["a"], p["b"], p["speed"], p["src"]) for p in pieces] == [(0, 15, 1.0, 0.0), (15, 30, 2.0, 15.0)] and end == 45.0
    pieces, end = convert.slot_pieces(s, 6, {"speed"})  # six frames of handle in front
    assert [p["src"] for p in pieces] == [6.0, 21.0] and end == 51.0
    f = ir.Slot(id="s01", start=0, end=30, freeze=[(5, 9)])
    pieces, end = convert.slot_pieces(f, 0, {"freeze"})
    assert [(p["a"], p["b"], p["src"], p["hold"]) for p in pieces] == [(0, 5, 0.0, None), (5, 9, 5.0, 5.0), (9, 30, 5.0, None)] and end == 26.0
    pieces, end = convert.slot_pieces(f, 0, {"freeze", "reverse"})  # the same schedule over the source span played backwards
    assert [(p["a"], p["b"], p["src"], p["hold"], p["reverse"]) for p in pieces] == [
        (0, 5, 21.0, None, True), (5, 9, 20.0, 20.0, False), (9, 30, 0.0, None, True)]
    pieces, end = convert.slot_pieces(ir.Slot(id="s01", start=0, end=30), 0, {"reverse"})
    assert [(p["src"], p["reverse"]) for p in pieces] == [(0.0, True)] and end == 30.0


def test_a_slot_with_speed_is_several_clips_and_its_canvas_is_long_enough():
    t = template(transitions=[ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51)])
    t.slots[1].speed = [(0.0, 2.0), (0.5, 4.0)]
    p, report = convert.to_project(t)
    assert report == []
    c = slot_clips(p)
    assert [(x["speed"], x["source_in"], x["start"], x["duration"]) for x in c[1:3]] == [
        (2.0, convert.tk(6), convert.tk(45), convert.tk(67) - convert.tk(45)),
        (4.0, convert.tk(6 + 44), convert.tk(67), convert.tk(90) - convert.tk(67))]
    assert len(c) == 5 and c[1]["item"] == c[2]["item"] != c[0]["item"]
    got = sequence(p)["video_tracks"][0]["transitions"][0]
    assert (got["from"], got["to"]) == (c[0]["id"], c[1]["id"])  # the first piece comes in through the transition
    media = p["items"][str(c[1]["item"])]["kind"]["Media"]["info"]["duration"]
    assert media >= convert.tk(6 + 44 + 23 * 4)  # the canvas lasts as long as the source is read


def test_bad_speed_and_freeze_are_reported_not_drawn():
    t = template()
    t.slots[0].speed, t.slots[1].freeze, t.slots[2].camera = [(0.0, 0.0)], [(5, 99)], ir.F[ir.CameraMove](value="handheld")
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("speed", "s01", convert.LOSS_BAD_SPEED), ("freeze", "s02", convert.LOSS_BAD_FREEZE), ("camera_label", "s03", convert.LOSS_LABEL_ONLY)]
    assert len(slot_clips(p)) == 4  # one clip per slot
    label = convert.rendered_label(t, report)
    assert (label.slots[0].speed, label.slots[1].freeze, label.slots[2].camera.value) == ([(0.0, 1.0)], [], "static")


def test_camera_path_becomes_scale_and_position_keys():
    t = template(2)
    t.slots[0].camera = ir.F[ir.CameraMove](value="zoom_in")
    t.slots[0].camera_path = [ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1)), ir.Key(frame=29, box=ir.Box(x=0, y=0, w=0.5, h=0.5), rotation=10)]
    p, report = convert.to_project(t)
    assert report == []
    prm = slot_clips(p)[0]["effects"][0]["params"]
    # keys at the slot ends and at the path's own frames; the path holds its last value after frame 29
    assert [(k["time"], k["value"]["Float"]) for k in prm["scale"]["keyframes"]] == [(0, 100.0), (convert.tk(29), 200.0), (convert.tk(44), 200.0)]
    assert [(k["time"], k["value"]["Float"]) for k in prm["rotation"]["keyframes"]] == [(0, 0.0), (convert.tk(29), 10.0), (convert.tk(44), 10.0)]
    w, h = 1080, 1920  # zoom 2 on the top-left quarter: the frame centre sits at 3/4 of the frame width and height
    pos = [k["value"]["Vec2"] for k in prm["position"]["keyframes"]]
    assert pos[0] == {"x": w / 2, "y": h / 2} and pos[1] == {"x": w / 2 + 0.25 * w * 2, "y": h / 2 + 0.25 * h * 2}
    assert "keyframes" not in slot_clips(p)[1]["effects"][0]["params"]["scale"]  # the other slot has no camera


def test_shake_is_seeded_windowed_and_zero_mean_sized():
    t = template(2)
    t.slots[0].shake_windows = [ir.ShakeWindow(start=10, end=20, amp=0.02, hz=4)]
    t.slots[1].shake = {"amp": 0.01, "hz": 3}
    p1, report = convert.to_project(t)
    p2, _ = convert.to_project(t)
    assert report == [] and p1 == p2  # the same template shakes the same way
    a, b = (c["effects"][0]["params"]["position"]["keyframes"] for c in slot_clips(p1)[:2])
    assert [k["time"] for k in a] == [0] + [convert.tk(f) for f in range(10, 20)] + [convert.tk(44)]  # ends plus the window
    assert a[0]["value"]["Vec2"] == {"x": 540.0, "y": 960.0} and a[-1]["value"]["Vec2"] == {"x": 540.0, "y": 960.0}
    assert len(b) == 45
    dx = [k["value"]["Vec2"]["x"] - 540.0 for k in b]
    assert max(map(abs, dx)) <= 0.01 * 1080 * 2 ** 0.5 + 1e-6 and max(map(abs, dx)) > 5  # bounded by the peak, and it moves


def collage(n_slots=3, tiles=None) -> ir.Template:
    """Three 45-frame collage slots over a left and a right box."""
    t = template(n_slots)
    for s in t.slots:
        s.layout = ir.F[ir.Layout](value="split_v")
        s.layout_boxes = [ir.Box(x=0, y=0, w=0.5, h=1), ir.Box(x=0.5, y=0.25, w=0.5, h=0.5)]
        s.tiles = [ir.Tile(box=0), ir.Tile(box=1)] if tiles is None else tiles
    return t


def box_tracks(p: dict) -> list[dict]:
    return [x for x in sequence(p)["video_tracks"] if x["name"].startswith("Box ")]


def test_a_collage_is_one_track_per_box_with_each_canvas_on_its_box():
    t = collage()
    t.slots[1].tiles[0].continues = True  # box 0 keeps its shot through the cut at 45
    p, report = convert.to_project(t)
    assert report == []
    assert [x["name"] for x in sequence(p)["video_tracks"]] == ["Slots", "Box 0", "Box 1"]
    assert sequence(p)["video_tracks"][0]["items"] == []  # nothing on V1 in a collage
    b0, b1 = box_tracks(p)
    assert [(c["start"], c["duration"]) for c in b0["items"]] == [(convert.tk(45 * k), convert.tk(45)) for k in range(3)]
    assert b0["items"][0]["item"] == b0["items"][1]["item"] != b0["items"][2]["item"]  # asset 0 plays on through slot 2
    assert len({c["item"] for c in b1["items"]}) == 3  # box 1 changes asset at every cut
    prm = b1["items"][0]["effects"][0]["params"]  # the right box: x .5..1, y .25..75 of a 1080x1920 frame, half the frame each way
    assert prm["position"] == convert.P("Vec2", {"x": 0.75 * 1080, "y": 0.5 * 1920})
    assert (prm["scale"], prm["uniform_scale"]) == (convert.P("Float", 50.0), convert.P("Bool", True))  # an even scale, never a squeeze
    assert [e["effect"] for e in b1["items"][0]["effects"]] == ["motion", "opacity", "time_remap"]  # the whole canvas fits: nothing to crop
    prm = b0["items"][0]["effects"][0]["params"]  # the left box is half as wide as the frame and as tall: the canvas is cropped to it
    assert prm["scale"] == convert.P("Float", 100.0) and prm["position"] == convert.P("Vec2", {"x": 270.0, "y": 960.0})
    crop = b0["items"][0]["effects"][3]
    assert crop["effect"] == "crop" and [crop["params"][k] for k in ("left", "top", "right", "bottom")] == [convert.P("Float", v) for v in (25.0, 0.0, 25.0, 0.0)]
    colours = [p["items"][str(c["item"])]["kind"]["Media"]["media"]["Generator"]["ColorMatte"]["color"] for c in b0["items"] + b1["items"]]
    assert colours[0] == colours[1] and len(set(map(tuple, colours))) == 5  # five assets fill six boxes
    assert colours[0] == [*convert.asset_colour("check", 0), 1.0] and colours[3] == [*convert.asset_colour("check", 1), 1.0]


def test_box_view_covers_the_box_with_an_even_scale_and_a_crop():
    frame, box = (1080, 1920), ir.Box(x=0, y=0, w=0.5, h=0.5)  # a 540 x 960 box
    v = convert.box_view(1600, 1000, box, *frame)  # landscape shot: fill the height, crop the sides
    assert v["scale"] == pytest.approx(96.0) and v["crop"] == pytest.approx((32.421875, 0, 32.421875, 0))
    assert (v["x"], v["y"]) == pytest.approx((270.0, 480.0))  # the window's centre is the box's centre
    v = convert.box_view(1600, 1000, box, *frame, zoom=2.0)  # a camera zoom of 2 halves the window
    assert v["scale"] == pytest.approx(192.0) and v["crop"] == pytest.approx((41.2109375, 25, 41.2109375, 25))
    v = convert.box_view(1600, 1000, box, *frame, zoom=2.0, cx=0.0)  # panned to the left edge of the resting window (x 518.75 of 1600)
    assert v["crop"] == pytest.approx((23.6328125, 25, 58.7890625, 25)) and v["x"] == pytest.approx(810.0)
    v = convert.box_view(1600, 1000, box, *frame, zoom=4.0, cx=-5.0)  # a pan far past the source is held inside it
    assert v["crop"][0] == 0.0 and v["crop"][2] == pytest.approx(91.2109375)
    v = convert.box_view(1600, 1000, box, *frame, shake=(10.0, 0.0))  # the picture is pushed 10 px right: the window slides left by 10 / 0.96
    assert v["x"] == pytest.approx(280.0) and v["crop"][0] == pytest.approx((518.75 - 10 / 0.96) / 16)
    v = convert.box_view(1000, 1600, ir.Box(x=0, y=0, w=1, h=0.25), *frame)  # portrait shot into a wide strip: crop top and bottom
    assert v["scale"] == pytest.approx(108.0) and v["crop"] == pytest.approx((0, 36.1111111, 0, 36.1111111))
    assert convert.box_view(1080, 1920, ir.Box(x=0, y=0, w=1, h=1), *frame)["crop"] == (0.0, 0.0, 0.0, 0.0)  # a frame-sized shot fills the frame


def test_a_continuing_tile_picks_up_the_source_where_it_stopped():
    t = collage(2)
    t.slots[0].tiles[0].speed = [(0.0, 2.0)]
    t.slots[1].tiles[0].continues = True
    p, report = convert.to_project(t)
    assert report == []
    c = box_tracks(p)[0]["items"]
    assert (c[0]["speed"], c[0]["source_in"], c[1]["source_in"]) == (2.0, 0, convert.tk(90))  # 45 frames at 2x
    assert (c[1]["speed"], c[0]["item"]) == (1.0, c[1]["item"])
    assert box_tracks(p)[1]["items"][1]["source_in"] == 0  # box 1 cut: a new canvas starts at its beginning


def test_each_box_gets_its_own_transition_except_where_it_continues():
    t = collage(3)
    t.transitions = [ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51),
                     ir.Transition(after_slot="s02", type="push", start=84, end=96)]
    t.slots[1].tiles[0].continues = True  # no cut in box 0 at 45: no transition there
    p, report = convert.to_project(t)
    assert report == []
    b0, b1 = box_tracks(p)
    assert [(g["effect"]["effect"], g["from"], g["to"]) for g in b1["transitions"]] == [
        ("cross_dissolve", b1["items"][0]["id"], b1["items"][1]["id"]), ("push", b1["items"][1]["id"], b1["items"][2]["id"])]
    assert [g["effect"]["effect"] for g in b0["transitions"]] == ["push"]
    assert b1["items"][1]["source_in"] == convert.tk(6) and b0["items"][1]["source_in"] == convert.tk(45)  # handle only where a cut comes in; the continuing box resumes
    assert not sequence(p)["video_tracks"][0]["transitions"]


def single(s: ir.Slot) -> None:
    s.layout, s.layout_boxes, s.tiles = ir.F[ir.Layout](value="single"), [], []


def test_a_shot_into_a_collage_runs_on_the_top_box_track_and_the_lower_boxes_start_early():
    t = collage(2)
    single(t.slots[0])
    t.transitions = [ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51)]
    p, report = convert.to_project(t)
    assert report == []
    assert [x["name"] for x in sequence(p)["video_tracks"]] == ["Slots", "Box 0", "Box 1"] and slot_clips(p) == []  # V1 is empty
    b0, b1 = box_tracks(p)
    shot, tile = b1["items"]  # box 1 is the top box: the shot and its tile share the track
    assert (shot["start"], tile["start"]) == (0, convert.tk(45)) and shot["item"] != tile["item"]
    assert [(g["from"], g["to"], g["effect"]["effect"]) for g in b1["transitions"]] == [(shot["id"], tile["id"], "cross_dissolve")]
    assert b0["transitions"] == []  # box 0 has no transition: it runs under the one on box 1
    first = b0["items"][0]  # box 0 starts with the window (frame 39) instead of the cut (45), on the frames it would show at the cut
    assert (first["start"], first["duration"], first["source_in"]) == (convert.tk(39), convert.tk(51), 0)
    assert (shot["source_in"], tile["source_in"]) == (0, convert.tk(6))  # the transition's own handles are unchanged
    assert convert.rendered_label(t, report).transitions[0].type.value == "cross_dissolve"


def test_a_collage_into_a_shot_keeps_the_lower_boxes_to_the_end_of_the_transition():
    t = collage(2)
    single(t.slots[1])
    t.transitions = [ir.Transition(after_slot="s01", type="push", start=39, end=51, params={"direction": "From East"})]
    p, report = convert.to_project(t)
    assert report == []
    b0, b1 = box_tracks(p)
    tile, shot = b1["items"]
    assert [(g["from"], g["to"]) for g in b1["transitions"]] == [(tile["id"], shot["id"])] and shot["start"] == convert.tk(45)
    assert (b0["items"][0]["start"], b0["items"][0]["duration"]) == (0, convert.tk(51))  # box 0 plays 6 frames past the cut
    assert (b1["items"][0]["duration"], shot["source_in"]) == (convert.tk(45), convert.tk(6))


def test_a_shot_between_two_collages_with_different_top_boxes_keeps_one_transition():
    t = collage(3)
    single(t.slots[1])
    t.slots[2].layout_boxes = [*t.slots[2].layout_boxes, ir.Box(x=0.5, y=0, w=0.5, h=0.25)]  # box 2 is the top box here
    t.slots[2].tiles = [ir.Tile(box=0), ir.Tile(box=1), ir.Tile(box=2)]
    t.transitions = [ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51),
                     ir.Transition(after_slot="s02", type="cross_dissolve", start=84, end=96)]
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("transition", "s02", convert.LOSS_MIXED)]
    assert sum(len(x["transitions"]) for x in sequence(p)["video_tracks"]) == 1  # the first one, on box 1
    label = convert.rendered_label(t, report)
    assert [(x.type.value, x.start, x.end) for x in label.transitions] == [("cross_dissolve", 39, 51), ("cut", 90, 90)]


def blur_slot(boxes=None, raw=None) -> ir.Template:
    t = collage(2, tiles=[ir.Tile(box=0)])
    for s in t.slots:
        s.layout = ir.F[ir.Layout](value="blur_fill", raw=raw)
        s.layout_boxes = boxes or [ir.Box(x=0, y=0.32, w=1, h=0.36)]
        s.tiles = [ir.Tile(box=0)]
    return t


def test_blur_fill_is_the_same_shot_blurred_under_the_sharp_box():
    t = blur_slot(raw={"blur": 60})
    p, report = convert.to_project(t)
    assert report == []
    v1, (box,) = slot_clips(p), box_tracks(p)
    assert len(v1) == 2 and len(box["items"]) == 2  # a background clip and a box clip per slot
    bg, sharp = v1[0], box["items"][0]
    assert bg["item"] == sharp["item"] and (bg["start"], bg["duration"]) == (sharp["start"], sharp["duration"])  # the same frames
    blur = bg["effects"][-1]
    assert blur["effect"] == "gaussian_blur" and blur["params"]["blurriness"] == convert.P("Float", 60.0)  # the reader's radius
    assert [e["effect"] for e in sharp["effects"]] == ["motion", "opacity", "time_remap", "crop"]  # the box clip is cropped to the box, not blurred
    assert bg["effects"][0]["params"]["scale"] == convert.P("Float", 100.0)  # filling the frame: scale 1 on a frame-sized canvas
    assert convert.rendered_label(t, report).slots[0].layout.value == "blur_fill"  # nothing dropped
    p, _ = convert.to_project(blur_slot())
    assert slot_clips(p)[0]["effects"][-1]["params"]["blurriness"] == convert.P("Float", convert.BLUR_FILL)  # no radius from the reader


def test_two_blur_fill_slots_dissolve_their_backgrounds_with_their_boxes():
    t = blur_slot()
    t.transitions = [ir.Transition(after_slot="s01", type="cross_dissolve", start=39, end=51)]
    p, report = convert.to_project(t)
    assert report == []
    v1, (box,) = sequence(p)["video_tracks"][0], box_tracks(p)
    assert [(g["from"], g["to"]) for g in v1["transitions"]] == [(v1["items"][0]["id"], v1["items"][1]["id"])]
    assert len(box["transitions"]) == 1


def test_unusable_boxes_fall_back_to_a_single_shot_and_the_label_follows():
    t = collage(5)
    t.slots[0].layout_boxes[1] = ir.Box(x=0.5, y=0.5, w=0.6, h=0.5)  # runs off the frame
    t.slots[1].layout_boxes = []
    t.slots[2].tiles = [ir.Tile(box=0), ir.Tile(box=0)]
    t.slots[3].layout = ir.F[ir.Layout](value="single")  # boxes on a single layout
    t.slots[4].layout = ir.F[ir.Layout](value="blur_fill")  # drawn, with its first box's shot blurred on V1
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("tiles", "s01", convert.LOSS_BAD_BOX), ("tiles", "s02", convert.LOSS_NO_BOXES), ("tiles", "s03", convert.LOSS_BAD_TILES),
        ("tiles", "s04", convert.LOSS_BOXES_SINGLE)]
    assert len(slot_clips(p)) == 5  # slots 1 to 4 are single clips on V1, slot 5 is the blurred background
    label = convert.rendered_label(t, report)
    assert [(x.layout.value, x.layout_boxes, x.tiles) for x in label.slots[:4]] == [("single", [], [])] * 4
    assert label.slots[4].layout.value == "blur_fill" and len(label.slots[4].layout_boxes) == 2  # nothing lost


def test_motion_inside_a_box():
    t = collage(1)
    t.slots[0].tiles = [ir.Tile(box=0, reverse=True, speed=[(0.0, 2.0)], freeze=[(0, 5)]),
                        ir.Tile(box=1, camera="zoom_in", camera_path=[ir.Key(frame=0, box=ir.Box(x=0, y=0, w=0.5, h=0.5))])]
    t.slots[0].speed = [(0.0, 3.0)]  # on the slot of a collage: belongs on the tiles
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("speed", "s01", convert.LOSS_SLOT_LEVEL)]  # the camera is drawn now
    assert [(c["reverse"] if "reverse" in c else False, c["speed"]) for c in box_tracks(p)[0]["items"]] == [(False, 1.0), (True, 2.0)]
    label = convert.rendered_label(t, report)
    assert label.slots[0].speed == [(0.0, 1.0)] and label.slots[0].tiles[1].camera == "zoom_in" and label.slots[0].tiles[1].camera_path
    assert label.slots[0].tiles[0].reverse  # drawn, so kept


def test_camera_inside_a_box_keys_scale_position_and_crop():
    t = collage(1)  # box 1 is the right half-height box of a 1080 x 1920 frame; its canvas is frame-sized
    full, tight = ir.Box(x=0, y=0, w=1, h=1), ir.Box(x=0.25, y=0.25, w=0.5, h=0.5)
    t.slots[0].tiles = [ir.Tile(box=0), ir.Tile(box=1, camera="zoom_in", camera_path=[ir.Key(frame=0, box=full), ir.Key(frame=44, box=tight)])]
    p, report = convert.to_project(t)
    assert report == []
    c = box_tracks(p)[1]["items"][0]
    fx = c["effects"]
    assert [e["effect"] for e in fx[:4]] == ["motion", "opacity", "time_remap", "crop"]  # crop sits before any clip effect
    scale = fx[0]["params"]["scale"]["keyframes"]
    assert len(scale) == 45 and scale[0]["value"] == {"Float": 50.0} and scale[-1]["value"] == {"Float": 100.0}  # zoom 1 to 2 over the slot
    left = fx[3]["params"]["left"]["keyframes"]
    assert left[0]["value"] == {"Float": 0.0} and left[-1]["value"] == {"Float": 25.0}  # the window closes in to the centre half
    assert fx[3]["params"]["top"]["keyframes"][-1]["value"] == {"Float": 25.0}
    assert fx[0]["params"]["position"]["keyframes"][-1]["value"]["Vec2"] == {"x": 810.0, "y": 960.0}  # the box centre
    assert "keyframes" not in box_tracks(p)[0]["items"][0]["effects"][0]["params"]["scale"]  # box 0 has no camera: nothing keyed


def test_shake_inside_a_box_moves_the_picture_and_leaves_the_scale():
    t = collage(1)
    t.slots[0].tiles = [ir.Tile(box=0), ir.Tile(box=1, shake_windows=[ir.ShakeWindow(start=10, end=20, amp=0.02, hz=4)])]
    p, report = convert.to_project(t)
    assert report == []
    prm = box_tracks(p)[1]["items"][0]["effects"][0]["params"]
    assert len(prm["position"]["keyframes"]) == 45 and {k["value"]["Float"] for k in prm["scale"]["keyframes"]} == {50.0}
    xs = [k["value"]["Vec2"]["x"] for k in prm["position"]["keyframes"]]
    assert xs[:10] == [810.0] * 10 and xs[20:] == [810.0] * 25 and max(abs(x - 810.0) for x in xs[10:20]) > 2  # only inside the window


def test_a_rotating_camera_inside_a_box_is_reported_and_the_label_drops_the_rotation():
    t = collage(1)
    full = ir.Box(x=0, y=0, w=1, h=1)
    t.slots[0].tiles = [ir.Tile(box=0), ir.Tile(box=1, camera="other", camera_path=[ir.Key(frame=0, box=full), ir.Key(frame=44, box=full, rotation=20)])]
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("camera_rotation", "s01:1", convert.LOSS_TILE_ROTATION)]
    assert [k.rotation for k in convert.rendered_label(t, report).slots[0].tiles[1].camera_path] == [0.0, 0.0]


def shape_params(p: dict, name: str) -> dict:
    track = next(x for x in sequence(p)["video_tracks"] if x["name"] == name)
    return track["items"][0]["effects"][-1]["params"]


def test_overlays_are_shape_layers_on_their_box_path():
    k = lambda f, x, w: ir.Key(frame=f, box=ir.Box(x=x, y=0.4, w=w, h=0.1))  # noqa: E731
    t = template(overlays=[
        ir.Overlay(id="o01", kind="shape", start=10, end=40, keys=[k(10, 0.1, 0.8)]),
        ir.Overlay(id="o02", kind="frame", start=0, end=50, keys=[k(0, 0.0, 1.0)]),
        ir.Overlay(id="o03", kind="progress_bar", start=20, end=80, keys=[k(20, 0.1, 0.8)]),
        ir.Overlay(id="o04", kind="shape", start=0, end=60, keys=[k(0, 0.0, 0.5), k(60, 0.5, 0.5)]),
        ir.Overlay(id="o05", kind="sticker", start=0, end=30, keys=[k(0, 0.0, 0.5)]),
        ir.Overlay(id="o06", kind="shape", start=0, end=30)])
    p, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("overlay", "o05", convert.LOSS_NO_ASSET), ("overlay", "o06", convert.LOSS_NO_OVERLAY_KEYS)]
    w, h = 1080, 1920
    a = shape_params(p, "Overlay o01")
    assert (a["size"], a["position"], a["fill"], a["stroke"]) == (
        convert.P("Vec2", {"x": 0.8 * w, "y": 0.1 * h}), convert.P("Vec2", {"x": 0.5 * w, "y": 0.45 * h}), convert.P("Bool", True), convert.P("Bool", False))
    b = shape_params(p, "Overlay o02")
    assert (b["fill"], b["stroke"]) == (convert.P("Bool", False), convert.P("Bool", True)) and b["stroke_width"]["value"]["Float"] >= 2
    c = shape_params(p, "Overlay o03")  # one key: the bar grows from nothing to its box over 60 frames
    assert [(f["time"], f["value"]["Vec2"]["x"]) for f in c["size"]["keyframes"]] == [(0, 0.0), (convert.tk(60), 0.8 * w)]
    assert [f["value"]["Vec2"]["x"] for f in c["position"]["keyframes"]] == [0.1 * w, 0.5 * w]  # the left edge stays put
    d = shape_params(p, "Overlay o04")  # two keys: it moves
    assert [f["value"]["Vec2"]["x"] for f in d["position"]["keyframes"]] == [0.25 * w, 0.75 * w]
    label = convert.rendered_label(t, report)
    assert [o.id for o in label.overlays] == ["o01", "o02", "o03", "o04"]


def with_text(**kw) -> ir.Template:
    return template(texts=[ir.TextEvent(id="t01", start=10, end=70, text="HELLO", keys=[KEY], **kw)])


def fake_clip(tmp_path, monkeypatch):
    clip = tmp_path / "ec_clip.mov"
    clip.write_bytes(b"x")
    monkeypatch.setattr(convert.ec, "available", lambda: True)
    monkeypatch.setattr(convert.ec, "text_clip", lambda *a, **k: clip)
    monkeypatch.setattr(convert.ec, "generator_clip", lambda *a, **k: clip)
    return clip


def test_text_presets_without_effectcraft_are_reported():
    p, report = convert.to_project(with_text(anim_in="typewriter", anim_out="fadeOut"))
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("text_preset", "t01:in", convert.LOSS_NO_EC)]  # the fade is keyed natively
    label = convert.rendered_label(with_text(anim_in="typewriter", anim_out="fadeOut"), report)
    assert label.texts[0].anim_in.value == "none" and label.texts[0].anim_out.value == "fadeOut"


def test_a_text_preset_is_an_effectcraft_clip_in_place_of_the_text_layer(tmp_path, monkeypatch):
    clip = fake_clip(tmp_path, monkeypatch)
    t = with_text(anim_in="typewriter", anim_out="wipeOutToRight", anim_in_frames=6, anim_out_frames=30)
    p, report = convert.to_project(t, effectcraft=tmp_path)
    track = next(x for x in sequence(p)["video_tracks"] if x["name"] == "Text t01")
    c = track["items"][0]
    assert (c["start"], c["duration"]) == (convert.tk(10), convert.tk(60))
    m = p["items"][str(c["item"])]["kind"]["Media"]
    assert m["media"] == {"File": {"path": str(clip.resolve())}} and m["info"]["video"]["has_alpha"]
    assert not any("graphic_text" in e["effect"] for e in c["effects"])
    # the typewriter runs its own 60 frames, not the template's 6; the wipe runs its own 30, as asked
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("text_preset_timing", "t01:in", convert.LOSS_PRESET_TIMING)]
    label = convert.rendered_label(t, report)
    assert (label.texts[0].anim_in_frames, label.texts[0].anim_out_frames) == (60, 30)


def test_text_presets_that_cannot_go_through_effectcraft(tmp_path, monkeypatch):
    fake_clip(tmp_path, monkeypatch)
    moving = ir.TextEvent(id="t01", start=10, end=70, text="HELLO", keys=[KEY, ir.Key(frame=40, box=BOX)], anim_in="typewriter")
    why = lambda t: [r["reason"] for r in convert.to_project(t, effectcraft=tmp_path)[1]]  # noqa: E731
    assert why(template(texts=[moving])) == [convert.LOSS_PRESET_PATH]
    assert why(with_text(anim_in="fadeOut")) == [convert.LOSS_PRESET_SIDE]  # an out preset on the in side
    monkeypatch.setattr(convert, "capability", lambda: {("text_preset", "typewriter"): {"renders": False}})
    assert why(with_text(anim_in="typewriter")) == [convert.LOSS_NOT_RENDERING]
    monkeypatch.setattr(convert.ec, "text_clip", lambda *a, **k: None)
    monkeypatch.setattr(convert, "capability", lambda: {})
    assert why(with_text(anim_in="typewriter")) == [convert.LOSS_EC_FAILED]
    p = convert.to_project(with_text(anim_in="typewriter"), effectcraft=tmp_path)[0]  # the text is still drawn, without the preset
    assert any("graphic_text" in e["effect"] for x in sequence(p)["video_tracks"] if x["name"] == "Text t01" for e in x["items"][0]["effects"])


def test_generated_looks_are_screened_over_the_shots_and_filters_are_reported(tmp_path, monkeypatch):
    fake_clip(tmp_path, monkeypatch)
    t = template(effects=[ir.Effect(id="e01", type="ec.generate.lensflare", start=10, end=40, strength=0.5, params={"foo": 1}),
                          ir.Effect(id="e02", type="ec.stylize.glow", start=10, end=40)])
    p, report = convert.to_project(t, effectcraft=tmp_path)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [
        ("effect_param", "e01:foo", convert.LOSS_NO_EFFECT_PARAM), ("effect", "e02", convert.LOSS_FILTER)]
    c = next(x for x in sequence(p)["video_tracks"] if x["name"] == "Fx e01")["items"][0]
    assert (c["start"], c["duration"]) == (convert.tk(10), convert.tk(30))
    assert c["effects"][1]["params"]["blend"] == convert.P("Choice", 8) and c["effects"][1]["params"]["opacity"] == convert.P("Float", 50.0)
    assert [r["reason"] for r in convert.to_project(t)[1]][-2:] == [convert.LOSS_NO_EC, convert.LOSS_FILTER]  # without EffectCraft


def spread_of(points):
    xs, ys = zip(*points)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(xs) - min(xs), max(ys) - min(ys)


def test_mask_polygon_gives_the_centre_and_size_it_was_asked_for():
    m = ir.Mask(shape="circle", center=(0.4, 0.6), size=(0.5, 0.25))
    assert spread_of(convert.mask_polygon(m, 0, 1080, 1920)) == pytest.approx((0.4, 0.6, 0.5, 0.25), abs=1e-3)
    r = ir.Mask(shape="rounded_rect", center=(0.5, 0.5), size=(0.4, 0.2), radius=0.1)
    assert spread_of(convert.mask_polygon(r, 0, 1080, 1920)) == pytest.approx((0.5, 0.5, 0.4, 0.2), abs=1e-3)
    turned = r.model_copy(update={"rotation": 90.0})  # a quarter turn swaps the sides in pixels
    assert spread_of(convert.mask_polygon(turned, 0, 1000, 1000))[2:] == pytest.approx((0.2, 0.4), abs=1e-3)
    band = ir.Mask(shape="band", center=(0.5, 0.5), size=(1.0, 0.2))
    ys = [y for _, y in convert.mask_polygon(band, 0, 1080, 1920)]
    assert (min(ys), max(ys)) == pytest.approx((0.4, 0.6), abs=1e-3)
    above = convert.mask_polygon(ir.Mask(shape="linear", center=(0.5, 0.5)), 0, 1080, 1920)
    assert max(y for _, y in above) == pytest.approx(0.5, abs=1e-3) and min(y for _, y in above) < 0
    assert convert.mask_polygon(ir.Mask(shape="circle", center=(0.5, 0.5)), 0, 1080, 1920) is None  # no size: nothing to draw


def test_a_moving_parametric_mask_is_interpolated_between_its_keys():
    m = ir.Mask(shape="circle", center=(0.2, 0.5), size=(0.2, 0.2), keys=[(10, (0.2, 0.5), (0.2, 0.2), 0.0), (30, (0.6, 0.5), (0.4, 0.2), 0.0)])
    at = lambda f: spread_of(convert.mask_polygon(m, f, 1000, 1000))  # noqa: E731
    assert at(20) == pytest.approx((0.4, 0.5, 0.3, 0.2), abs=1e-3)
    assert at(0) == pytest.approx(at(10)) and at(99) == pytest.approx(at(30))


def test_a_picture_overlay_is_drawn_from_its_own_fields():
    keys = [ir.Key(frame=10, box=ir.Box(x=0.1, y=0.1, w=0.5, h=0.5)), ir.Key(frame=40, box=ir.Box(x=0.4, y=0.1, w=0.5, h=0.5))]
    mask = ir.Mask(shape="circle", center=(0.35, 0.35), size=(0.3, 0.2))
    t = template(overlays=[ir.Overlay(id="o01", kind="picture", start=10, end=45, keys=keys, masks=[mask])])
    proj, report = convert.to_project(t)
    assert report == [] and convert.media_overlays(t) == t.overlays
    clip = next(tr for tr in sequence(proj)["video_tracks"] if tr["name"] == "Overlay o01")["items"][0]
    motion = clip["effects"][0]["params"]
    assert [k["time"] for k in motion["position"]["keyframes"]] == [0, convert.tk(30)]
    pos, s = motion["position"]["value"]["Vec2"], motion["scale"]["value"]["Float"] / 100
    verts = clip["effects"][1]["masks"][0]["path"]["value"]["Path"]["vertices"]  # the source is the 1080 x 1920 canvas
    on_frame = [(((v["p"]["x"] - 540) * s + pos["x"]) / 1080, ((v["p"]["y"] - 960) * s + pos["y"]) / 1920) for v in verts]
    assert spread_of(on_frame) == pytest.approx((0.35, 0.35, 0.3, 0.2), abs=1e-3)


def test_a_picture_fill_index_and_blend_are_used():
    k = ir.Key(frame=0, box=ir.Box(x=0.1, y=0.1, w=0.5, h=0.5))
    t = template(overlays=[ir.Overlay(id="o01", kind="picture", fill=0, blend="screen", start=0, end=45, keys=[k])])
    proj, _ = convert.to_project(t)
    tracks = {tr["name"]: tr["items"] for tr in sequence(proj)["video_tracks"]}
    clip = tracks["Overlay o01"][0]
    assert clip["effects"][1]["params"]["blend"] == convert.P("Choice", convert.BLEND_INDEX["screen"])
    assert proj["items"][str(clip["item"])]["kind"]["Media"]["media"] == {"Generator": {"ColorMatte": {"color": [*convert.asset_colour("check", 0), 1.0]}}}


def test_a_picture_with_no_keys_or_a_shapeless_mask_is_reported():
    t = template(overlays=[ir.Overlay(id="o01", kind="picture", start=0, end=45),
                           ir.Overlay(id="o02", kind="picture", start=0, end=45, keys=[KEY], masks=[ir.Mask(shape="circle")])])
    _, report = convert.to_project(t)
    assert rows(report) == {("overlay", "o01"), ("mask", "o02:0")}
    label = convert.rendered_label(t, report)
    assert [o.id for o in label.overlays] == ["o02"] and label.overlays[0].masks == []
