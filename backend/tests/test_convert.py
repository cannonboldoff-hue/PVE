"""The shared core: colours per asset, the loss report, the rendered label and the slots-only switch.

Hand-built templates with exact ground truth. Rendering is in test_render_ids.py (`pytest -m render`)."""
import colorsys
import json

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
    s.layout, s.layout_boxes = ir.F[ir.Layout](value="split_v"), [BOX, BOX]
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
        s.layout_boxes, s.tiles = [BOX, BOX], [ir.Tile(box=0), ir.Tile(box=1)]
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
    assert not convert.drawn("overlay", "shape")  # no writer yet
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
    assert [i for i in convert.EFFECTS if i not in convert.EFFECT_PRIMARY] == [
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
