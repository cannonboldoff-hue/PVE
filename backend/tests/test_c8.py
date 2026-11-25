"""C8: what the converter must not write silently (settings that draw nothing, unmeasured fonts) and the pieces added after."""
import pytest

from app import convert, ir


def _template(**kw) -> ir.Template:
    return ir.Template(v=1, key="k", n_frames=60, narrative={"source": {"width": 270, "height": 480}},
                       slots=[ir.Slot(id="s01", start=0, end=30), ir.Slot(id="s02", start=30, end=60)], **kw)


def _text(font="Arial", **style) -> ir.TextEvent:
    return ir.TextEvent(id="t01", start=0, end=30, text="Hi", keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.2))],
                        style=ir.TextStyle(font=font, **style))


def test_a_setting_measured_to_draw_nothing_is_dropped_with_its_own_reason(monkeypatch):
    flat = {("effect_param", "lumetri.hdr_white"): {"renders": False}, ("effect_param", "lumetri.hsl_hue"): {"renders": False}}
    monkeypatch.setattr(convert, "capability", lambda: flat)  # a future measure that finds a setting flat
    e = ir.Effect(id="e01", type=ir.F[ir.EffectType](value="lumetri"), start=0, end=30, params={"hdr_white": 10.0, "hsl_hue": 5.0, "temperature": 20.0})
    params, dropped = convert.effect_params(e, 270, 480)
    assert sorted(dropped) == ["hdr_white", "hsl_hue"]
    assert "temperature" in params and "hdr_white" not in params and "hsl_hue" not in params
    _, report = convert.to_project(_template(effects=[e]))
    rows = {r["id"]: r["reason"] for r in report if r["kind"] == "effect_param"}
    assert rows == {"e01:hdr_white": convert.LOSS_PARAM_FLAT, "e01:hsl_hue": convert.LOSS_PARAM_FLAT}


def test_a_setting_the_user_decided_draws_is_written():
    e = ir.Effect(id="e01", type=ir.F[ir.EffectType](value="lumetri"), start=0, end=30, params={"hdr_white": 10.0, "hsl_hue": 5.0})
    params, dropped = convert.effect_params(e, 270, 480)  # measured flat in 2026-11, assumed to draw since: nothing is dropped
    assert dropped == [] and {"hdr_white", "hsl_hue"} <= set(params)


def test_a_setting_that_does_not_exist_keeps_the_old_reason():
    e = ir.Effect(id="e01", type=ir.F[ir.EffectType](value="lumetri"), start=0, end=30, params={"no_such_setting": 1.0})
    _, report = convert.to_project(_template(effects=[e]))
    assert [(r["id"], r["reason"]) for r in report if r["kind"] == "effect_param"] == [("e01:no_such_setting", convert.LOSS_NO_EFFECT_PARAM)]


def test_bold_is_faux_bold_and_a_plain_style_asks_for_nothing():
    assert convert.style_params(ir.TextStyle(), 480) == {}
    assert convert.style_params(ir.TextStyle(bold=True), 480) == {"faux_bold": convert.P("Bool", True)}
    assert ir.expand(ir.compact(_template(texts=[_text(bold=True)]))).texts[0].style.bold is True


def test_a_font_outside_the_measured_list_is_reported_and_the_label_falls_back_to_inter():
    for font in convert.KNOWN_FONTS:
        _, report = convert.to_project(_template(texts=[_text(font)]))
        assert not [r for r in report if r["kind"] == "text_font"], font
    t = _template(texts=[_text("Comic Sans MS")])
    _, report = convert.to_project(t)
    assert [(r["id"], r["value"], r["reason"]) for r in report if r["kind"] == "text_font"] == [("t01", "Comic Sans MS", convert.LOSS_FONT)]
    assert convert.rendered_label(t, report).texts[0].style.font == "Inter"


