"""Engine capability table (docs/engine-capability.json): its shape, its coverage of what FilmCraft and EffectCraft list, and
the helpers that measure it. The fast tests need no render; the `render` tests export a few tiny projects (pytest -m render)."""
import json

import numpy as np
import pytest

from app import convert, export, ir
from tools import capfile
from tools import engine_check as ck
from tools import engine_inventory as inv
from tools import engine_structural as st
from tools import render_check as rc
from tools import synth_reels

ROWS = capfile.read()  # the whole table: the converter rows (tests/test_render_ids.py) and the raw rows
RAW = [r for r in ROWS if r["via"] == "raw"]
needs_cli = pytest.mark.skipif(export.filmcraft_cli() is None, reason="tools-bin/filmcraft not installed")


def row(field, id_, via, engine="fc", **kw):
    return {"field": field, "id": id_, "engine": engine, "scope": "in", "via": via, "writes": True, "renders": True, "probe": "", "note": ""} | kw


def test_rows_have_one_shape_and_are_unique():
    assert ROWS and all(capfile.KEYS <= set(r) <= capfile.KEYS | capfile.OPTIONAL and r["via"] in capfile.VIAS for r in ROWS)
    assert all(("spec" in r) == (r["via"] == "spec") for r in ROWS)  # only a spec row has a spec
    keys = [capfile.key(r) for r in ROWS]
    assert len(keys) == len(set(keys))
    assert all(r["renders"] in (True, False, None) and (r["writes"] or r["renders"] is not True) for r in ROWS)
    assert RAW and len(RAW) < len(ROWS)


def test_a_converter_row_wins_over_a_raw_row_with_its_key():
    held = {capfile.key(r) for r in ROWS if r["via"] == "converter"}
    assert not [r for r in RAW if capfile.key(r) in held]


def test_the_converters_readers_see_no_raw_row():
    assert set(convert.capability()) == {(r["field"], r["id"]) for r in ROWS if r["via"] == "converter"}
    sampled = synth_reels.capability()
    assert set(sampled["effect"]) <= set(rc.real(ir.EffectType)) and set(sampled["transition"]) <= set(rc.real(ir.TransitionType))
    assert "lumetri" in sampled["effect"] and set(sampled["mask"]) == set(convert.MASK_CASES) and "dissolve" in sampled["blend"]  # C5b: the sampler deals C4 too


def test_merge_keeps_each_kind_and_lets_a_converter_row_take_a_raw_key():
    conv, raw_dup, raw_own = row("effect", "x", "converter"), row("effect", "x", "raw", renders=False), row("lumetri", "exposure", "raw")
    assert capfile.merge([raw_dup, raw_own], [conv], "converter") == [conv, raw_own]  # promotion replaces the raw row
    assert capfile.merge([conv, raw_own], [row("effect", "x", "raw", renders=False), row("mask", "m", "raw")], "raw") == [conv, raw_own, row("mask", "m", "raw")]
    again = row("lumetri", "exposure", "raw", renders=False)
    assert capfile.merge([conv, raw_own], [again], "raw") == [conv, again]  # a raw row is replaced by the same key
    assert capfile.merge([conv, raw_own], [], "converter", drop=lambda r: True) == [raw_own]  # a full run clears its own kind only


def test_normalize_fills_the_shape_and_keeps_what_a_row_has():
    [a, b] = capfile.normalize([{"field": "effect", "id": "ec.stylize.glow", "writes": True, "renders": True, "note": ""},
                                {"field": "text_preset", "id": "fadeIn", "writes": True, "renders": True, "note": "", "scope": "out: x"}], "converter")
    assert (a["engine"], a["via"], a["scope"], a["probe"]) == ("ec", "converter", "in", "") and (b["engine"], b["scope"]) == ("ec", "out: x")
    with pytest.raises(ValueError):
        capfile.normalize([], "other")


