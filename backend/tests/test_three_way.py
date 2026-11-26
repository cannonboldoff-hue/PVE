"""C11 Q6: the vocabulary (the authority), the converter and the engines' measured table (docs/capability.json) say the same thing about every row.

Each test checks one direction or one field, so a failure names the disagreement:
    vocabulary -> converter   every row has a template field and a writer
    vocabulary -> table       every row has a row in scope, and `python -m tools.vocab_gen` reports no drift
    table -> vocabulary       every in-scope row is in the vocabulary, or is one of the named exceptions
    flags                     drew false, why, with and drew_options agree with the table
    converter -> engines      a companion names a setting the engine itself lists"""
import json

from helpers import template_way, way_context

from app import convert, ec
from tools import capfile, vocab_gen

TABLE = capfile.read()
VOCAB = json.loads(vocab_gen.OUT.read_text(encoding="utf-8"))


def norm(engine: str, field: str, id_: str) -> tuple[str, str, str]:
    """A setting is `param` in the vocabulary and `effect_param` in the measured rows, and a dropdown item is its setting: one key for all three."""
    return (engine, "param", id_.split("=")[0]) if field in ("param", "effect_param") else (engine, field, id_)


def test_every_vocabulary_row_has_a_template_field_and_a_writer():
    ctx = way_context()
    assert [(r["engine"], r["field"], r["id"]) for r in VOCAB if not template_way(r, ctx)] == []


def test_every_vocabulary_row_has_a_row_in_scope_in_the_table_and_the_drift_is_empty():
    scope = {(r["engine"], r["field"], r["id"]): r["scope"] for r in TABLE}
    assert [(r["engine"], r["field"], r["id"]) for r in VOCAB if scope.get((r["engine"], r["field"], r["id"])) != "in"] == []
    assert vocab_gen.drift(VOCAB, TABLE) == {"not_in_table": [], "could_add": [], "flag_stale": []}  # nothing measured drawing is missing, no flag is stale


def test_every_in_scope_row_of_the_table_is_in_the_vocabulary_or_unlicensed():
    """The 543 never-tested settings, the 1,328 dropdown items and the 15 leftovers of the C11 plan, each now in the vocabulary, folded into a vocabulary
    row, or out of scope with a reason."""
    have = {norm(r["engine"], r["field"], r["id"]) for r in VOCAB}
    left = [r for r in TABLE if r["scope"] == "in" and r["via"] in ("converter", "raw", "spec") and norm(r["engine"], r["field"], r["id"]) not in have]
    unwritten = {r["id"] for r in left if r["field"] == "overlay"}
    assert unwritten == capfile.UNLICENSED and all(r["writes"] is False and r["renders"] is None for r in left if r["field"] == "overlay")
    assert [(r["via"], r["id"]) for r in left if r["field"] != "overlay"] == []


def test_a_row_that_draws_nothing_has_a_why_and_every_drew_option_is_one_of_its_items():
    items = {(r["engine"], r["id"]) for r in TABLE if r["via"] in ("sweep", "converter") and r["field"] == "effect_param" and "=" in r["id"] and r["renders"] is True}
    for v in VOCAB:
        assert ("why" in v) == (v.get("drew") is False), v["id"]
        for o in v.get("drew_options", []):
            assert o in v["spec"]["options"] and (v["engine"], f"{v['id']}={o}") in items, (v["id"], o)  # an option in the list drew, and the setting offers it
        assert "drew_options" not in v or v["spec"]["type"] == "choice", v["id"]
        if "with" in v:
            assert v["field"] == "param" and v.get("drew") is False, v["id"]  # a companion is a hint for a row that draws nothing alone


def test_the_filters_the_render_suite_names_as_flat_are_drew_false_in_the_vocabulary_and_the_table():
    from test_render_ids import C11_FLAT
    table = {r["id"]: r for r in TABLE if r["via"] == "converter" and r["field"] == "effect"}
    vocab = {v["id"]: v for v in VOCAB if v["field"] == "effect"}
    for i in C11_FLAT:
        assert table[i]["renders"] is False and vocab[i]["drew"] is False and vocab[i]["why"], i


def test_a_companion_names_a_setting_the_engine_itself_lists():
    for v in VOCAB:
        if "with" in v:
            effect = v["id"][: -len(v["spec"]["id"]) - 1]
            cat = ec.catalogue() if v["engine"] == "ec" else convert.effect_catalogue()
            assert set(v["with"]) <= set(cat[effect]) - {v["spec"]["id"]}, v["id"]
