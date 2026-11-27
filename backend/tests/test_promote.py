"""C4: what a template can ask for beyond the model's first vocabulary (effect parameters, blend, masks, text styling, easing, keys,
EffectCraft looks). Each part is checked on hand-built templates with exact expected values; the render tests are in
test_convert_render.py and tests/test_render_ids.py."""
import json

import pytest

from app import convert, ec, export, ir
from tools import engine_inventory as inv
from tools import render_check as rc

F = ir.F


def effect(type_: str, **params) -> ir.Effect:
    return ir.Effect(id="e01", type=type_, start=10, end=40, params=params)


def test_coerce_clamps_a_number_to_the_parameters_range():
    info = {"type": "float", "min": 0.0, "max": 100.0}
    assert convert.coerce(info, 250) == convert.P("Float", 100.0)
    assert convert.coerce(info, -5) == convert.P("Float", 0.0)
    assert convert.coerce(info, 12.5) == convert.P("Float", 12.5)
    assert convert.coerce({"type": "angle"}, 720) == convert.P("Float", 720.0)  # no range: as given


def test_coerce_choice_by_name_or_index():
    info = {"type": "choice", "options": ["Horizontal and Vertical", "Horizontal", "Vertical"]}
    assert convert.coerce(info, "Vertical") == convert.P("Choice", 2)
    assert convert.coerce(info, 1) == convert.P("Choice", 1)
    assert convert.coerce(info, "Diagonal") is None and convert.coerce(info, 3) is None and convert.coerce(info, True) is None


def test_coerce_bool_and_colour_and_what_has_no_template_form():
    assert convert.coerce({"type": "bool"}, True) == convert.P("Bool", True)
    assert convert.coerce({"type": "bool"}, 1) is None
    assert convert.coerce({"type": "color"}, "#FF0000") == convert.P("Color", [1.0, 0.0, 0.0, 1.0])
    assert convert.coerce({"type": "color"}, "red") is None
    assert convert.coerce({"type": "float"}, "10") is None and convert.coerce({"type": "float"}, True) is None
    for kind in ("curve", "point", "text"):
        assert convert.coerce({"type": kind}, [1, 2]) is None  # a curve needs points, a point needs the frame size, text has no form
    assert convert.coerce({}, 5) is None  # a parameter the effect does not have


def row(field, id_, via, engine="fc", **kw):
    return {"field": field, "id": id_, "engine": engine, "scope": "in", "via": via, "writes": True, "renders": True, "probe": "", "note": ""} | kw


NO_SETTINGS = {"black_white", "horizontal_flip", "vertical_flip"}  # effects FilmCraft lists with no settings: they have no spec rows


def test_the_settings_are_spec_rows_of_the_capability_table_and_cover_the_vocabulary_effects():
    cat = convert.effect_catalogue()
    assert set(convert.EFFECTS) - set(cat) == NO_SETTINGS
    assert {p["type"] for ps in cat.values() for p in ps.values()} <= {"float", "angle", "bool", "choice", "color", "curve", "wheel", "point", "text", "point2"}  # point2 is EffectCraft's
    assert cat["gaussian_blur"]["blurriness"] == {"id": "blurriness", "type": "float", "min": 0.0, "max": 3000.0, "default": {"Float": 0.0}}


def test_spec_rows_are_built_from_filmcrafts_list_one_row_per_setting():
    rows = [{"id": "x", "kind": "Video", "scope": "in", "params": [{"id": "a", "type": "float", "min": 0.0, "default": {"Float": 1.0}, "label": "A", "unit": ""},
                                                                {"id": "b", "type": "bool", "default": {"Bool": False}}]},
            {"id": "t", "kind": "VideoTransition", "scope": "in", "params": []}, {"id": "none", "kind": "Video", "scope": "out: x", "params": []}]
    assert inv.param_catalogue(rows) == {"x": [{"id": "a", "type": "float", "min": 0.0, "default": {"Float": 1.0}}, {"id": "b", "type": "bool", "default": {"Bool": False}}],
                                         "none": []}
    spec = inv.spec_rows(rows)
    assert [(r["field"], r["id"], r["engine"], r["scope"], r["writes"], r["renders"]) for r in spec] == [("param", "x.a", "fc", "in", False, None),
                                                                                                         ("param", "x.b", "fc", "in", False, None)]
    assert spec[0]["spec"] == {"id": "a", "type": "float", "min": 0.0, "default": {"Float": 1.0}}  # no label or unit


def test_a_spec_row_is_found_by_the_converter_and_ignored_as_a_capability(monkeypatch, tmp_path):
    rows = [row("effect", "x", "converter"), {**row("param", "x.a", "spec", writes=False, renders=None), "spec": {"id": "a", "type": "float", "max": 5.0}}]
    f = tmp_path / "capability.json"
    f.write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.setattr(convert, "CAPABILITY", f)
    convert.effect_catalogue.cache_clear()
    convert.capability.cache_clear()
    try:
        assert convert.effect_catalogue() == {"x": {"a": {"id": "a", "type": "float", "max": 5.0}}}
        assert set(convert.capability()) == {("effect", "x")}  # the spec row says nothing about a writer
    finally:
        convert.effect_catalogue.cache_clear()
        convert.capability.cache_clear()


