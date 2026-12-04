"""The pair generator (tools/synth_pairs.py): the same seed gives the same 2,400 specs, the counts equal the plan's table, every spec
builds two valid templates that differ by exactly the labelled edit, and the visibility check keeps or drops clips by exact numbers."""
import collections
from pathlib import Path

import numpy as np
import pytest

from app import convert, ir
from tools import synth_pairs as sp
from tools import t0_prep

INDEX = [{"id": f"v{i}", "kind": "video"} for i in range(1500)] + [{"id": f"p{i}", "kind": "photo"} for i in range(500)]
KIND = {e["id"]: e["kind"] for e in INDEX}


def fills(spec):
    return [Path(f"{m}_photo.mp4" if KIND[m] == "photo" else f"{m}_vid.mp4") for m in spec["media"]]  # none exists: placeholders are drawn


@pytest.fixture(scope="module")
def specs():
    return sp.specs(INDEX)


def test_the_same_seed_gives_the_same_specs(specs):
    assert sp.specs(INDEX) == specs
    assert sp.specs(INDEX, seed=1) != specs


def test_the_counts_equal_the_plans_table(specs):
    by = collections.Counter(s["group"] for s in specs)
    priority, tail = sp.effect_ids()
    assert len(specs) == sp.N_PAIRS == 2400
    assert by == {"effect": 20 * 24 + 40 * 4, "overlay": 320, "camera": 320, "speed": 160, "text": 215, "transition": 105, "layout": 90, "mask": 70, "none": 480}
    ids = collections.Counter(s["id"] for s in specs if s["group"] == "effect")
    assert {ids[i] for i in priority} == {24} and {ids[i] for i in tail} == {4}
    assert not set(priority) & set(tail) and len(priority) == 20
    assert collections.Counter(s["id"] for s in specs if s["group"] == "camera") == sp.CAMERA
    assert sum(by[g] for g in by if g != "none") / len(specs) == 0.8  # no-edit clips are 20%


def test_every_batch_slice_has_the_same_mix(specs):
    whole = collections.Counter(s["group"] for s in specs)
    for part in (specs[:1000], specs[1000:1900], specs[1900:]):
        got = collections.Counter(s["group"] for s in part)
        for g, n in whole.items():
            assert abs(got[g] / len(part) - n / len(specs)) < 0.02, g


def test_sources_are_varied_and_fit_the_clip(specs):
    use = collections.Counter(m for s in specs for m in s["media"])
    assert max(use.values()) <= 6
    seen = collections.defaultdict(set)
    for s in specs:
        assert len(set(s["media"])) == len(s["media"])
        seen[s["group"], s["id"]].update(s["media"])
    assert all(len(seen["effect", i]) >= 12 for i in sp.effect_ids()[0])
    assert all(KIND[m] == "video" for s in specs if s["group"] == "speed" for m in s["media"])  # a still shows no speed
    assert all(len(s["media"]) == sp.assets(s["group"], s["id"]) + s["k"] for s in specs)


@pytest.fixture(scope="module")
def built(specs):
    return [(s, *sp.build(s, fills(s))) for s in specs]


def test_every_spec_builds_valid_templates_that_tile_their_frames(built):
    for s, after, before, window in built:
        for t in (after, before):
            if t is None:
                continue
            assert t.n_frames == s["n"] and t.slots[0].start == 0 and t.slots[-1].end == t.n_frames, s["i"]
            assert all(a.end == b.start for a, b in zip(t.slots, t.slots[1:])) and ir.expand(ir.compact(t)) == t
        assert 0 <= window[0] < window[1] <= s["n"], s["i"]
        assert (before is None) == (s["group"] == "none")
    assert sp.FRAMES[0] <= min(s["n"] for s, *_ in built)
    for s, *_ in built:  # only a text preset runs longer than a transition clip: its whole animation, then a hold
        assert s["n"] <= (sp.preset_frames(s["id"]) + sp.PRESET_HOLD if s["group"] == "text" and s["id"] != "plain" and s["n"] > sp.TRANSITION_FRAMES[1] else sp.TRANSITION_FRAMES[1])


