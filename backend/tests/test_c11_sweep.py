"""C11 Q1: the fixed sweep, with a fake renderer whose picture is a known function of the settings (the real one needs EffectCraft and footage)."""
import json

import numpy as np
import pytest

from app import ec
from tools import ec_deps
from tools import real_recipes as rr
from tools import real_sweep as rs

BOOL = {"id": "only", "type": "bool", "default": False}
CHOICE = {"id": "mode", "type": "choice", "default": 0, "options": ["a", "b", "c"]}
FLOAT = {"id": "radius", "type": "float", "default": 5.0}
POINT = {"id": "p", "type": "point2", "default": [0.0, 0.0]}


def test_values_never_repeat_the_base_value():
    assert rr.values(BOOL) == [True]  # no base given: the old answer
    assert rr.values(BOOL, True) == [False]  # the base already flipped it: the only change left is back to the default
    assert rr.values(CHOICE) == [1, 2]
    assert rr.values(CHOICE, 2) == [0, 1]  # the default comes back, the base's own option does not
    assert rr.values(FLOAT, 20.0) == [5.0, 1.0, 100.0, -50.0, 0.0, 50.0]  # default first, 20.0 (the base) and nothing equal to it
    assert 20.0 not in rr.values(FLOAT, 20.0) and rr.values(FLOAT)[0] == 20.0  # no base: the first far value is default * 4
    here = [0.3 * rr.rc.W, 0.3 * rr.rc.H]  # the base put the point where the first try would
    assert here not in rr.values(POINT, here) and len(rr.values(POINT, here)) == 3
    assert len(rr.values(POINT)) == 4


class Fake:
    """EffectCraft replaced by a function: an op list in, a picture out. `show(settings, frames)` is the ground truth."""

    def __init__(self, monkeypatch, effect, cat, show):
        self.ran, self.show = {}, show
        monkeypatch.setattr(rs.ec, "catalogue", lambda: {effect: cat})
        monkeypatch.setattr(rs.ec, "_run", lambda ops, mov: self.ran.setdefault(mov.name, ops) is not None)
        monkeypatch.setattr(rs.rc, "decode_rgba", self.decode)

    def decode(self, mov):
        ops = self.ran[mov.name]
        s = {o[1]["path"].split("/")[-1]: o[1]["value"] for o in ops if o[0] == "prop.set"}
        frames = next(o[1]["n"] for o in ops if o[0] == "frames")
        return np.full((4, 2, 2, 4), int(self.show(s, frames)), np.uint8)


def sweep(monkeypatch, tmp_path, effect, cat, show, probe=None, todo=None):
    fake = Fake(monkeypatch, effect, cat, show)
    build = lambda sets, n: [("frames", {"n": n})] + [("prop.set", {"path": f"effects/#1/{p}", "value": v}) for p, v in sets]  # noqa: E731
    found: dict = {}
    rows = {effect: {"probe": json.dumps(probe)}} if probe else {}
    out = rs.sweep_effect(effect, todo or list(cat), rows, tmp_path, tmp_path, tmp_path / "w", build, "test route", found)
    return {r["id"]: r for r in out}, found, fake


def test_sweep_flips_a_bool_the_probe_already_set(monkeypatch, tmp_path):
    """The old blind spot: the base held only=True and the one value tried was True, so the diff was 0 by construction."""
    rows, _, _ = sweep(monkeypatch, tmp_path, "ec.fake.fx", {"only": BOOL}, lambda s, n: 0 if s.get("only") else 60, probe={"only": True})
    r = rows["ec.fake.fx.only"]
    assert r["renders"] is True and r["probe"] == "only=False"  # back to the default is the change that shows
    assert r["note"].startswith("real footage") and r["note"].endswith(f"[{rs.RESWEEP}]")  # capfile.REAL needs the start, the why needs the end