def test_merge_replaces_spec_rows_whole_and_keeps_the_other_kinds():
    from tools import capfile
    conv, raw = row("effect", "x", "converter"), row("lumetri", "e", "raw")
    old = [conv, raw, row("param", "x.a", "spec"), row("param", "gone.b", "spec")]
    new = [row("param", "x.a", "spec", note="again"), row("param", "x.c", "spec")]
    got = capfile.merge(old, new, "spec", drop=lambda r: True)
    assert [(r["via"], r["id"]) for r in got] == [("converter", "x"), ("raw", "e"), ("spec", "x.a"), ("spec", "x.c")]  # the setting that went away is gone
    kept = capfile.merge(old, new, "spec")  # without `drop`, only the settings that came back are replaced
    assert [(r["via"], r["id"]) for r in kept if r["via"] == "spec"] == [("spec", "gone.b"), ("spec", "x.a"), ("spec", "x.c")]
    assert [r["note"] for r in kept if r["id"] == "x.a"] == ["again"]


def test_a_template_param_is_written_over_what_strength_set():
    params, dropped = convert.effect_params(effect("gaussian_blur", blurriness=12), 270, 480)
    assert params == {"blurriness": convert.P("Float", 12.0)} and dropped == []  # strength 1 alone would write 40
    params, dropped = convert.effect_params(effect("gaussian_blur", blurriness=9000, dimensions="Vertical", repeat_edge=True), 270, 480)
    assert params == {"blurriness": convert.P("Float", 3000.0), "dimensions": convert.P("Choice", 2), "repeat_edge": convert.P("Bool", True)}


def test_amount_and_color_keep_their_own_handling_and_unknown_params_are_dropped():
    params, dropped = convert.effect_params(effect("gaussian_blur", amount=20, nothing=1, dimensions="Diagonal"), 270, 480)
    assert params == {"blurriness": convert.P("Float", 20.0)}  # "amount" still replaces the strength-1 end
    assert sorted(dropped) == ["dimensions", "nothing"]
    params, _ = convert.effect_params(effect("vignette", color="#FF0000"), 270, 480)
    assert params["color"] == convert.P("Color", [1.0, 0.0, 0.0, 1.0])


def test_without_the_catalogue_only_the_old_params_are_written(monkeypatch):
    monkeypatch.setattr(convert, "effect_catalogue", lambda: {})
    params, dropped = convert.effect_params(effect("gaussian_blur", blurriness=12), 270, 480)
    assert params == {"blurriness": convert.P("Float", 40.0)} and dropped == ["blurriness"]


def test_promoted_effects_are_in_the_vocabulary_written_and_dealt_by_the_sampler():
    from tools import synth_reels
    from app import ec
    assert convert.PROMOTED <= set(ir.EffectType.__args__)
    assert all(("effect", i) in convert.WRITERS for i in convert.PROMOTED if not i.startswith("ec."))
    assert all(i in ec.GENERATORS for i in convert.PROMOTED if i.startswith("ec."))  # an ec id is drawn by EffectCraft, not written natively
    cap = synth_reels.capability()
    assumed = {i for (f, i), r in convert.capability().items() if f == "effect" and r.get("assumed")}  # the user's decision, not a measure: the sampler does not deal them
    assert convert.PROMOTED - assumed <= set(cap["effect"]) and "effect_param" in cap and "lumetri.exposure" in cap["effect_param"]  # C5b: D1 deals C4 too
    assert "lumetri.hdr_white" not in cap["effect_param"] and "gaussian_blur" in cap["effect"]  # a setting measured as not drawn is never dealt


def test_lumetri_settings_are_written_in_its_own_units_and_hsl_turns_itself_on():
    params, dropped = convert.effect_params(effect("lumetri", exposure=1.5, saturation=250, look="Teal & Orange", vignette_amount=-2), 270, 480)
    assert params == {"exposure": convert.P("Float", 1.5), "saturation": convert.P("Float", 200.0), "look": convert.P("Choice", 1),
                      "vignette_amount": convert.P("Float", -2.0)} and dropped == []  # saturation clamped to 0..200; no switch added
    params, _ = convert.effect_params(effect("lumetri", hsl_hue_shift=90), 270, 480)
    assert params == {"hsl_hue_shift": convert.P("Float", 90.0), "hsl_on": convert.P("Bool", True)}
    params, _ = convert.effect_params(effect("lumetri", hsl_hue_shift=90, hsl_on=False), 270, 480)
    assert params["hsl_on"] == convert.P("Bool", False)  # a template that says so is not overruled


def test_a_point_a_wheel_and_a_curve_have_a_template_form():
    assert convert.coerce({"type": "point"}, [0.5, 0.25], 270, 480) == convert.P("Vec2", {"x": 135.0, "y": 120.0})
    assert convert.coerce({"type": "point"}, [0.5, 0.25]) is None and convert.coerce({"type": "point"}, [0.5], 270, 480) is None
    assert convert.coerce({"type": "wheel"}, [0.6, -2]) == convert.P("Vec2", {"x": 0.6, "y": -1.0})  # clamped to the wheel
    assert convert.coerce({"type": "curve"}, [[1, 1], [0, 0.2]]) == convert.P("Curve", [[0.0, 0.2], [1.0, 1.0]])  # sorted by x
    assert convert.coerce({"type": "curve"}, []) is None and convert.coerce({"type": "curve"}, [[0, "a"]]) is None
    params, dropped = convert.effect_params(effect("lumetri", curve_luma=[[0, 0], [1, 0.5]], wheel_shadows=[0.1, 0.1], input_lut="x.cube"), 270, 480)
    assert params["curve_luma"] == convert.P("Curve", [[0.0, 0.0], [1.0, 0.5]]) and params["wheel_shadows"] == convert.P("Vec2", {"x": 0.1, "y": 0.1})
    assert dropped == ["input_lut"] and "wheels_on" not in dropped  # a LUT path has no form