def test_the_converter_draws_every_kind_of_clip_without_a_loss(built):
    seen = set()
    for s, after, before, _ in built[::3]:  # a third of them: the converter is the slow part
        for t in (after, before):
            if t is not None:
                assert [r for r in convert.to_project(t)[1] if not r["kind"].startswith("text_preset")] == [], (s["group"], s["id"])
        seen.add(s["group"])
    assert seen == {"effect", "overlay", "camera", "speed", "text", "transition", "layout", "mask", "none"}


def test_the_after_clip_carries_the_labelled_edit_and_the_before_clip_does_not(built):
    for s, after, before, (a, b) in built:
        g, id_ = s["group"], s["id"]
        if g == "none":
            assert (after.effects, after.overlays, after.texts) == ([], [], []) and after.slots[0].camera.value == "static"
            continue
        assert before.effects == [] and before.texts == [] and before.slots[0].camera.value == "static"  # before is plain, bar the mask clip's picture
        if g == "effect":
            e = after.effects[0]
            assert (e.type.value, e.start, e.end, (a, b)) == (id_, a, b, (a, b))
            assert (b - a >= int(s["n"] * 0.6)) if s["long"] else (3 <= b - a <= 10)
        elif g == "overlay":
            assert len(after.overlays) == s["k"] and before.overlays == []
        elif g == "mask":
            assert after.overlays[0].masks[0].shape == id_ and before.overlays[0].masks == [] and len(after.overlays[0].keys) == 1
        elif g == "camera":
            assert after.slots[0].camera.value == id_ and len(after.slots[0].camera_path) >= 2
        elif g == "speed":
            sl = after.slots[0]
            assert (sl.reverse if id_ == "reverse" else sl.speed != [(0.0, 1.0)]) and sl.speed_ramp == (id_ == "ramp")
        elif g == "text":
            x = after.texts[0]
            assert (x.anim_in.value == "none") == (id_ == "plain") and (id_ == "plain" or x.anim_in.value == id_) and (x.start, x.end) == (a, b)
            assert id_ == "plain" or b - a >= sp.preset_frames(id_)  # a preset cut short draws nothing (cardFlipIn in 14 frames)
        elif g == "transition":
            assert after.transitions[0].type.value == id_ and before.transitions[0].type.value == "cut" and len(after.slots) == 2
        elif g == "layout":
            assert after.slots[0].layout.value == id_ and before.slots[0].layout.value == "single"


def test_the_same_spec_and_fills_give_the_same_pair(specs):
    s = specs[7]
    assert sp.build(s, fills(s)) == sp.build(s, fills(s))


def test_visibility_uses_the_strength_floor_for_long_effects_only():
    flash, long_, overlay = ({"group": "effect", "long": False}, {"group": "effect", "long": True}, {"group": "overlay", "long": False})
    assert sp.visible(flash, {"mean": 3.0, "changed": 0.0}) and not sp.visible(flash, {"mean": 2.9, "changed": 0.019})
    assert not sp.visible(long_, {"mean": 7.9, "changed": 0.29}) and sp.visible(long_, {"mean": 8.0, "changed": 0.0}) and sp.visible(long_, {"mean": 0.0, "changed": 0.30})
    assert sp.visible(overlay, {"mean": 1.0, "changed": 0.02})  # a small picture changes few pixels but plainly
    text = {"group": "text", "long": False}
    assert sp.visible(text, {"mean": 0.9, "changed": 0.004}) and not sp.visible(text, {"mean": 0.9, "changed": 0.0039})  # a word is about 1% of the frame


