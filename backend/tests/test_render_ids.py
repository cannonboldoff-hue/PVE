"""Capability table (docs/capability.json) and the per-id render tests behind it.

The fast tests check the table's shape and that it covers the whole vocabulary. The `render` tests export one tiny
project per id with filmcraft-cli (transitions through the converter) and need tools-bin; run them with
`pytest -m render`. All cases run once, three at a time, in one fixture; each id is then its own test."""
import json
from typing import get_args

import pytest

from app import convert, ec, ir
from tools import capfile
from tools import render_check as rc

ROWS = capfile.converter_rows(json.loads(rc.CAPABILITY.read_text(encoding="utf-8")))  # the raw rows are tests/test_engine_check.py's
KEYS = capfile.KEYS
C11_FLAT = tuple(f"ec.{i}" for i in ("channel.blend", "channel.calculations", "channel.cccomposite", "channel.removecolormatting", "color.ociofile", "key.innerouter",
                                     "key.keycleaner", "matte.refinehard", "matte.refinesoft", "utility.applylut", "utility.growbounds"))  # C11: written, measured drawing nothing through export; named, so any other filter going flat still fails
ASSUMED = {r["id"] for r in ROWS if r.get("assumed") or r["note"].startswith(capfile.REAL)}  # the user decided these draw; a synthetic-clip render cannot confirm them (tools/real_check.py measured some on real footage)


def ids(field: str) -> set[str]:
    return {r["id"] for r in ROWS if r["field"] == field}


def test_capability_rows_have_one_shape():
    assert all(set(r) - {"assumed", "why", "with"} == KEYS for r in ROWS)  # `assumed`: the user decided it draws; `why`: it draws nothing
    assert len({(r["field"], r["id"]) for r in ROWS}) == len(ROWS)  # no id twice in a field
    assert all(r["via"] == "converter" and r["scope"] == "in" for r in ROWS)
    assert all(r["renders"] in (True, False, None) for r in ROWS)
    assert all(not r["renders"] or r["writes"] for r in ROWS)  # drawn implies written


def test_capability_covers_the_vocabulary():
    assert ids("transition") == set(rc.real(ir.TransitionType))
    assert ids("transition_param") == {f"{i}.{k}" for i, k in rc.param_cases()}
    assert ids("effect") == set(rc.real(ir.EffectType))
    assert ids("effect_param") == {i for i, _, _ in rc.grade_tasks()} and set(rc.SHOWN) <= set(rc.real(ir.EffectType))
    assert ids("blend") == set(rc.BLEND_MODES) and ids("mask") == set(convert.MASK_CASES) == set(rc.MASK_VARIANTS) | {"on_layer", "on_effect"}
    assert ids("text_style") == set(convert.TEXT_STYLE_CASES) == set(rc.TEXT_STYLE_VARIANTS)
    assert ids("font") == set(convert.FONT_CASES) and ids("lut") == {"cube"} and ids("cutout") == {"roto"} and ids("text_behavior") == set(get_args(ir.TextBehavior)) - {"none"}
    assert ids("slow_motion") == set(convert.SLOW_MOTION)
    assert ids("caption") == set(convert.CAPTION_CASES) == set(rc.CAPTION_VARIANTS)
    assert ids("shape_style") == set(convert.SHAPE_STYLE_CASES) == set(rc.SHAPE_STYLE_VARIANTS)
    assert ids("key_ease") == set(ir.Interp.__args__) == set(rc.EASE_KINDS)
    assert ids("key") == set(rc.KEY_SHOWN) <= set(convert.CLIP_EFFECTS)
    assert ids("text_preset") == {i for i in rc.real(ir.TextAnim) if i != "none"}
    assert ids("overlay") == set(rc.real(ir.OverlayKind)) - {"picture"}  # a picture is the user's shot: nothing to measure
    assert all(f in ids(f) for f in rc.MOTION)  # a row per motion field, its id the field name
    assert ids("effect_strength") == set(convert.EFFECT_PRIMARY) and ids("layer") == {"rotation"}
    assert ids("crop") == set(rc.CROP_CASES)


def test_every_written_part_is_measured_and_renders():
    """A converter writer must not point at a part the table says does not draw."""
    bad = [(f, i) for f, i in convert.WRITERS if (f, i) in convert.capability() and convert.capability()[(f, i)]["renders"] is False]
    assert not bad


@pytest.fixture(scope="module")
def measured():
    return {(r["field"], r["id"]): r for r in rc.run("all", jobs=3)}