def test_the_prompt_settings_section_is_what_the_table_generates():
    """Regenerate with `python -m tools.prompt_gen --write` after docs/capability.json changes."""
    from tools import prompt_gen
    assert prompt_gen.current(prompt_gen.PROMPT.read_text(encoding="utf-8")) == prompt_gen.section()


def test_the_settings_lines_state_each_settings_range_default_and_options():
    from tools import prompt_gen
    got = {ln.split(":", 1)[0]: ln for ln in prompt_gen.lines()}
    assert "exposure -5..5 =0" in got["lumetri"] and "saturation 0..200 =100" in got["lumetri"] and "vignette_amount -5..5 =0" in got["lumetri"]
    assert "look None|Teal & Orange|Warm Film" in got["lumetri"] and "hsl_hue_shift -180..180 =0" in got["lumetri"]
    assert "blurriness 0..3000 =0; dimensions Horizontal and Vertical|Horizontal|Vertical =Horizontal and Vertical; repeat_edge bool =false" in got["gaussian_blur"]
    assert "color color =#000000" in got["vignette"] and "key_color color =#00CC33" in got["ultra_key"]
    assert "hsl_denoise" in got["lumetri"] and "hdr_white" not in got["lumetri"]  # 2026-11-26: a pair (with a companion) is taught, a flat setting is not
    assert "curve_luma [[x,y],..] 0..1 =straight line" in got["lumetri"] and "wheel_shadows [x,y] -1..1 =[0,0]" in got["lumetri"]
    assert "input_lut" not in got["lumetri"]  # a LUT path has no form


def test_blend_names_are_filmcrafts_own_in_its_order():
    options = convert.effect_catalogue()["opacity"]["blend"]["options"]
    names = [o.lower().replace(" (add)", "").replace(" ", "_") for o in options]
    assert names == list(ir.BlendMode.__args__) and len(names) == 27
    assert convert.BLEND_INDEX["multiply"] == 3 and convert.BLEND_INDEX["linear_dodge"] == 10 and convert.BLEND_INDEX["luminosity"] == 26


def test_mask_modes_are_filmcrafts_spelling():
    assert convert.MASK_MODES == {"add": "Add", "subtract": "Subtract", "intersect": "Intersect", "lighten": "Lighten", "darken": "Darken",
                                  "difference": "Difference", "none": "None"}


def test_a_rect_mask_is_four_corners_in_clip_pixels():
    m = ir.Mask(shape="rect", box=ir.Box(x=0.25, y=0.5, w=0.5, h=0.25))
    assert convert.mask_path(m, 200, 400) == {"vertices": [{"p": {"x": 50.0, "y": 200.0}}, {"p": {"x": 150.0, "y": 200.0}},
                                                           {"p": {"x": 150.0, "y": 300.0}}, {"p": {"x": 50.0, "y": 300.0}}], "closed": True}


def test_an_ellipse_mask_has_four_smooth_vertices_with_quarter_circle_tangents():
    path = convert.mask_path(ir.Mask(box=ir.Box(x=0.25, y=0.25, w=0.5, h=0.5)), 200, 400)
    top, right, bottom, left = path["vertices"]
    k = convert.KAPPA
    assert top == {"p": {"x": 100.0, "y": 100.0}, "t_in": {"x": -50.0 * k, "y": 0.0}, "t_out": {"x": 50.0 * k, "y": 0.0}}
    assert right["p"] == {"x": 150.0, "y": 200.0} and right["t_out"] == {"x": 0.0, "y": 100.0 * k}
    assert bottom["p"] == {"x": 100.0, "y": 300.0} and left["p"] == {"x": 50.0, "y": 200.0}


def test_a_polygon_mask_and_the_masks_with_no_shape():
    tri = ir.Mask(shape="polygon", points=[(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)])
    assert [v["p"] for v in convert.mask_path(tri, 100, 200)["vertices"]] == [{"x": 0.0, "y": 0.0}, {"x": 100.0, "y": 0.0}, {"x": 50.0, "y": 200.0}]
    assert convert.mask_path(ir.Mask(shape="polygon", points=[(0, 0), (1, 1)]), 100, 200) is None
    assert convert.mask_path(ir.Mask(shape="ellipse"), 100, 200) is None and convert.mask_effect(ir.Mask(shape="rect"), 100, 200) is None


def test_mask_effect_carries_the_settings_in_pixels_and_percent():
    m = ir.Mask(box=ir.Box(x=0, y=0, w=1, h=1), mode="intersect", feather=0.1, expansion=-0.05, opacity=0.5, inverted=True)
    e = convert.mask_effect(m, 200, 400)
    assert (e["mode"], e["inverted"], e["feather"], e["expansion"], e["opacity"]) == (
        "Intersect", True, convert.P("Float", 20.0), convert.P("Float", -10.0), convert.P("Float", 50.0))


def test_finish_puts_blend_and_masks_on_the_opacity_effect():
    b = convert.Builder("k", 200, 400)
    c = b.clip(b.matte("m", [1, 0, 0, 1], 30), "c", 0, 30)
    bad = ir.Mask(shape="rect")
    assert convert.finish(c, "multiply", [ir.Mask(box=ir.Box(x=0, y=0, w=1, h=1)), bad], 200, 400) == [bad]
    opacity = c["effects"][1]
    assert opacity["effect"] == "opacity" and opacity["params"]["blend"] == convert.P("Choice", 3) and len(opacity["masks"]) == 1
    c2 = b.clip(b.matte("m", [1, 0, 0, 1], 30), "c", 0, 30)
    convert.finish(c2, "normal", [], 200, 400)
    assert "masks" not in c2["effects"][1] and c2["effects"][1]["params"]["blend"] == convert.P("Choice", 0)  # normal leaves the default


