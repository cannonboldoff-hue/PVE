"""C9: a vocabulary row says honestly whether a render showed it drawing, and a real-footage proof replaces an assumption."""
import json

from app import convert
from tools import capfile, vocab_gen

VOCAB = convert.CAPABILITY.parent / "vocabulary.json"


def test_seen_drawing_on_real_footage_replaces_the_assumption_but_a_synthetic_miss_does_not():
    was = {"engine": "fc", "field": "effect", "id": "x", "scope": "in", "via": "converter", "writes": True, "renders": None, "assumed": True, "probe": "", "note": "assumed"}
    seen = was | {"renders": True, "assumed": None, "note": "real footage (data/data): draws"}
    assert capfile.assume(seen, was) == seen and not capfile.assume(seen, was).get("assumed")
    missed = {k: v for k, v in was.items() if k != "assumed"} | {"renders": False, "note": "no change"}  # a tool's own row carries no `assumed`
    got = capfile.assume(missed, was)
    assert got["renders"] is None and got["assumed"] is True and got["note"].startswith("assumed | re-measured")
    real = {**was, "renders": True, "note": "real footage (data/data): draws", "assumed": None}
    kept = capfile.assume(missed, real)  # a row seen drawing on real footage keeps that verdict when the synthetic clip sees nothing
    assert kept["renders"] is True and not kept.get("assumed")


def test_a_row_is_marked_drew_false_exactly_when_no_render_showed_it_drawing():
    cap = capfile.read()
    by = {(r["engine"], r["field"], r["id"]): r for r in cap if r["field"] != "effect_param"}
    sweeps = {(r["engine"], r["id"].split("=")[0]): r for r in cap if r["field"] == "effect_param" and r["renders"] is True}  # a sweep row, or a Color Grading setting the converter measured
    for v in json.loads(VOCAB.read_text(encoding="utf-8")):
        row = by[(v["engine"], v["field"], v["id"])]
        if "spec" in v:
            seen = (v["engine"], v["id"]) in sweeps
            assert (v.get("drew") is False) != seen, v["id"]  # a setting a sweep showed drawing is plain; any other is drew false
        else:
            seen = row["renders"] is True and not row.get("assumed")
            assert (v.get("drew") is False) != seen, (v["field"], v["id"])