def test_out_of_scope_rows_say_why_and_are_not_measured():
    out = [r for r in ROWS if r["scope"] != "in"]
    assert out and all(r["scope"].startswith("out: ") and r["renders"] is None for r in out)


@needs_cli
def test_every_listed_filmcraft_id_has_a_row():
    have = {(r["field"], r["id"]) for r in ROWS if r["engine"] == "fc"}
    want = {("effect" if e["kind"] == "Video" else "transition", e["id"]) for e in inv.filmcraft() if e["kind"] in ("Video", "VideoTransition")}
    assert want - have == set()


def test_every_catalogued_effectcraft_id_has_a_row():
    have = {r["id"] for r in ROWS if r["engine"] == "ec"}
    assert {e["id"] for e in inv.effectcraft()} - have == set()


def test_scope_tags():
    fc = lambda id_, kind="Video", category=(), folder=None: inv.scope_fc({"id": id_, "kind": kind, "category": list(category), "folder": folder})  # noqa: E731
    assert fc("gaussian_blur", category=("Video Effects", "Blur & Sharpen")) == "in"
    assert fc("volume_a", "Audio").startswith("out: audio")
    assert fc("warp_stabilizer", category=("Video Effects", "Distort")).startswith("out: needs tracking")
    assert fc("vr_glow", category=("Video Effects", "Immersive Video"), folder="Immersive Video") == "out: VR / 360 only"
    assert fc("band_slide", "VideoTransition", ("Obsolete", "Video Transitions")).startswith("out: obsolete")
    assert fc("barn_doors", "VideoTransition", ("Legacy", "Video Transitions")) == "in"  # already in the model vocabulary
    assert inv.scope_ec("ec.audio.reverb").startswith("out: audio")
    assert inv.scope_ec("ec.stylize.glow") == "in"


def test_the_ec_catalogue_is_read_by_table_row(tmp_path):
    md = tmp_path / "effects.md"
    md.write_text("# Effects\n\n## Blur & Sharpen\n\n| Name | Id | Params |\n|---|---|---|\n"
                  "| Gaussian Blur | `ec.blur.gaussian` | 3 | GPU | 32 | Implemented |\n\n## Audio\n\n| Reverb | `ec.audio.reverb` | 5 |  | 32 | Implemented |\n", encoding="utf-8")
    rows = inv.effectcraft(md)
    assert [(r["id"], r["folder"], r["params"], r["scope"]) for r in rows] == [
        ("ec.blur.gaussian", "Blur & Sharpen", 3, "in"), ("ec.audio.reverb", "Audio", 5, "out: audio is never analysed or changed")]


def test_auto_probe_stops_at_the_first_setting_that_draws(tmp_path, monkeypatch):
    """Defaults draw nothing, parameter a at its top draws nothing, parameter b at its top draws: the probe is "b=5"."""
    fill = tmp_path / "fill.mp4"
    row = {"id": "gaussian_blur", "scope": "in", "params": [
        {"id": "a", "type": "float", "min": 0.0, "max": 1.0, "default": {"Float": 0.0}},
        {"id": "b", "type": "float", "min": 0.0, "max": 5.0, "default": {"Float": 0.0}}]}
    flat = np.zeros((rc.N, rc.H, rc.W, 3), np.uint8)

    def render(p, work):
        fx = ck.find_all(p, "effect", "gaussian_blur")[0]
        hot = flat.copy()
        if fx["params"].get("b", {}).get("value", {}).get("Float") == 5.0:
            hot[rc.EFFECT[0]:rc.EFFECT[1]] = 90
        return hot
    monkeypatch.setattr(rc, "render", render)
    got = ck.case_fc_effect(row, tmp_path, flat, fill)
    assert (got["renders"], got["probe"]) == (True, "b=5")
    row["params"] = row["params"][:1]  # without b nothing draws: false, after trying the defaults and a
    got = ck.case_fc_effect(row, tmp_path, flat, fill)
    assert (got["renders"], got["probe"]) == (False, "") and "no change after 2 settings" in got["note"]