def _template(**kw) -> ir.Template:
    return ir.Template(v=1, key="k", n_frames=60, narrative={"source": {"width": 270, "height": 480}},
                       slots=[ir.Slot(id="s01", start=0, end=30), ir.Slot(id="s02", start=30, end=60)], **kw)


def test_a_slot_mask_reaches_the_shot_clip_only():
    m = ir.Mask(box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))
    t = _template()
    t.slots[0].masks = [m]
    project, report = convert.to_project(t)
    masked = [e for e in _all(project, "effect", "opacity") if e.get("masks")]
    assert len(masked) == 1 and masked[0]["masks"][0]["path"]["value"]["Path"]["vertices"][1]["p"] == {"x": 216.0, "y": 240.0}
    assert not [r for r in report if r["kind"] == "mask"]


def test_a_layer_and_an_overlay_take_blend_and_masks():
    m = ir.Mask(shape="rect", box=ir.Box(x=0, y=0, w=0.5, h=0.5))
    key = [ir.Key(frame=10, box=ir.Box(x=0, y=0, w=1, h=1))]
    t = _template(layers=[ir.Layer(id="l01", kind="shape_mask", start=10, end=40, bg="#FF8000", keys=key, blend="screen", masks=[m])],
                  overlays=[ir.Overlay(id="o01", kind="shape", start=10, end=40, keys=key, blend="overlay", masks=[m])])
    project, report = convert.to_project(t)
    blends = sorted(e["params"]["blend"]["value"]["Choice"] for e in _all(project, "effect", "opacity") if e.get("masks"))
    assert blends == sorted([convert.BLEND_INDEX["overlay"], convert.BLEND_INDEX["screen"]]) == [8, 12] and not report


def test_a_mask_with_no_shape_and_a_mask_on_a_collage_are_report_rows_and_leave_the_label():
    t = _template()
    t.slots[0].masks = [ir.Mask(shape="rect"), ir.Mask(box=ir.Box(x=0, y=0, w=1, h=1))]
    _, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("mask", "s01:0", convert.LOSS_BAD_MASK)]
    label = convert.rendered_label(t, report)
    assert [m.shape for m in label.slots[0].masks] == ["ellipse"] and len(t.slots[0].masks) == 2  # the source is not changed
    c = _template()
    c.slots[0].layout, c.slots[0].layout_boxes = ir.F[ir.Layout](value="split_h"), [ir.Box(x=0, y=0, w=1, h=0.5), ir.Box(x=0, y=0.5, w=1, h=0.5)]
    c.slots[0].masks = [ir.Mask(box=ir.Box(x=0, y=0, w=1, h=1))]
    _, report = convert.to_project(c)
    assert [(r["kind"], r["reason"]) for r in report if r["kind"] == "mask"] == [("mask", convert.LOSS_MASK_COLLAGE)]


def test_blend_and_masks_survive_the_compact_form_and_older_files_still_load():
    m = ir.Mask(shape="polygon", points=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)], mode="subtract", feather=0.02, inverted=True)
    t = _template(overlays=[ir.Overlay(id="o01", kind="shape", start=0, end=30, blend="multiply", masks=[m])])
    t.slots[0].masks = [ir.Mask(box=ir.Box(x=0.1, y=0.1, w=0.8, h=0.8))]
    back = ir.expand(ir.compact(t))
    assert back.overlays[0].blend == "multiply" and back.overlays[0].masks == [m] and back.slots[0].masks == t.slots[0].masks
    plain = ir.compact(_template())
    assert "masks" not in json.dumps(plain) and "blend" not in json.dumps(plain)  # defaults are omitted
    assert ir.expand(plain).slots[0].masks == []


def test_the_vocabulary_has_a_row_for_every_id_ir_accepts():
    """Since C10 the prompt names no ids; the model learns them from targets, which the sampler deals from docs/vocabulary.json.
    An id ir.py accepts but the vocabulary lacks is one the sampler never deals, so the model cannot learn it."""
    import json
    from pathlib import Path
    rows = json.loads((Path(convert.__file__).resolve().parents[2] / "docs" / "vocabulary.json").read_text(encoding="utf-8"))
    have = {(r["field"], r["id"]) for r in rows}
    missing = [(f, i) for f, vocab, ident in (("transition", ir.TransitionType, str), ("effect", ir.EffectType, str), ("text_preset", ir.TextAnim, str),
                                              ("blend", ir.BlendMode, str), ("mask", ir.MaskMode, lambda m: f"mode={m}"))
               for i in map(ident, vocab.__args__) if i not in ("other", "none", "cut", "normal", "mode=add") and (f, i) not in have]
    table = json.loads((Path(convert.__file__).resolve().parents[2] / "docs" / "capability.json").read_text(encoding="utf-8"))
    flat = {(r["field"], r["id"]) for r in table if "why" in r}  # ir still accepts it (old templates load); it draws nothing, so it is not taught
    assert [m for m in missing if m not in flat] == []


def test_a_box_may_be_written_as_a_list():
    assert ir.Box.model_validate([0.1, 0.2, 0.3, 0.4]) == ir.Box(x=0.1, y=0.2, w=0.3, h=0.4)
    assert ir.Mask.model_validate({"box": [0, 0, 1, 1]}).box == ir.Box(x=0, y=0, w=1, h=1)