def test_a_setting_that_shows_only_beside_a_companion_stays_flat_and_names_it(monkeypatch, tmp_path):
    """radius changes the picture only in mode c (index 2): alone and with every switch nothing, beside mode=c something."""
    show = lambda s, n: s.get("radius", 5.0) if s.get("mode") == 2 else 0  # noqa: E731
    rows, found, _ = sweep(monkeypatch, tmp_path, "ec.fake.fx", {"radius": FLOAT, "mode": CHOICE}, show, todo=["radius"])
    r = rows["ec.fake.fx.radius"]
    assert r["renders"] is False and "shows once mode=c is set (companion, peak 15.0)" in r["note"]  # radius 20 against the default 5, in mode c: 15 levels
    assert found == {"ec.fake.fx.radius": {"with": {"mode": "c"}}}  # the option's name, the form of the vocabulary's `with`


def test_a_setting_nothing_makes_show_has_no_companion(monkeypatch, tmp_path):
    rows, found, _ = sweep(monkeypatch, tmp_path, "ec.fake.fx", {"radius": FLOAT, "mode": CHOICE}, lambda s, n: 0, todo=["radius"])
    assert rows["ec.fake.fx.radius"]["renders"] is False and found == {}
    assert "no change at any value alone or with every switch on, best peak 0.0" in rows["ec.fake.fx.radius"]["note"]


def test_a_flat_simulation_setting_gets_the_long_window(monkeypatch, tmp_path):
    """A simulation that needs more than 60 frames to show: flat at frames_for (60), drawing at LONG_FRAMES."""
    show = lambda s, n: 80 if n >= rs.LONG_FRAMES and s.get("radius") == 20.0 else 0  # noqa: E731
    rows, _, fake = sweep(monkeypatch, tmp_path, "ec.sim.fake", {"radius": FLOAT}, show)
    r = rows["ec.sim.fake.radius"]
    assert r["renders"] is True and r["probe"] == f"radius=20.0 ({rs.LONG_FRAMES} frames)"
    assert {o[1]["n"] for ops in fake.ran.values() for o in ops if o[0] == "frames"} == {60, rs.LONG_FRAMES}


def test_an_effect_that_is_not_a_simulation_is_not_given_the_long_window(monkeypatch, tmp_path):
    rows, _, fake = sweep(monkeypatch, tmp_path, "ec.fake.fx", {"radius": FLOAT}, lambda s, n: 80 if n >= rs.LONG_FRAMES else 0)
    assert rows["ec.fake.fx.radius"]["renders"] is False
    assert {o[1]["n"] for ops in fake.ran.values() for o in ops if o[0] == "frames"} == {30}


def test_companions_sharing_the_settings_first_word_come_before_the_others():
    cat = {"fill": {"type": "bool", "default": False}, "l2_type": {"type": "choice", "default": 0, "options": ["off", "spot", "point"]},
           "l2_major": {"type": "float", "default": 1.0}, "l1_type": {"type": "choice", "default": 0, "options": ["off", "spot"]}}
    assert ec_deps.companions(cat, "l2_major") == [("l2_type", 1), ("l2_type", 2), ("fill", True), ("l1_type", 1)]
    assert ec_deps.stem("light/intensity") == "light" and ec_deps.stem("l2_major") == "l2"


def test_filmcrafts_companions_come_back_in_the_template_form():
    cat = {"fill": {"type": "bool", "default": {"Bool": False}}, "setting": {"type": "choice", "default": {"Choice": 0}, "options": ["Default", "Custom"]},
           "tolerance": {"type": "float", "default": {"Float": 50.0}}}
    assert rs.fc_companions(cat, "tolerance") == [("fill", True), ("setting", "Custom")]  # a bool flipped, a choice by its option's name
    assert rs.fc_companions(cat, "fill") == [("setting", "Custom")]  # never the setting itself