def test_measure_is_exact_on_a_known_difference(monkeypatch):
    from tools import compare_render as cr  # noqa: PLC0415
    plain = [np.zeros((480, 270, 3), np.uint8) for _ in range(10)]
    edited = [f.copy() for f in plain]
    for f in edited[4:8]:
        f[:240, :] = 200  # the top half of frames 4 to 7
    monkeypatch.setattr(cr, "frames", lambda p: edited if p == Path("after") else plain)
    assert sp.measure(Path("before"), Path("after"), (4, 8)) == {"mean": 100.0, "changed": 0.5}
    assert sp.measure(Path("before"), Path("after"), (0, 8)) == {"mean": 50.0, "changed": 0.25}  # half the window is untouched
    assert sp.measure(Path("before"), Path("after"), (0, 4)) == {"mean": 0.0, "changed": 0.0}


def test_plan_is_written_once_and_a_later_batch_extends_it(tmp_path):
    p = tmp_path / "plan.jsonl"
    first = sp.plan(5, INDEX, p)
    assert [r["i"] for r in first] == [0, 1, 2, 3, 4] and all(r["spec"]["media"] == r["media"] for r in first)
    assert sp.plan(5, INDEX, p) == first
    more = sp.plan(8, INDEX, p)
    assert more[:5] == first and [r["i"] for r in more] == list(range(8)) and len(p.read_text().splitlines()) == 8
    assert sp.plan(3, INDEX, p) == first[:3]


def test_t0_prep_keeps_pair_records():
    assert t0_prep.usable({"source": "synthetic_pair", "effects": True})
    assert not t0_prep.usable({"source": "synthetic", "effects": True})


def _render(monkeypatch, tmp_path, spec, measured):
    """synth_local.render_reel in pairs mode with the renderer, ffmpeg and the pixel measure replaced: only the drop / keep logic runs."""
    import json  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415
    from tools import synth_local as L  # noqa: PLC0415
    for k, v in (("MODE", "pairs"), ("OUT", tmp_path), ("EFFECTS", True)):
        monkeypatch.setattr(L, k, v)
    calls = []
    monkeypatch.setattr(L.export, "export", lambda t, out, **kw: (calls.append(Path(out).name), Path(out).write_bytes(b"x"), [])[2])
    monkeypatch.setattr(L.sr, "shrink", lambda p: None)
    monkeypatch.setattr(L.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=json.dumps({"streams": [{"nb_read_frames": str(spec["n"]), "width": 544, "height": 960}]})))
    monkeypatch.setattr(sp, "measure", lambda *a: dict(measured))
    by_id = {m: {"path": f"{m}_vid.mp4", "source_hint": "other"} for m in spec["media"]}
    row = {"i": 0, "r": spec["r"], "media": spec["media"], "sha1": "h", "spec": spec}
    return L.render_reel(row, by_id), L.OUT / "out" / L.reel_name(0), calls


def test_a_visible_edit_is_kept_with_its_pair_record(monkeypatch, tmp_path, specs):
    spec = next(s for s in specs if s["group"] == "camera")
    res, d, calls = _render(monkeypatch, tmp_path, spec, {"mean": 20.0, "changed": 0.5})
    rec = __import__("json").loads((d / "record.json").read_text())
    assert res["status"] == "ok" and calls == ["reel.mp4", "before.mp4"] and (d / "before.mp4").exists()
    assert rec["source"] == "synthetic_pair" and rec["pair"]["id"] == spec["id"] and rec["pair"]["mean"] == 20.0 and t0_prep.usable(rec)


def test_an_edit_that_does_not_show_is_dropped_not_relabelled(monkeypatch, tmp_path, specs):
    spec = next(s for s in specs if s["group"] == "effect" and s["long"])
    res, d, _ = _render(monkeypatch, tmp_path, spec, {"mean": 1.0, "changed": 0.01})
    assert res == {"i": 0, "status": "dropped", "group": "effect", "id": spec["id"], "long": True, "mean": 1.0, "changed": 0.01} and not d.exists()


def test_a_no_edit_clip_has_no_twin_and_is_never_measured(monkeypatch, tmp_path, specs):
    spec = next(s for s in specs if s["group"] == "none")
    res, d, calls = _render(monkeypatch, tmp_path, spec, {"mean": 0.0, "changed": 0.0})
    assert res["status"] == "ok" and calls == ["reel.mp4"] and not (d / "before.mp4").exists()