def test_a_smooth_speed_ramp_is_cut_into_short_pieces_whose_source_frames_add_up():
    s = ir.Slot(id="s01", start=0, end=30, speed=[(0.0, 1.0), (1.0, 2.0)], speed_ramp=True)
    pieces, end = convert.slot_pieces(s, 0, {"speed"})
    assert [(p["a"], p["b"]) for p in pieces] == [(i, i + convert.RAMP_STEP) for i in range(0, 30, convert.RAMP_STEP)]
    # linear 1x at frame 0 to 2x at frame 30, last point holds: a piece uses the factor at its middle, so its source span is exact
    assert [round(p["speed"], 6) for p in pieces[:3]] == [1.05, 1.15, 1.25]
    assert all(p["src"] == pytest.approx(sum((q["b"] - q["a"]) * q["speed"] for q in pieces[:i])) for i, p in enumerate(pieces))
    assert end == pytest.approx(45.0)  # the integral of 1 + x/30 over 30 frames, exactly: each piece's middle factor is the piece's mean


def test_without_speed_ramp_the_speed_points_still_step():
    s = ir.Slot(id="s01", start=0, end=30, speed=[(0.0, 1.0), (0.5, 2.0)])
    pieces, end = convert.slot_pieces(s, 0, {"speed"})
    assert [(p["a"], p["b"], p["speed"]) for p in pieces] == [(0, 15, 1.0), (15, 30, 2.0)] and end == 45.0


def test_a_freeze_frame_with_a_title_holds_one_source_frame_under_a_title_with_the_same_window():
    t = _template(texts=[ir.TextEvent(id="t01", start=45, end=49, text="WAIT", role="title", keys=[ir.Key(frame=45, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.2))])])
    t.slots[0].freeze = [(5, 9)]  # slot frames, slot 1 starts at 0: absolute 5..9
    t.slots[1].freeze = [(15, 19)]  # slot 2 starts at 30: absolute 45..49, where the title is
    p, report = convert.to_project(t)
    assert report == []
    seq = next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    clips = seq["video_tracks"][0]["items"]
    held = [c for c in clips if "frame_hold" in c]
    assert [(c["start"], c["duration"], c["frame_hold"]) for c in held] == [
        (convert.tk(5), convert.tk(9) - convert.tk(5), convert.tk(5)), (convert.tk(45), convert.tk(49) - convert.tk(45), convert.tk(15))]
    title = next(tr for tr in seq["video_tracks"] if tr["name"] == "Text t01")["items"][0]
    assert (title["start"], title["duration"]) == (held[1]["start"], held[1]["duration"])


