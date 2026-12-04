"""E1 (tools/score_model.py): the gold labels score 1.0 against themselves on every track, one cut moved past the
tolerance drops only the cut tracks, and an unusable prediction is counted and scored as an empty template."""
import copy
import json

from app import ir
from tools import score_model as sm


def _reel():
    """A hand-built template: three shots (cuts at 100 and 200), one text with a fade-in, one dissolve."""
    return ir.expand({"v": 1, "key": "k", "n_frames": 300,
                      "slots": [{"id": "s01", "start": 0, "end": 100}, {"id": "s02", "start": 100, "end": 200},
                                {"id": "s03", "start": 200, "end": 300}],
                      "texts": [{"id": "t01", "start": 20, "end": 80, "text": "hello", "anim_in": "fadeIn"}],
                      "transitions": [{"after_slot": "s02", "type": "cross_dissolve", "start": 198, "end": 205}]})


def _score(pred, gold):
    total = {}
    sm.add_counts(total, pred, gold)
    return sm.report(total)


def test_identity_scores_one_on_every_track():
    r = _score(_reel(), _reel())
    assert r["macro_f1"] == 1.0
    for track in ("cut", "cut@2", "transition", "text", "text_anim"):
        assert r[track]["f1"] == 1.0, track


def test_a_cut_moved_past_tolerance_drops_only_the_cut_tracks():
    gold = _reel()
    moved = copy.deepcopy(ir.compact(gold))
    moved["slots"][0]["end"] = 103  # the cut at 100 -> 103, three frames (TOL is 2)
    moved["slots"][1]["start"] = 103
    r = _score(ir.expand(moved), gold)
    assert r["cut"]["f1"] < 1.0 and r["cut@2"]["f1"] < 1.0  # one of two cuts now misses, exactly and within TOL
    assert r["transition"]["f1"] == 1.0 and r["text"]["f1"] == 1.0  # every other track untouched


def test_a_cut_one_frame_off_misses_exactly_but_not_within_tolerance():
    gold = _reel()
    moved = copy.deepcopy(ir.compact(gold))
    moved["slots"][0]["end"] = moved["slots"][1]["start"] = 101  # one frame
    r = _score(ir.expand(moved), gold)
    assert r["cut"]["f1"] < 1.0  # exact frame: a miss
    assert r["cut@2"]["f1"] == 1.0  # within two frames: still the same edit


def test_unusable_json_is_counted_and_scored_empty():
    import json
    gold = json.dumps(ir.compact(_reel()))  # score_chunks reads pred/target as compact-JSON strings
    rows = [{"pred": "{ not json", "target": gold}, {"pred": gold, "target": gold}]
    rep = sm.score_chunks(rows)
    assert rep["chunks"] == 2 and rep["unusable_json"] == 1
    # the broken chunk's cuts are all misses, the good chunk's all hits: recall 2/4 over the two chunks
    assert rep["cut"]["tp"] == 2 and rep["cut"]["fn"] == 2


def _with_overlay():
    d = ir.compact(_reel())
    d["overlays"] = [{"id": "o01", "kind": "picture", "start": 40, "end": 90}]
    d["effects"] = [{"id": "e01", "type": "vignette", "start": 0, "end": 30}]
    d["slots"][0]["camera"], d["slots"][1]["layout"] = "zoom_in", "blur_fill"
    return ir.expand(d)


NEW = ("overlay", "text_norm", "transition_label", "effect_label", "camera_label", "layout_label", "overlay_label")


def test_identity_scores_one_on_every_new_track():
    r = _score(_with_overlay(), _with_overlay())
    assert [r[t]["f1"] for t in NEW] == [1.0] * len(NEW) and all(r[t]["tp"] == 1 for t in NEW)
    assert r["macro_f1_all"] == 1.0


def test_a_moved_transition_keeps_its_label():
    gold = _reel()
    d = ir.compact(gold)
    d["transitions"][0].update(start=203, end=210)  # 5 frames later (TOL is 2)
    r = _score(ir.expand(d), gold)
    assert r["transition"]["f1"] == 0.0 and r["transition_label"]["f1"] == 1.0


def test_case_and_spacing_do_not_fail_the_normalised_text():
    gold = ir.compact(_reel())
    gold["texts"][0]["text"] = "agar"
    pred = ir.compact(_reel())
    pred["texts"][0]["text"] = "Agar "
    r = _score(ir.expand(pred), ir.expand(gold))
    assert r["text"]["f1"] == 0.0 and r["text_norm"]["f1"] == 1.0


def test_new_tracks_do_not_change_the_baseline_macro():
    gold, pred = _with_overlay(), ir.compact(_with_overlay())
    pred["overlays"] = []  # only new tracks are hurt
    r = _score(ir.expand(pred), gold)
    assert r["macro_f1"] == 1.0 and r["macro_f1_all"] < 1.0


def _fx(*effects):
    return ir.expand({"v": 1, "key": "k", "n_frames": 100, "slots": [{"id": "s01", "start": 0, "end": 100}],
                      "effects": [{"id": f"e{i}", "type": t, "start": a, "end": b} for i, (t, a, b) in enumerate(effects)]})


def test_by_id_counts_each_effect_id_apart():
    """Gold has vignette (found) and black_white (missed); the pred invents rgb_split and puts vignette 10 frames late once more."""
    gold = _fx(("vignette", 10, 20), ("black_white", 30, 40))
    pred = _fx(("vignette", 10, 20), ("rgb_split", 50, 60), ("vignette", 70, 80))
    total = {}
    sm.add_by_id(total, pred, gold)
    r = sm.report_by_id(total)["effect"]
    assert (r["vignette"]["tp"], r["vignette"]["fp"], r["vignette"]["fn"]) == (1, 1, 0)
    assert (r["black_white"]["tp"], r["black_white"]["fp"], r["black_white"]["fn"]) == (0, 0, 1)
    assert (r["rgb_split"]["tp"], r["rgb_split"]["fp"], r["rgb_split"]["fn"]) == (0, 1, 0)
    assert list(r) == ["black_white", "rgb_split", "vignette"]  # most misses plus false alarms first, ties by name


def test_by_id_scores_an_unusable_pred_as_all_misses():
    rows = [{"pred": "not json", "target": json.dumps(ir.compact(_fx(("vignette", 10, 20))))}]
    assert sm.score_by_id(rows)["effect"]["vignette"] == {"tp": 0, "fp": 0, "fn": 1, "f1": 0.0}