def test_the_graded_green_clip_has_shades_near_the_key_colour_and_a_skin_coloured_box(tmp_path):
    """green_clip is one exact green: a key setting that acts on near-green pixels has nothing to act on there."""
    from tools import engine_structural as st
    from tools import render_check as rc
    flat, graded = st.green_clip(tmp_path / "a"), st.graded_green_clip(tmp_path / "b")
    f0, g0 = rc.decode_rgba(flat)[0].astype(int), rc.decode_rgba(graded)[0].astype(int)
    field = (slice(5, 60), slice(5, 60))  # a corner of the field, outside the box (which starts at a quarter of the frame)
    assert f0[field][..., 0].std() < 2  # the old fixture: red is 0 everywhere in the field
    assert g0[field][..., 0].std() > 8 and g0[field][..., 1].mean() > 180 and g0[field][..., 0].mean() < 80  # still green, with shades around it
    centre = g0[rc.H // 2, rc.W // 2]
    assert abs(centre[0] - 0xC0) < 30 and abs(centre[1] - 0x80) < 30 and abs(centre[2] - 0x60) < 30  # the box is skin, not red


def test_every_flat_row_names_the_resweep_or_the_named_reason_it_could_not_be_swept():
    """D1 of C11: all 589 rows that drew nothing were tried again with the fixed sweep. A setting says so (or says it had no option to try); an effect or a
    FilmCraft layer row keeps its own named reason. The reasons live on the table rows (rows off the menu are only there)."""
    from tools import capfile, vocab_gen
    said = [r for r in capfile.read() if "why" in r]
    named = {vocab_gen.NO_INPUT, vocab_gen.EMPTY_ENUM, *vocab_gen.WHY_NAMED.values()}
    probed = lambda r: r["field"] == "effect" and "ec_probe --c11" in r["why"]  # noqa: E731  a C11 effect: the probe of four routes is its re-test
    bad = [r["id"] for r in said if capfile.RESWEEP not in r["why"] and r["why"] not in named and not probed(r)]
    assert bad == []
    assert sum(capfile.RESWEEP in r["why"] for r in said) >= 550  # the 561 settings of the run, give or take a later re-measure


def test_every_companion_a_sweep_found_is_on_its_row():
    import json
    import re

    from tools import capfile, vocab_gen
    voc = {(v["engine"], v["id"]): v for v in json.loads(vocab_gen.OUT.read_text(encoding="utf-8"))}
    for r in capfile.read():
        m = re.search(r"shows once (\S+?)=(.+?) is set \(companion", r["note"])
        if r["via"] == "sweep" and m and (v := voc.get((r["engine"], r["id"]))) and v.get("drew") is False:
            assert m[1] in v.get("with", {}), (r["id"], m[1])  # the row stays flat alone and carries the setting that makes it show


def test_named_settings_split_an_ec_id_on_its_last_dot_and_an_fc_id_on_its_first_and_reject_an_unknown_one():
    got = rs.named_settings(["ec.noise.removegrain.sampling/samplingProcess", "lumetri.basic_on", "lumetri.hsl_on", "ec.stylize.glow.radius"])
    assert got == ({"ec.noise.removegrain": ["sampling/samplingProcess"], "ec.stylize.glow": ["radius"]}, {"lumetri": ["basic_on", "hsl_on"]})
    with pytest.raises(SystemExit, match="lumetri.nope: not a setting of lumetri"):
        rs.named_settings(["lumetri.nope"])


def test_flat_targets_are_the_drew_false_settings_with_a_value_to_try(monkeypatch, tmp_path):
    vocab = tmp_path / "vocabulary.json"
    rowsj = [{"engine": "ec", "field": "param", "id": "ec.x.radius", "spec": FLOAT, "drew": False},
             {"engine": "ec", "field": "param", "id": "ec.x.mode", "spec": CHOICE},  # draws: not a target
             {"engine": "ec", "field": "param", "id": "ec.x.src", "spec": {"id": "src", "type": "choice", "default": 0, "options": []}, "drew": False},  # no option to try
             {"engine": "fc", "field": "param", "id": "blur.amount", "spec": FLOAT, "drew": False}]  # FilmCraft has its own sweep
    vocab.write_text(json.dumps(rowsj), encoding="utf-8")
    monkeypatch.setattr(rs.rcheck, "VOCAB", vocab)
    monkeypatch.setattr(rs.ec, "catalogue", lambda: {"ec.x": {"radius": FLOAT, "mode": CHOICE, "src": rowsj[2]["spec"]}})
    assert rs.flat_targets() == {"ec.x": ["radius"]}
