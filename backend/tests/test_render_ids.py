"""Capability table (docs/capability.json) and the per-id render tests behind it.

The fast tests check the table's shape and that it covers the whole vocabulary. The `render` tests export one tiny
project per id with filmcraft-cli (transitions through the converter) and need tools-bin; run them with
`pytest -m render`. All cases run once, three at a time, in one fixture; each id is then its own test."""
import json

import pytest

from app import convert, ec, ir
from tools import render_check as rc

ROWS = json.loads(rc.CAPABILITY.read_text(encoding="utf-8"))
KEYS = {"field", "id", "writes", "renders", "note"}


def ids(field: str) -> set[str]:
    return {r["id"] for r in ROWS if r["field"] == field}


def test_capability_rows_have_one_shape():
    assert all(set(r) == KEYS for r in ROWS)
    assert len({(r["field"], r["id"]) for r in ROWS}) == len(ROWS)  # no id twice in a field
    assert all(r["renders"] in (True, False, None) for r in ROWS)
    assert all(not r["renders"] or r["writes"] for r in ROWS)  # drawn implies written


def test_capability_covers_the_vocabulary():
    assert ids("transition") == set(rc.real(ir.TransitionType))
    assert ids("transition_param") == {f"{i}.{k}" for i, k in rc.param_cases()}
    assert ids("effect") == set(rc.real(ir.EffectType))
    assert ids("text_preset") == {i for i in rc.real(ir.TextAnim) if i != "none"}
    assert ids("overlay") == set(rc.real(ir.OverlayKind))
    assert all(f in ids(f) for f in rc.MOTION)  # a row per motion field, its id the field name
    assert ids("effect_strength") == set(convert.EFFECT_PRIMARY) and ids("layer") == {"rotation"}


def test_every_written_part_is_measured_and_renders():
    """A converter writer must not point at a part the table says does not draw."""
    bad = [(f, i) for f, i in convert.WRITERS if (f, i) in convert.capability() and convert.capability()[(f, i)]["renders"] is False]
    assert not bad


@pytest.fixture(scope="module")
def measured():
    return {(r["field"], r["id"]): r for r in rc.run("all", jobs=3)}


@pytest.mark.render
@pytest.mark.parametrize("id_", rc.real(ir.TransitionType))
def test_transition_renders(id_, measured):
    row = measured["transition", id_]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("case", [f"{i}.{k}" for i, k in rc.param_cases()])
def test_transition_param_changes_the_picture(case, measured):
    row = measured["transition_param", case]
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", [i for i in rc.real(ir.EffectType) if not i.startswith("ec.")])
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
@pytest.mark.parametrize("kind", ["shape", "frame", "progress_bar"])
def test_overlay_renders(kind, measured):
    row = measured["overlay", kind]
    assert row["renders"], row["note"]


@pytest.mark.render
def test_collage_boxes_render(measured):
    row = measured["tiles", "layout_boxes"]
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
    now = {k: (r["writes"], r["renders"]) for k, r in measured.items()}
    was = {(r["field"], r["id"]): (r["writes"], r["renders"]) for r in ROWS}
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