def test_find_all_walks_the_whole_project():
    p = rc.project(rc.template())
    assert len(ck.find_all(p, "effect", "motion")) == 2  # one per slot clip


def test_matte_below_adds_one_opaque_track_under_the_slots():
    p = rc.project(rc.template())
    before, next_id = len(rc.sequence(p)["video_tracks"]), p["next_id"]
    st.matte_below(p, (0.0, 0.0, 1.0, 1.0))
    tracks = rc.sequence(p)["video_tracks"]
    assert len(tracks) == before + 1 and p["next_id"] > next_id
    under = tracks[0]["items"][0]
    assert p["items"][str(under["item"])]["kind"]["Media"]["media"] == {"Generator": {"ColorMatte": {"color": [0.0, 0.0, 1.0, 1.0]}}}
    assert (under["start"], under["duration"]) == (0, rc.fb.tk(rc.N))
    assert tracks[1]["items"][0]["start"] == 0 and len(ck.find_all(p, "effect", "opacity")) == 3


def test_toggles_switch_on_what_a_setting_needs():
    assert st.lumetri_toggles("exposure") == {}
    assert set(st.lumetri_toggles("vignette_feather")) == {"vignette_on", "vignette_amount"}
    assert set(st.lumetri_toggles("look_intensity")) == {"creative_on", "look"}
    assert set(st.lumetri_toggles("hsl_blur")) == {"hsl_on", "hsl_hue_shift"} and set(st.lumetri_toggles("hsl_sat")) == {"hsl_on"}
    text = st.prefix_toggles(st.TEXT_TOGGLE)
    assert set(text("stroke_color")) == {"stroke", "stroke_width"} and set(text("stroke_width")) == {"stroke"}
    assert set(text("shadow_angle")) == {"shadow", "shadow_distance"} and text("size") == {}


def test_mask_is_a_closed_ellipse_with_the_asked_settings():
    m = st.mask("Subtract", inverted=True, feather=12.0)
    path = m["path"]["value"]["Path"]
    assert path["closed"] and len(path["vertices"]) == 4
    assert (m["mode"], m["inverted"], m["feather"]["value"]["Float"]) == ("Subtract", True, 12.0)
    assert path["vertices"][0]["p"] == {"x": rc.W / 2, "y": rc.H / 2 - 120.0}


def test_keyed_position_has_three_keys_on_the_first_clip_only():
    p = st.keyed_position(rc.project(rc.template()), "Hold")
    first, second = ck.find_all(p, "effect", "motion")
    keys = first["params"]["position"]["keyframes"]
    assert [k["interp"] for k in keys] == ["Hold", "Hold", "Linear"] and "keyframes" not in second["params"]["position"]


@pytest.mark.render
@needs_cli
def test_sample_of_ids_renders_through_the_checks(tmp_path):
    saved, rc.fb.capability = rc.fb.capability, lambda: {}
    try:
        rows = {(r["field"], r["id"]): r for r in ck.measure_fc(tmp_path, 2, only=["gaussian_blur", "cross_dissolve", "invert"])}
    finally:
        rc.fb.capability = saved
    assert rows[("effect", "gaussian_blur")]["renders"] and rows[("effect", "invert")]["renders"] and rows[("transition", "cross_dissolve")]["renders"]


@pytest.mark.render
@needs_cli
def test_masks_and_keying_draw(tmp_path):
    saved, rc.fb.capability = rc.fb.capability, lambda: {}
    try:
        fill = rc.fill_clip(tmp_path)
        masks = {r["id"]: r for r in st.measure_masks(tmp_path / "m", fill, 2)}
        keying = {r["id"]: r for r in st.measure_keying(tmp_path / "k", 2)}
    finally:
        rc.fb.capability = saved
    assert masks["mode=Add"]["renders"] and masks["mode=None"]["renders"] and masks["inverted"]["renders"]
    assert keying["ultra_key"]["renders"]