def _png(path, w=8, h=4, rgba=(255, 0, 0, 255)):
    """A solid-colour RGBA PNG, written by hand so the test needs no image library."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return path


def _sticker(asset="star", **kw) -> ir.Overlay:
    return ir.Overlay(id="o01", kind="sticker", start=10, end=40, asset=asset, keys=[ir.Key(frame=10, box=ir.Box(x=0.1, y=0.2, w=0.4, h=0.2))], **kw)


def test_a_sticker_is_an_image_clip_scaled_to_its_box_and_centred_on_it(tmp_path, monkeypatch):
    monkeypatch.setattr(convert, "STICKER_DIR", tmp_path)
    _png(tmp_path / "star.png", 8, 4)
    assert convert.stickers() == {"star": tmp_path / "star.png"} and convert.png_size(tmp_path / "star.png") == (8, 4)
    p, report = convert.to_project(_template(overlays=[_sticker()]))
    assert report == []
    seq = next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    c = next(tr for tr in seq["video_tracks"] if tr["name"] == "Overlay o01")["items"][0]
    prm = c["effects"][0]["params"]
    assert (c["start"], c["duration"]) == (convert.tk(10), convert.tk(40) - convert.tk(10))
    assert prm["anchor"] == convert.P("Vec2", {"x": 4.0, "y": 2.0})  # the picture's own centre, in its pixels
    pos = prm["position"]["value"]["Vec2"]
    assert (pos["x"], pos["y"]) == pytest.approx((81.0, 144.0))  # box centre in frame pixels: (0.1 + 0.2) * 270, (0.2 + 0.1) * 480
    assert prm["scale"] == convert.P("Float", round(0.2 * 480 / 4 * 100, 4))  # the picture's height becomes the box height


def test_a_sticker_with_no_or_unknown_asset_is_reported_and_leaves_the_label(tmp_path, monkeypatch):
    monkeypatch.setattr(convert, "STICKER_DIR", tmp_path)
    for asset, reason in (("", convert.LOSS_NO_ASSET), ("nope", convert.LOSS_BAD_ASSET)):
        t = _template(overlays=[_sticker(asset)])
        _, report = convert.to_project(t)
        assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("overlay", "o01", reason)]
        assert convert.rendered_label(t, report).overlays == []


def test_the_sticker_asset_survives_the_compact_form():
    t = _template(overlays=[_sticker("heart")])
    assert ir.expand(ir.compact(t)).overlays[0].asset == "heart"
    assert "asset" not in ir.compact(_template(overlays=[_sticker("")]))["overlays"][0]


@pytest.mark.render
def test_a_sticker_draws_inside_its_window_only(tmp_path, monkeypatch):
    from tools import render_check as rc
    monkeypatch.setattr(convert, "STICKER_DIR", tmp_path / "stickers")
    (tmp_path / "stickers").mkdir()
    _png(tmp_path / "stickers" / "star.png", 64, 64)
    base = rc.render(rc.project(rc.template()), tmp_path / "base")
    t = rc.template()
    t.overlays = [ir.Overlay(id="o01", kind="sticker", start=10, end=40, asset="star", keys=[ir.Key(frame=10, box=ir.Box(x=0.3, y=0.3, w=0.4, h=0.2))])]
    d = rc.diff(rc.render(rc.project(t), tmp_path / "stk"), base)
    assert d[10:40].max() > rc.THIN and max(d[:10].max(), d[40:].max()) < rc.SAME  # measured 2026-11-25: inside 9.5, outside 0.0006


# C8 H6: every value of a vocabulary that decides how something is drawn is accounted for. "row" = a converter row in docs/capability.json;
# anything else says where it is drawn. A new value in ir.py fails here until someone says how it is drawn.
ACCOUNTED = {
    "OverlayKind": ("overlay", {"sticker": "row", "emoji": "row", "shape": "row", "frame": "row", "progress_bar": "row", "logo": "row", "other": "label"}),
    "LayerKind": ("layer", {"shape_mask": "convert.layer_kind", "cutout": "convert.layer_kind", "moving_layer": "convert.layer_kind", "other": "label"}),
    "Layout": ("tiles", {"single": "slot", "blur_fill": "convert blur_fill", "letterbox": "label", "split_h": "tiles", "split_v": "tiles", "collage": "tiles",
                         "pip": "tiles", "other": "label"}),
    "CameraMove": ("camera", {"static": "slot", "zoom_in": "camera_path", "zoom_out": "camera_path", "pan_left": "camera_path", "pan_right": "camera_path",
                              "tilt_up": "camera_path", "tilt_down": "camera_path", "handheld": "shake", "shake": "shake", "other": "label"}),
}


def test_every_drawing_vocabulary_value_is_accounted_for():
    import json
    from typing import get_args
    rows = {(r["field"], r["id"]) for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")) if r.get("via", "converter") == "converter"}
    for name, (field, how) in ACCOUNTED.items():
        assert set(how) == set(get_args(getattr(ir, name))), name
        assert all((field, v) in rows for v, w in how.items() if w == "row"), name


def test_every_vocabulary_row_has_a_way_into_the_template_and_a_writer():
    """The user's rule (2026-11-25): the converter writes everything the model can name, drew false or not."""
    import json
    from typing import get_args
    voc = json.loads((convert.CAPABILITY.parent / "vocabulary.json").read_text(encoding="utf-8"))
    effects, cat = set(get_args(ir.EffectType)), convert.effect_catalogue()
    rows = {(r["field"], r["id"]) for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")) if r.get("via", "converter") == "converter"}
    layer = {"text": "graphic_text", "shape": "graphic_shape", "motion": "motion", "time_remap": "time_remap"}
    bad = []
    for r in voc:
        f, i = r["field"], r["id"]
        if f == "effect":
            ok = i in effects
        elif f in layer:  # "text.kerning" or "text.align=Center": a setting of the layer, written from TextEvent.params / Overlay.params / Slot.clip_params
            ok = i.partition(".")[2].split("=")[0] in cat.get(layer[f], {})
        elif f == "opacity":  # the clip's own opacity setting: Slot.clip_params["opacity.opacity"]
            ok = i.partition(".")[2] in cat.get("opacity", {})
        elif f == "keyed_param":  # keys on opacity: Key.opacity
            ok = "opacity" in ir.Key.model_fields
        elif f in ("param", "effect_param") and r["engine"] == "fc":
            eff, _, name = i.partition(".")
            ok = eff in effects and cat.get(eff, {}).get(name.split("=")[0], {}).get("type") in ("float", "angle", "choice", "bool", "color", "point", "wheel", "curve")
        elif f in ("param", "effect_param"):
            from app import ec
            eff = i[: -len(r["spec"]["id"]) - 1] if "spec" in r else i
            ok = eff in effects and r["spec"]["id"] in ec.catalogue().get(eff, {})
        else:
            ok = (f, i) in rows
        if not ok:
            bad.append((r["engine"], f, i))
    assert bad == []


def test_any_text_shape_and_clip_setting_the_vocabulary_names_is_written():
    tx = _text()
    tx.params = {"kerning": True, "ligatures": False, "strikethrough": True, "box_height": 120.0, "shadow_angle": 45.0, "align": "Justify", "stroke_type": "Inner", "nonsense": 1}
    t = _template(texts=[tx],
                  overlays=[ir.Overlay(id="o01", kind="shape", start=0, end=30, keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.1, w=0.3, h=0.2))],
                                       params={"corner_radius": 20.0, "stroke_width": 4.0, "stroke": True, "shape": "Path", "bogus": 1})])
    t.slots[0].clip_params = {"motion.anti_flicker": 0.5, "motion.uniform_scale": False, "time_remap.speed": 100.0, "motion.bogus": 1, "other.x": 1}
    p, report = convert.to_project(t)
    seq = next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    text = next(tr for tr in seq["video_tracks"] if tr["name"] == "Text t01")["items"][0]["effects"][-1]["params"]
    assert text["kerning"] == convert.P("Bool", True) and text["ligatures"] == convert.P("Bool", False) and text["strikethrough"] == convert.P("Bool", True)
    assert text["box_height"] == convert.P("Float", 120.0) and text["shadow_angle"] == convert.P("Float", 45.0)
    opts = convert.effect_catalogue()["graphic_text"]
    assert text["align"] == convert.P("Choice", opts["align"]["options"].index("Justify"))  # by FilmCraft's own option order
    assert text["stroke_type"] == convert.P("Choice", opts["stroke_type"]["options"].index("Inner"))
    shape = next(tr for tr in seq["video_tracks"] if tr["name"] == "Overlay o01")["items"][0]["effects"][-1]["params"]
    assert shape["corner_radius"] == convert.P("Float", 20.0) and shape["stroke"] == convert.P("Bool", True) and shape["shape"]["value"]["Choice"] == convert.effect_catalogue()["graphic_shape"]["shape"]["options"].index("Path")
    first = seq["video_tracks"][0]["items"][0]["effects"]
    assert first[0]["params"]["anti_flicker"] == convert.P("Float", 0.5) and first[0]["params"]["uniform_scale"] == convert.P("Bool", False)
    assert first[2]["params"]["speed"] == convert.P("Float", 100.0)
    assert sorted((r["kind"], r["id"]) for r in report) == [("clip_param", "s01:motion.bogus"), ("clip_param", "s01:other.x"), ("overlay_param", "o01:bogus"), ("text_param", "t01:nonsense")]
    label = convert.rendered_label(t, report)
    assert "nonsense" not in label.texts[0].params and "bogus" not in label.overlays[0].params and set(label.slots[0].clip_params) == {"motion.anti_flicker", "motion.uniform_scale", "time_remap.speed"}