def test_compact_writes_boxes_as_lists_and_expand_reads_them_back():
    t = _template()
    t.slots[0].layout = F[ir.Layout](value="split_h")
    t.slots[0].layout_boxes = [ir.Box(x=0, y=0, w=1, h=0.5), ir.Box(x=0, y=0.5, w=1, h=0.5)]
    t.slots[0].masks = [ir.Mask(box=ir.Box(x=0.1, y=0.2, w=0.3, h=0.4))]
    d = ir.compact(t)
    assert d["slots"][0]["layout_boxes"] == [[0, 0, 1, 0.5], [0, 0.5, 1, 0.5]] and d["slots"][0]["masks"][0]["box"] == [0.1, 0.2, 0.3, 0.4]
    back = ir.expand(json.loads(json.dumps(d)))
    assert back.slots[0].layout_boxes == t.slots[0].layout_boxes and back.slots[0].masks[0].box == t.slots[0].masks[0].box


def test_a_plain_text_style_asks_for_nothing_extra():
    assert convert.style_params(ir.TextStyle(), 480) == {}
    assert convert.style_params(ir.TextStyle(outline_w=0.0, shadow=False, shadow_color="#FF0000", shadow_distance=0.1), 480) == {}  # no shadow: its details wait


def test_text_style_parts_are_written_in_pixels_and_filmcrafts_options():
    h = 480
    s = ir.TextStyle(outline="#FF0000", outline_w=0.01, box="#0000FF", gradient=["#FF0000", "#0000FF"], gradient_angle=90.0, shadow=True,
                     shadow_color="#00FF00", shadow_distance=0.05, shadow_blur=0.02, caps="small", tracking=150.0, leading=0.1, underline=True)
    p = convert.style_params(s, h)
    assert p == {"stroke": convert.P("Bool", True), "stroke_color": convert.P("Color", [1.0, 0.0, 0.0, 1.0]), "stroke_width": convert.P("Float", 4.8),
                 "background": convert.P("Bool", True), "background_color": convert.P("Color", [0.0, 0.0, 1.0, 1.0]), "background_opacity": convert.P("Float", 100.0),
                 "fill_kind": convert.P("Choice", 1), "gradient_start": convert.P("Color", [1.0, 0.0, 0.0, 1.0]),
                 "gradient_end": convert.P("Color", [0.0, 0.0, 1.0, 1.0]), "gradient_angle": convert.P("Float", 90.0),
                 "shadow_color": convert.P("Color", [0.0, 1.0, 0.0, 1.0]), "shadow_distance": convert.P("Float", 24.0), "shadow_blur": convert.P("Float", 9.6),
                 "caps": convert.P("Choice", 2), "tracking": convert.P("Float", 150.0), "leading": convert.P("Float", 48.0), "underline": convert.P("Bool", True)}
    assert convert.style_params(ir.TextStyle(caps="all"), h) == {"caps": convert.P("Choice", 1)}
    assert convert.style_params(ir.TextStyle(gradient=["#FF0000"]), h) == {}  # a gradient needs two colours


def test_caps_options_are_filmcrafts_in_order():
    options = convert.effect_catalogue()["graphic_text"]["caps"]["options"]
    assert [o.lower().split()[0] for o in options] == list(convert.CAPS)  # Normal, All Caps, Small Caps
    assert list(convert.CAPS.values()) == [0, 1, 2]


def test_the_text_layer_carries_the_style_and_keeps_its_old_params():
    t = _template(texts=[ir.TextEvent(id="t01", start=0, end=30, text="Hi", keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.2))],
                                      style=ir.TextStyle(size=0.1, outline_w=0.02, shadow=True))])
    project, report = convert.to_project(t)
    [fx] = _all(project, "effect", "graphic_text")
    assert fx["params"]["stroke"] == convert.P("Bool", True) and fx["params"]["stroke_width"] == convert.P("Float", 9.6)
    assert fx["params"]["shadow"] == convert.P("Bool", True) and fx["params"]["size"] == convert.P("Float", 48.0) and not report


def test_a_lost_text_style_goes_back_to_default_in_the_label():
    s = ir.TextStyle(size=0.1, outline_w=0.02, box="#0000FF", caps="all", underline=True, shadow=True, fill="#FF0000")
    t = _template(texts=[ir.TextEvent(id="t01", start=0, end=30, text="Hi", style=s)])
    label = convert.rendered_label(t, [{"kind": "text_style", "id": "t01", "value": "preset", "start": 0, "end": 30, "reason": convert.LOSS_STYLE_PRESET}])
    got = label.texts[0].style
    assert (got.outline_w, got.box, got.caps, got.underline) == (0.0, None, "normal", False)
    assert (got.size, got.fill, got.shadow) == (0.1, "#FF0000", True)  # what the preset text does draw is kept


def test_text_style_fields_survive_the_compact_form_and_older_styles_load():
    s = ir.TextStyle(gradient=["#FF0000", "#0000FF"], caps="small", tracking=10.0, underline=True)
    t = _template(texts=[ir.TextEvent(id="t01", start=0, end=30, text="Hi", style=s)])
    assert ir.expand(ir.compact(t)).texts[0].style == s
    old = ir.TextStyle.model_validate({"font": "Arial", "size": 0.05, "fill": "#FFFFFF"})  # a file from before C4d
    assert (old.gradient, old.caps, old.tracking, old.underline, old.shadow_color) == ([], "normal", 0.0, False, None)


