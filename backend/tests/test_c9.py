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


def test_the_vocabulary_rows_say_drew_false_only_as_false_and_the_table_knows_each_row():
    """The vocabulary is the authority: its `drew` flag is an annotation (only ever false), and every row has evidence in the table."""
    voc = json.loads(VOCAB.read_text(encoding="utf-8"))
    assert all(v.get("drew", False) is False for v in voc)
    assert vocab_gen.drift(voc, capfile.read())["not_in_table"] == []
