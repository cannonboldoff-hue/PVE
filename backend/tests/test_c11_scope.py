"""C11 Q0: a setting's scope in docs/capability.json is its effect's, and the vocabulary never names a row the table puts out."""
import json

from tools import capfile
from tools import ec_inventory as ei
from tools import engine_inventory as inv

TABLE = capfile.read()
VOCAB = json.loads(capfile.PATH.with_name("vocabulary.json").read_text(encoding="utf-8"))


def _effect_scopes(engine: str) -> dict[str, str]:
    return {r["id"]: r["scope"] for r in TABLE if r["engine"] == engine and r["field"] == "effect" and r["via"] != "spec"}


def test_a_spec_row_has_the_scope_of_its_effect():
    """The old bug: every EffectCraft setting said "in" although its effect was tagged out (487 rows of keying, transition, matte, colour, audio)."""
    ec_scope, fc_scope, bad = _effect_scopes("ec"), _effect_scopes("fc"), []
    for r in TABLE:
        if r["via"] != "spec":
            continue
        if r["engine"] == "ec":
            fx, ok = r["id"][: -len(r["spec"]["id"]) - 1], None
            ok = r["scope"] == ec_scope.get(fx, "in") or (r["scope"] in (ei.PICKER, ei.PROGRESS_OUT, ei.ONE_OPTION) and ec_scope.get(fx, "in") == "in")
        else:
            fx, _, setting = r["id"].partition(".")
            ok = r["scope"] == fc_scope.get(fx, "in") or (fx, setting) in inv.OUT_PARAMS
        if not ok:
            bad.append((r["engine"], r["id"], r["scope"]))
    assert bad == []


def test_every_ec_spec_row_of_an_out_effect_is_out_with_the_same_reason():
    ec_scope = _effect_scopes("ec")
    rows = [r for r in TABLE if r["via"] == "spec" and r["engine"] == "ec" and ec_scope.get(r["id"][: -len(r["spec"]["id"]) - 1], "in").startswith("out")]
    assert len(rows) >= 40  # audio stays out (40 settings); the keying, transition, matte, channel and colour effects came in with C11 Q4 and Q5
    assert all(r["scope"] == ec_scope[r["id"][: -len(r["spec"]["id"]) - 1]] for r in rows)


def test_a_picker_enum_is_out_unless_the_vocabulary_names_it():
    spec = {"id": "textureLayerSource", "type": "choice", "options": []}
    layered = next(iter(ei.ec.layer_params()))  # any effect with a layer picker
    assert ei.scope_of(layered, spec, {}) == ei.PICKER
    assert ei.scope_of(layered, spec, {}, frozenset({f"{layered}.textureLayerSource"})) == "in"  # a vocabulary row is the authority: the sweep decides it
    assert ei.scope_of(layered, spec | {"options": ["a", "b"]}, {}) == "in"  # a real enum is a setting
    assert ei.scope_of(layered, spec, {layered: "out: audio is never analysed or changed"}) == "out: audio is never analysed or changed"
    assert ei.scope_of("ec.no.picker", spec, {}) == "in"  # no layer picker, no plumbing


def test_an_enum_with_one_option_is_out_unless_the_vocabulary_names_it():
    one = {"id": "config", "type": "choice", "default": 0, "options": ["Built-in"]}
    assert ei.scope_of("ec.color.ociolook", one, {}) == ei.ONE_OPTION
    assert ei.scope_of("ec.color.ociolook", one, {}, frozenset({"ec.color.ociolook.config"})) == "in"  # a vocabulary row is the authority
    assert ei.scope_of("ec.color.ociolook", one | {"options": ["a", "b"]}, {}) == "in"  # two options are a choice
    assert ei.scope_of("ec.color.ociolook", one, {"ec.color.ociolook": "out: x"}) == "out: x"


def test_out_params_name_a_setting_that_exists_and_apply_only_where_the_effect_is_in_or_graphic():
    specs = {r["id"] for r in TABLE if r["via"] == "spec" and r["engine"] == "fc"}
    assert all(f"{fx}.{s}" in specs for fx, s in inv.OUT_PARAMS)
    assert inv.param_scope("lumetri", "hsl_on", "in").startswith("out: converter-owned")
    assert inv.param_scope("lumetri", "basic_on", "in") == "in"  # not named: the Q1 sweep decides it
    assert inv.param_scope("graphic_text", "name", "out: graphic layer") == "out: a layer label, not a look"
    assert inv.param_scope("graphic_text", "size", "out: graphic layer") == "out: graphic layer"  # the coarse reason stays for the rest
    assert inv.param_scope("warp_stabilizer", "name", "out: needs tracking analysis") == "out: needs tracking analysis"


def test_every_graphic_spec_row_has_its_vocab_counterpart():
    """A FilmCraft graphic_text / graphic_shape setting is measured as the vocabulary's text.X / shape.X row; the four with none say why they are out."""
    have = {(r["field"], r["id"].split("=")[0]) for r in VOCAB}
    missing = []
    for r in TABLE:
        fx, _, setting = r["id"].partition(".")
        if r["via"] != "spec" or r["engine"] != "fc" or fx not in ("graphic_text", "graphic_shape"):
            continue
        field = "text" if fx == "graphic_text" else "shape"
        if (field, f"{field}.{setting}") in have:
            assert r["scope"].startswith("out"), r["id"]
        else:
            assert (fx, setting) in inv.OUT_PARAMS and r["scope"] == "out: " + inv.OUT_PARAMS[fx, setting], r["id"]
            missing.append(r["id"])
    assert sorted(missing) == ["graphic_shape.name", "graphic_text.font_style", "graphic_text.name", "graphic_text.text"]


def test_no_vocabulary_row_sits_on_a_capability_row_that_is_out():
    """The vocabulary is the authority: a row the table says is out of scope would be named by the model and never drawn."""
    scope = {(r["engine"], r["field"], r["id"]): r["scope"] for r in TABLE}
    bad = [(v["engine"], v["id"], scope[v["engine"], v["field"], v["id"]]) for v in VOCAB if scope[v["engine"], v["field"], v["id"]] != "in"]
    assert bad == []
