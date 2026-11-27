"""C11 Q2: `drew_options` on a dropdown's vocabulary row: which of its items a render showed drawing, kept apart from the setting's own `drew`."""
from tools import real_sweep as rs
from tools import synth_vocab as sv
from tools.vocab_gen import derive, drift, set_flags

MODE = {"id": "mode", "type": "choice", "default": 0, "options": ["a", "b", "c", "d"]}


def row(**kw):
    return {"engine": "ec", "field": "effect", "id": "ec.x", "scope": "in", "via": "converter", "writes": True, "renders": True, "probe": "", "note": ""} | kw


def spec_row(name="mode", spec=MODE):
    return row(field="param", id=f"ec.x.{name}", via="spec", writes=False, renders=None, spec=spec)


def item(label, renders, assumed=False):
    return row(field="effect_param", id=f"ec.x.mode={label}", via="sweep", renders=renders, **({"assumed": True} if assumed else {}))


def options_of(rows, id_="ec.x.mode"):
    return {v["id"]: v.get("drew_options") for v in derive(rows)}[id_]


def test_drew_options_lists_the_items_a_render_showed_in_the_settings_own_order():
    rows = [row(), spec_row(), item("d", True), item("b", True), item("c", None, assumed=True)]  # row order is d, b: the answer follows the spec's a, b, c, d
    assert options_of(rows) == ["b", "d"]  # c is assumed, not shown; a is the default and is never an item


def test_a_dropdown_where_no_item_drew_has_an_empty_list_and_a_plain_setting_has_none():
    rows = [row(), spec_row(), item("b", False), item("c", None, assumed=True), spec_row("size", {"id": "size", "type": "float"}),
            row(field="effect_param", id="ec.x.mode", via="sweep", renders=True),  # the setting itself drew, so it is on the menu
            row(field="effect_param", id="ec.x.size", via="sweep", renders=True)]
    got = {v["id"]: v for v in derive(rows)}
    assert got["ec.x.mode"]["drew_options"] == [] and "drew_options" not in got["ec.x.size"]


def test_a_dropdown_with_no_item_rows_has_no_key_and_a_converter_item_counts():
    whole = row(field="effect_param", id="ec.x.mode", via="sweep", renders=True)  # the setting itself drew; nobody tried its items one by one
    assert "drew_options" not in {v["id"]: v for v in derive([row(), spec_row(), whole])}["ec.x.mode"]
    conv = row(field="effect_param", id="ec.x.mode=c", via="converter", renders=True)  # the lumetri.look=... rows are converter rows
    assert options_of([row(), spec_row(), conv]) == ["c"]


def test_an_item_that_drew_on_any_row_counts_even_when_another_row_of_it_was_flat():
    assert options_of([row(), spec_row(), item("b", False), item("b", True)]) == ["b"]


def test_set_flags_writes_refreshes_and_removes_drew_options_and_nothing_else():
    rows = [row(), spec_row(), item("b", True)]
    vocab = [{"engine": "ec", "field": "param", "id": "ec.x.mode", "spec": MODE, "drew_options": ["a"]}]
    assert set_flags(vocab, rows)[0]["drew_options"] == ["b"]  # refreshed from the table
    plain = [{"engine": "ec", "field": "param", "id": "ec.x.mode", "spec": MODE, "drew_options": ["a"]}]
    whole = row(field="effect_param", id="ec.x.mode", via="sweep", renders=True)
    assert "drew_options" not in set_flags(plain, [row(), spec_row(), whole])[0]  # no item rows any more: the key goes


def test_drift_reports_a_stale_drew_options():
    rows = [row(), spec_row(), item("b", True)]
    stale = [{"engine": "ec", "field": "param", "id": "ec.x.mode", "spec": MODE}]
    assert drift(stale, rows)["flag_stale"] == [("ec", "param", "ec.x.mode")]
    fresh = [{"engine": "ec", "field": "param", "id": "ec.x.mode", "spec": MODE, "drew_options": ["b"]}]
    assert drift(fresh, rows)["flag_stale"] == []


def test_the_sampler_offers_only_the_items_that_drew():
    got = {sv.value(MODE, k, ["b"]) for k in range(8)}
    assert got == {"b"}
    assert {sv.value(MODE, k, ["a", "c"]) for k in range(8)} == {"c"}  # the default is never offered, even if listed
    assert {sv.value(MODE, k, []) for k in range(8)} == {"b", "c", "d"}  # empty: any item, as before
    assert {sv.value(MODE, k) for k in range(8)} == {"b", "c", "d"}
    assert {sv.value(MODE, k, ["zzz"]) for k in range(8)} == {"b", "c", "d"}  # a stale name draws nothing here: fall back, do not deal nothing


def test_item_values_is_the_items_own_index_unless_the_base_holds_it():
    assert rs.item_values(MODE, "c", None) == [2]
    assert rs.item_values(MODE, "c", 2) == []  # the base already has it: the picture is the same by construction
    assert rs.item_values(MODE, "zzz", None) == []  # not one of the options
    assert rs.item_values(MODE, "", 1) == [0, 2, 3]  # no label: the setting's own values, the base's (1) dropped and the default (0) back