def test_ease_names_map_to_filmcrafts_interpolations():
    assert list(convert.INTERP) == list(ir.Interp.__args__)
    assert list(convert.INTERP.values()) == ["Linear", "Hold", "Bezier", "AutoBezier", "ContinuousBezier", "EaseIn", "EaseOut"]


def test_a_key_carries_its_easing_as_a_ninth_element_and_an_old_key_loads():
    k = ir.Key.model_validate([10, 0.1, 0.2, 0.3, 0.4, 1.0, 0.0, 1.0, "ease_in"])
    assert (k.ease, k.frame, k.box) == ("ease_in", 10, ir.Box(x=0.1, y=0.2, w=0.3, h=0.4))
    old = ir.Key.model_validate([10, 0.1, 0.2, 0.3, 0.4, 1.5])
    assert (old.ease, old.scale, old.rotation, old.opacity) == ("linear", 1.5, 0.0, 1.0)


def test_packing_keeps_defaults_for_a_key_that_has_an_easing():
    plain = {"frame": 5, "box": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}}
    assert ir._pack(plain) == [5, 0.1, 0.2, 0.3, 0.4]
    assert ir._pack(plain | {"ease": "hold"}) == [5, 0.1, 0.2, 0.3, 0.4, 1.0, 0.0, 1.0, "hold"]
    assert ir._pack(plain | {"scale": 2.0, "ease": "bezier"}) == [5, 0.1, 0.2, 0.3, 0.4, 2.0, 0.0, 1.0, "bezier"]


def test_a_straight_run_loses_its_middle_key_but_not_one_that_has_an_easing():
    def key(f, x, **kw):
        return {"frame": f, "box": {"x": x, "y": 0.0, "w": 0.5, "h": 0.5}, **kw}
    line = [key(0, 0.0), key(10, 0.1), key(20, 0.2)]
    assert [k["frame"] for k in ir._simplify(line)] == [0, 20]
    eased = [key(0, 0.0), key(10, 0.1, ease="hold"), key(20, 0.2)]
    assert [k["frame"] for k in ir._simplify(eased)] == [0, 10, 20]


def test_easing_survives_the_compact_form():
    keys = [ir.Key(frame=0, box=ir.Box(x=0, y=0.4, w=0.3, h=0.1), ease="ease_out"), ir.Key(frame=15, box=ir.Box(x=0.3, y=0.4, w=0.3, h=0.1), ease="hold"),
            ir.Key(frame=30, box=ir.Box(x=0.3, y=0.4, w=0.3, h=0.1))]
    t = _template(overlays=[ir.Overlay(id="o01", kind="shape", start=0, end=30, keys=keys)])
    back = ir.expand(ir.compact(t))
    assert [k.ease for k in back.overlays[0].keys] == ["ease_out", "hold", "linear"]
    assert "ease" not in json.dumps(ir.compact(_template(overlays=[ir.Overlay(id="o01", kind="shape", start=0, end=30, keys=keys[2:])])))


def test_overlay_and_text_keyframes_leave_with_the_keys_easing():
    keys = [ir.Key(frame=10, box=ir.Box(x=0.1, y=0.4, w=0.3, h=0.1), ease="ease_in"), ir.Key(frame=25, box=ir.Box(x=0.6, y=0.4, w=0.3, h=0.1), ease="hold"),
            ir.Key(frame=40, box=ir.Box(x=0.1, y=0.4, w=0.3, h=0.1))]
    t = _template(overlays=[ir.Overlay(id="o01", kind="shape", start=10, end=40, keys=keys)],
                  texts=[ir.TextEvent(id="t01", start=10, end=40, text="Hi", keys=[ir.Key(frame=10, box=keys[0].box)] + keys)])
    project, _ = convert.to_project(t)
    [bar] = _all(project, "effect", "graphic_shape")
    for name in ("size", "position", "opacity", "rotation"):
        assert [k["interp"] for k in bar["params"][name]["keyframes"]] == ["EaseIn", "Hold", "Linear"], name
    [text] = _all(project, "effect", "graphic_text")
    assert [k["interp"] for k in text["params"]["position"]["keyframes"]] == ["EaseIn", "Hold", "Linear"]


def test_an_easing_on_a_camera_path_is_a_report_row_and_the_label_draws_it_linear():
    path = [ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1), ease="hold"), ir.Key(frame=30, box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))]
    t = _template()
    t.slots[0].camera_path = path
    t.slots[0].camera = ir.F[ir.CameraMove](value="zoom_in")
    _, report = convert.to_project(t)
    assert [(r["kind"], r["id"], r["reason"]) for r in report] == [("key_ease", "s01", convert.LOSS_EASE_CAMERA)]
    assert [k.ease for k in convert.rendered_label(t, report).slots[0].camera_path] == ["linear", "linear"]
    assert [k.ease for k in t.slots[0].camera_path] == ["hold", "linear"]


def test_a_key_goes_on_the_shot_clips_not_on_an_adjustment_layer():
    t = _template(effects=[effect("ultra_key", key_color="#00FF00")])
    project, report = convert.to_project(t)
    keys = _all(project, "effect", "ultra_key")
    assert keys and all(k["params"] == {"key_color": convert.P("Color", [0.0, 1.0, 0.0, 1.0])} for k in keys) and not report
    items = {v["id"]: v for v in project["items"].values()}
    assert not [i for i in items.values() if "AdjustmentLayer" in i["kind"]]  # no adjustment layer was made for it
    t2 = _template(effects=[effect("color_key", color="#00FF00", tolerance=300)])
    [k] = [k for k in _all(convert.to_project(t2)[0], "effect", "color_key")][:1]
    assert k["params"] == {"color": convert.P("Color", [0.0, 1.0, 0.0, 1.0]), "tolerance": convert.P("Float", 255.0)}  # tolerance clamped to 0..255