@pytest.mark.render
@pytest.mark.parametrize("id_", [i for i in rc.real(ir.TransitionType) if i not in ASSUMED])
def test_transition_renders(id_, measured):
    row = measured["transition", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", rc.BLEND_MODES)
def test_blend_mode_changes_the_layer_against_normal(id_, measured):
    row = measured["blend", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", sorted(rc.KEY_SHOWN))
def test_key_takes_the_green_out_of_the_shot(id_, measured):
    row = measured["key", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", rc.EASE_KINDS)
def test_key_easing_moves_the_bar_differently(id_, measured):
    row = measured["key_ease", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", convert.TEXT_STYLE_CASES)
def test_text_style_changes_the_text(id_, measured):
    row = measured["text_style", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", convert.FONT_CASES)
def test_font_draws_other_than_the_fallback(id_, measured):
    row = measured["font", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", convert.CAPTION_CASES)
def test_caption_is_burned_in_inside_its_window(id_, measured):
    row = measured["caption", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", sorted(convert.MASK_CASES))
def test_mask_cuts_what_it_is_on(id_, measured):
    row = measured["mask", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", [i for i, _, _ in rc.grade_tasks()])
def test_grade_setting_changes_the_picture(id_, measured):
    row = measured["effect_param", id_]
    assert row["renders"] or id_ in rc.GRADE_FLAT, row["note"]
    assert not (row["renders"] and id_ in rc.GRADE_FLAT), f"{id_} now draws: take it out of GRADE_FLAT"


@pytest.mark.render
@pytest.mark.parametrize("case", [f"{i}.{k}" for i, k in rc.param_cases()])
def test_transition_param_changes_the_picture(case, measured):
    row = measured["transition_param", case]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", [i for i in rc.real(ir.EffectType) if not i.startswith("ec.") and i not in ASSUMED])
def test_effect_renders(id_, measured):
    row = measured["effect", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", list(convert.EFFECT_PRIMARY))
def test_effect_at_strength_zero_leaves_the_picture(id_, measured):
    row = measured["effect_strength", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")
@pytest.mark.parametrize("id_", [i for i in rc.real(ir.TextAnim) if i != "none"])
def test_text_preset_renders(id_, measured):
    row = measured["text_preset", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")
@pytest.mark.parametrize("id_", list(ec.GENERATORS))
def test_generated_look_renders(id_, measured):
    row = measured["effect", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")
@pytest.mark.parametrize("id_", [i for i in ec.FILTERS if i not in ASSUMED and i not in C11_FLAT])
def test_ec_filter_renders_at_export(id_, measured):
    row = measured["effect", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")
@pytest.mark.parametrize("id_", C11_FLAT)
def test_ec_filter_registered_as_flat_is_still_written_and_still_draws_nothing(id_, measured):
    """C11 D2: the converter writes it (H7), the export shows no change. One that starts drawing fails here, so its `drew: false` gets cleared."""
    row = measured["effect", id_]
    assert row["writes"] and row["renders"] is False, row["note"]


@pytest.mark.render
@pytest.mark.parametrize("kind", ["shape", "frame", "progress_bar"])
def test_overlay_renders(kind, measured):
    row = measured["overlay", kind]
    assert row["renders"], row["note"]


@pytest.mark.render
def test_collage_boxes_render(measured):
    row = measured["tiles", "layout_boxes"]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("kind", rc.CROP_CASES)
def test_crop_renders(kind, measured):
    row = measured["crop", kind]
    assert row["renders"], row["note"]


@pytest.mark.render
def test_layer_rotation_renders(measured):
    row = measured["layer", "rotation"]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("field", list(rc.MOTION))
def test_motion_renders(field, measured):
    row = measured[field, field]
    assert row["renders"], row["note"]


@pytest.mark.render
def test_capability_file_is_current(measured):
    """docs/capability.json says what this run found; regenerate it with `python -m tools.render_check -j 3`."""
    # a setting of any effect but Color Grading is a `via: sweep` row (render_check.main files it apart), not a converter row
    now = {k: (r["writes"], r["renders"]) for k, r in measured.items() if k[1] not in ASSUMED and not (r["field"] == "effect_param" and not r["id"].startswith("lumetri."))}
    was = {(r["field"], r["id"]): (r["writes"], r["renders"]) for r in ROWS if r["id"] not in ASSUMED}
    assert now == was


@pytest.mark.render
def test_unknown_effect_id_is_caught(tmp_path):
    """The check itself works: an id FilmCraft does not know loads but changes no pixel."""
    fill = rc.fill_clip(tmp_path)
    base = rc.render(rc.project(rc.template(), fill), tmp_path / "base")
    p = rc.project(rc.template(), fill)  # written by hand: the converter would not write an id it does not know
    rc.slots_track(p)["items"][0]["effects"].append({"effect": "not_an_effect", "enabled": True, "params": {}})
    ok, _ = rc.judge(rc.diff(rc.render(p, tmp_path / "bad"), base), 0, rc.CUT, outside=False)
    assert not ok


@pytest.mark.render
def test_roto_brush_follows_a_moving_subject(measured):
    row = measured["cutout", "roto"]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", [b for b in get_args(ir.TextBehavior) if b != "none" and b not in ASSUMED])
def test_text_behavior_moves_the_text(id_, measured):
    row = measured["text_behavior", id_]
    assert row["renders"], row["note"]