def everything() -> ir.Template:
    """One 60-frame template that uses every C4 thing once: grade, blend, masked shot, styled text, eased overlay, key, particles."""
    box = ir.Box(x=0.1, y=0.4, w=0.3, h=0.1)
    key = [ir.Key(frame=10, box=ir.Box(x=0, y=0, w=1, h=1), opacity=0.6)]
    t = _template(
        effects=[ir.Effect(id="e01", type="lumetri", start=0, end=30, params={"exposure": 1.0, "look": "Warm Film"}),
                 ir.Effect(id="e02", type="ultra_key", start=30, end=60, params={"key_color": "#00FF00"}),
                 ir.Effect(id="e03", type="ec.sim.ccsnowfall", start=10, end=40)],
        layers=[ir.Layer(id="l01", kind="shape_mask", start=10, end=40, bg="#FF8000", keys=key, blend="multiply",
                         masks=[ir.Mask(box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))])],
        overlays=[ir.Overlay(id="o01", kind="shape", start=10, end=40, blend="screen",
                             keys=[ir.Key(frame=10, box=box, ease="ease_in"), ir.Key(frame=40, box=ir.Box(x=0.6, y=0.4, w=0.3, h=0.1))])],
        texts=[ir.TextEvent(id="t01", start=0, end=60, text="Hello wOrld", keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.3, w=0.8, h=0.35))],
                            style=ir.TextStyle(size=0.07, outline_w=0.01, gradient=["#FF0000", "#0000FF"], caps="all", underline=True))])
    t.slots[0].masks = [ir.Mask(shape="polygon", points=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)], feather=0.02)]
    return ir.expand(ir.compact(t))  # what the model would emit must survive the round trip


@pytest.mark.render
@pytest.mark.skipif(not ec.available() or export.filmcraft_cli() is None, reason="needs tools-bin/filmcraft and tools-bin/effectcraft")
def test_one_template_with_every_new_thing_exports_with_an_empty_report(tmp_path):
    out = tmp_path / "reel.mp4"
    report = export.export(everything(), out, fill=rc.fill_clip(tmp_path), effectcraft=tmp_path / "ec", work=tmp_path / "w")
    assert report == [] and out.exists() and len(rc.decode(out)) == 60


def test_a_project_carries_the_template_param(tmp_path):
    t = ir.Template(v=1, key="k", n_frames=60, narrative={"source": {"width": 270, "height": 480}},
                    slots=[ir.Slot(id="s01", start=0, end=60)], effects=[effect("gaussian_blur", blurriness=12)])
    project, report = convert.to_project(t)
    fx = _all(project, "effect", "gaussian_blur")
    assert len(fx) == 1 and fx[0]["params"] == {"blurriness": convert.P("Float", 12.0)}
    assert not [r for r in report if r["kind"] == "effect_param"]


def _all(node, key, value):
    out = []
    if isinstance(node, dict):
        out += [node] if node.get(key) == value else []
        for v in node.values():
            out += _all(v, key, value)
    elif isinstance(node, list):
        for v in node:
            out += _all(v, key, value)
    return out


def test_slow_motion_sets_the_clips_frame_interpolation_only_when_slowed():
    t = rc.template()
    t.slots[0].speed, t.slots[0].slow_motion = [(0.0, 0.5)], "flow"
    clip = rc.slots_track(convert.to_project(t)[0])["items"][0]
    assert clip["speed"] == 0.5 and clip["time_interpolation"] == "opticalFlow"
    t.slots[0].speed = [(0.0, 2.0)]  # sped up: nothing to fill in
    assert "time_interpolation" not in rc.slots_track(convert.to_project(t)[0])["items"][0]
    t.slots[0].speed, t.slots[0].slow_motion = [(0.0, 0.5)], "sampling"
    assert "time_interpolation" not in rc.slots_track(convert.to_project(t)[0])["items"][0]


def test_a_shape_style_asks_for_its_own_form_fill_stroke_and_shadow():
    p = convert.shape_style_params(ir.ShapeStyle(form="polygon", sides=6, gradient=["#FF0000", "#0000FF"], stroke="#00FF00", stroke_w=0.01,
                                                 shadow=True, shadow_distance=0.05), 480)
    assert p["shape"] == convert.P("Choice", 2) and p["sides"] == convert.P("Float", 6.0) and p["fill_kind"] == convert.P("Choice", 1)
    assert p["stroke_width"] == convert.P("Float", 4.8) and p["shadow"] == convert.P("Bool", True) and p["shadow_distance"] == convert.P("Float", 24.0)
    assert convert.shape_style_params(ir.ShapeStyle(), 480) == {"shape": convert.P("Choice", 0), "fill_color": convert.P("Color", [1.0, 1.0, 1.0, 1.0])}


def test_fit_scales_the_clip_to_the_frame_only_when_asked():
    t = rc.template()
    assert "scale_to_frame" not in rc.slots_track(convert.to_project(t)[0])["items"][0] or not rc.slots_track(convert.to_project(t)[0])["items"][0]["scale_to_frame"]
    t.slots[0].fit = "fit"
    assert rc.slots_track(convert.to_project(t)[0])["items"][0]["scale_to_frame"] is True


def test_a_caption_track_is_written_sorted_clamped_and_without_overlaps():
    t = rc.template()
    n = t.n_frames
    t.captions = [ir.CaptionTrack(id="c01", captions=[ir.Caption(start=20, end=n - 10, text="two"), ir.Caption(start=10, end=30, text="one"),
                                                      ir.Caption(start=40, end=40, text="empty"), ir.Caption(start=n - 5, end=n + 50, text="end")],
                                  style=ir.CaptionStyle(size=0.05, outline="#FF0000", outline_w=0.004, anchor="top"))]
    p, report = convert.to_project(t)
    tr = rc.sequence(p)["caption_tracks"][0]
    k = convert.tk
    assert [(c["text"], c["start"], c["duration"]) for c in tr["captions"]] == [("one", k(10), k(20)), ("two", k(30), k(n - 40)), ("end", k(n - 5), k(5))]
    assert tr["style"]["size"] == 54.0 and tr["style"]["background"] is False and tr["style"]["anchor"] == "Top" and tr["style"]["outline"] == 4.32
    assert [(r["kind"], r["value"]) for r in report if r["kind"] == "caption"] == [("caption", "empty")]
    assert rc.sequence(convert.to_project(t, slots_only=True)[0])["caption_tracks"] == []  # a baked shot carries no caption


def test_export_burns_captions_in_only_when_the_project_has_one():
    from app import export
    t = rc.template()
    assert export.has_captions(convert.to_project(t)[0]) is False
    t.captions = [ir.CaptionTrack(id="c01", captions=[ir.Caption(start=0, end=10, text="x")])]
    assert export.has_captions(convert.to_project(t)[0]) is True


def test_a_mask_on_an_effect_lands_on_that_effects_own_mask_list():
    t = rc.template()
    t.effects = [ir.Effect(id="e01", type="gaussian_blur", start=10, end=40, params={"blurriness": 20.0},
                           masks=[ir.Mask(shape="ellipse", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6)), ir.Mask(shape="polygon", points=[(0, 0), (1, 0)])])]
    p, report = convert.to_project(t)
    fx = [f for it in rc.sequence(p)["video_tracks"][-1]["items"] for f in it["effects"] if f["effect"] == "gaussian_blur"]
    assert len(fx) == 1 and len(fx[0]["masks"]) == 1 and fx[0]["masks"][0]["name"] == "mask"
    assert [(r["kind"], r["id"]) for r in report if r["kind"] == "mask"] == [("mask", "e01:1")]  # two points: no polygon


def test_a_lut_path_is_embedded_in_the_project_and_referred_to_as_lib(tmp_path):
    cube = tmp_path / "warm.cube"
    cube.write_text(chr(10).join(["LUT_3D_SIZE 2", "0 0 0", "1 0 0", "0 1 0", "1 1 0", "0 0 1", "1 0 1", "0 1 1", "1 1 1"]), encoding="utf-8")
    t = rc.template()
    t.effects = [ir.Effect(id="e01", type="lumetri", start=10, end=40, params={"input_lut": str(cube), "look_lut": str(tmp_path / "missing.cube")})]
    p, report = convert.to_project(t)
    assert [(x["id"], x["format"], x["name"]) for x in p["luts"]] == [("lut1", "cube", "warm")] and "LUT_3D_SIZE" in p["luts"][0]["text"]
    fx = [f for it in rc.sequence(p)["video_tracks"][-1]["items"] for f in it["effects"] if f["effect"] == "lumetri"][0]
    assert fx["params"]["input_lut"] == convert.P("Text", "lib:lut1") and "look_lut" not in fx["params"]
    assert [r["id"] for r in report if r["kind"] == "effect_param"] == ["e01:look_lut"]  # a path that is no file is a report row


def test_roto_strokes_put_foreground_in_the_box_and_background_on_the_edge_outside_it():
    fg, bg = ec.roto_strokes(ir.Box(x=0.3, y=0.4, w=0.4, h=0.3), 270, 480)
    assert all(0.3 * 270 <= x <= 0.7 * 270 and 0.4 * 480 <= y <= 0.7 * 480 for x, y in fg) and len(fg) == 4
    assert len(bg) >= 2 and all(not (0.3 * 270 - 16 <= x <= 0.7 * 270 + 16 and 0.4 * 480 - 29 <= y <= 0.7 * 480 + 29) for x, y in bg)
    assert ec.roto_strokes(ir.Box(x=0, y=0, w=1, h=1), 270, 480)[1] == []  # a subject that fills the frame leaves no background to point at


def test_a_cutout_is_a_clip_over_the_texts_or_a_report_row(tmp_path):
    t = rc.template()
    t.slots[0].cutout = ir.Cutout(subject=ir.F[str](value="the dancer"), box=ir.Box(x=0.3, y=0.3, w=0.4, h=0.4))
    clip = tmp_path / "cut.mov"
    clip.write_bytes(b"x")
    p, report = convert.to_project(t, filters={f"cutout:{t.slots[0].id}": clip})
    names = [tr["name"] for tr in rc.sequence(p)["video_tracks"]]
    assert names[-1] == f"Cutout {t.slots[0].id}" and not [r for r in report if r["kind"] == "cutout"]
    assert [(r["kind"], r["reason"]) for r in convert.to_project(t)[1] if r["kind"] == "cutout"] == [("cutout", convert.LOSS_CUTOUT_NO_CLIP)]
    assert [r["reason"] for r in convert.to_project(t, filters={})[1] if r["kind"] == "cutout"] == [convert.LOSS_CUTOUT_FAILED]
    assert not [r for r in convert.to_project(t, slots_only=True)[1] if r["kind"] == "cutout"]  # a baked shot is the source of the cutout
