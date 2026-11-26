from tools.vocab_gen import NO_INPUT, WHY_NAMED, add_missing, derive, set_flags, why_rows


def row(**kw):
    return {"engine": "fc", "field": "effect", "id": "x", "scope": "in", "via": "converter", "writes": True, "renders": True,
            "probe": "", "note": ""} | kw


def setting(effect, name):
    return row(field="param", id=f"{effect}.{name}", via="spec", writes=False, renders=None, spec={"id": name, "type": "float"})


def sweep(id_, ok):
    return row(field="effect_param", id=id_, renders=ok)


def test_keeps_only_rows_a_render_showed_drawing():
    rows = [
        row(id="a"),                                  # drawn, written: kept
        row(id="b", renders=False),                   # rendered, drew nothing: kept, drew false
        row(id="c", scope="out: audio"),              # out of scope: out
        row(id="d", writes=False, renders=None),      # nothing writes it: out
        row(id="g", renders=None),                    # not measured: out
        row(id="f", probe="opacity=0"),
    ]
    got = {v["id"]: v for v in derive(rows)}
    assert got == {"a": {"engine": "fc", "field": "effect", "id": "a"}, "b": {"engine": "fc", "field": "effect", "id": "b", "drew": False}, "f": {"engine": "fc", "field": "effect", "id": "f", "probe": "opacity=0"}}


def test_a_setting_needs_a_drawing_effect_and_a_drawing_sweep():
    rows = [row(id="e"), setting("e", "hit"), setting("e", "mode"), setting("e", "flat"), setting("e", "never"), setting("lost", "s"),
            row(id="n", renders=False), setting("n", "s"),
            sweep("e.hit", True), sweep("e.mode=Add", False), sweep("e.mode=Mix", True), sweep("e.flat", False),
            sweep("lost.s", True), sweep("n.s", True)]
    got = {v["id"] for v in derive(rows) if "spec" in v}
    assert got == {"e.hit", "e.mode", "e.flat", "n.s"}  # one option drew; flat drew nothing (kept, drew false); never was not rendered; "lost" is out of scope; "n" rendered flat, but a sweep showed its setting drawing, so that setting is plain (an unswept one would be drew false)
    assert {v["id"]: v.get("drew") for v in derive(rows) if "spec" in v} == {"e.hit": None, "e.mode": None, "e.flat": False, "n.s": None}
    assert not any(v["field"] == "effect_param" for v in derive(rows))  # the sweep rows live on their spec rows
    # the user's decision: an `assumed` row stays in as drew false, and so do the settings of an assumed effect that no sweep reached
    rows = [row(id="u", renders=None, assumed=True), setting("u", "s"), setting("u", "t"), sweep("u.t", True), row(id="w", renders=None, assumed=True, writes=False)]  # w: nothing can write it, so it is out
    got = {v["id"]: v.get("drew") for v in derive(rows)}
    assert got == {"u": False, "u.s": False, "u.t": None}


def test_the_real_file_is_consistent():
    import json
    from tools import capfile, vocab_gen
    rows = capfile.read()
    spec = {(r["engine"], r["id"]) for r in rows if r["via"] == "spec"}
    sweeps = [r for r in rows if r["via"] == "sweep"]
    assert sweeps and all(r["field"] == "effect_param" for r in sweeps)
    assert all((r["engine"], r["id"].split("=")[0]) in spec for r in sweeps)  # every sweep row names a real setting
    vocab = vocab_gen.derive(rows)
    assert len({(v["engine"], v["field"], v["id"]) for v in vocab}) == len(vocab)
    assert all(set(v) <= {"engine", "field", "id", "probe", "spec", "drew", "drew_options"} for v in vocab)  # no bookkeeping column leaks
    # the vocabulary is the authority (the user, 2026-11-26): it is not derived from the table, but every row in it needs a row in the table
    # (its evidence), and nothing here may analyse audio. `python -m tools.vocab_gen` prints the drift; only `--flags` writes, and only flags.
    if vocab_gen.OUT.exists():
        written = json.loads(vocab_gen.OUT.read_text(encoding="utf-8"))
        assert vocab_gen.drift(written, rows)["not_in_table"] == []
        assert not [v for v in written if v["id"].startswith(("ec.generate.audiospectrum", "ec.generate.audiowaveform"))]


def test_set_flags_clears_a_stale_flag_and_never_adds_or_removes():
    rows = [row(id="e"), setting("e", "hit"), setting("e", "flat"), sweep("e.hit", True), sweep("e.flat", False)]
    vocab = [{"engine": "fc", "field": "effect", "id": "e"},
             {"engine": "fc", "field": "param", "id": "e.hit", "drew": False, "why": "old", "spec": {"id": "hit", "type": "float"}},  # now drawing
             {"engine": "fc", "field": "param", "id": "e.flat", "drew": False, "why": "kept", "spec": {"id": "flat", "type": "float"}},  # still flat
             {"engine": "fc", "field": "text", "id": "elsewhere", "drew": False}]  # not derived: untouched
    got = set_flags(vocab, rows)
    assert [v["id"] for v in got] == ["e", "e.hit", "e.flat", "elsewhere"]
    assert "drew" not in got[1] and "why" not in got[1]
    assert got[2]["drew"] is False and got[2]["why"] == "kept" and got[3] == vocab[3]


def test_add_missing_puts_a_row_after_its_effect_and_moves_nothing():
    rows = [row(id="e"), setting("e", "a"), setting("e", "b"), sweep("e.a", True), sweep("e.b", True), row(id="z")]
    vocab = [{"engine": "fc", "field": "effect", "id": "e"}, {"engine": "fc", "field": "param", "id": "e.a", "spec": {"id": "a", "type": "float"}},
             {"engine": "fc", "field": "effect", "id": "z"}]
    got = add_missing(vocab, rows)
    assert [v["id"] for v in got] == ["e", "e.a", "e.b", "z"]
    assert add_missing(got, rows) == got  # a second run adds nothing


def test_why_rows_gives_a_reason_to_flat_rows_only_and_takes_the_route_from_the_sweep():
    note = "real footage (data/data), through ec.filter_ops, the shot as the effect's layer: no change at any value alone or with every switch on, best peak 0.3"
    rows = [row(engine="ec", id="e"), row(engine="ec", field="effect_param", id="e.flat", via="sweep", renders=False, note=note), row(engine="ec", id="g", renders=None, assumed=True)]
    flat = {"engine": "ec", "field": "param", "id": "e.flat", "drew": False, "spec": {"id": "flat", "type": "float"}}
    never = {"engine": "ec", "field": "param", "id": "g.s", "drew": False, "spec": {"id": "s", "type": "float"}}
    effect = {"engine": "ec", "field": "effect", "id": "ec.color.curves", "drew": False}
    named = {"engine": "fc", "field": "effect", "id": "track_matte", "drew": False}
    drawing = {"engine": "ec", "field": "param", "id": "e.hit", "why": "old", "spec": {"id": "hit", "type": "float"}}
    got = {v["id"]: v.get("why") for v in why_rows([flat, never, effect, named, drawing], rows)}
    assert got["e.flat"] == "swept on real footage (through ec.filter_ops, the shot as the effect's layer): no change at any value, best peak 0.3"
    assert got["g.s"].startswith("never swept") and "its effect draws nothing" in got["g.s"]
    assert got["ec.color.curves"] == NO_INPUT and got["track_matte"] == WHY_NAMED[("fc", "effect", "track_matte")]
    assert got["e.hit"] is None  # a row that draws keeps no reason


def test_why_names_the_resweep_lists_every_route_and_a_companion():
    """C11: a re-swept row's why says so; a row swept over two routes names both; a row that shows beside a companion says which."""
    from tools import capfile
    again = f" [{capfile.RESWEEP}]"
    n1 = "real footage (data/data), fixture clip: no change at any value alone or with every switch on, best peak 0.2" + again
    n2 = "real footage (data/data), through ec.filter_ops, an ellipse mask on the clip: no change at any value alone or with every switch on, best peak 0.4" + again
    rows = [row(engine="ec", id="e"), row(engine="ec", field="effect_param", id="e.flat", via="sweep", renders=False, note=n1),
            row(engine="ec", field="effect_param", id="e.flat", via="sweep", renders=False, note=n2),
            row(engine="ec", field="effect_param", id="e.paired", via="sweep", renders=False, note=n1)]
    flat = {"engine": "ec", "field": "param", "id": "e.flat", "drew": False, "spec": {"id": "flat", "type": "float"}}
    paired = {"engine": "ec", "field": "param", "id": "e.paired", "drew": False, "with": {"mode": "c"}, "spec": {"id": "paired", "type": "float"}}
    got = {v["id"]: v["why"] for v in why_rows([flat, paired], rows)}
    assert got["e.flat"] == (f"{capfile.RESWEEP}: swept on real footage (fixture clip; through ec.filter_ops, an ellipse mask on the clip): "
                             "no change at any value, best peak 0.4")  # the larger of the two peaks, both routes
    assert got["e.paired"].endswith("best peak 0.2; shows once mode is set") and got["e.paired"].startswith(capfile.RESWEEP)


def test_every_row_that_draws_nothing_has_a_reason_and_no_other_row_has_one():
    import json
    from tools import vocab_gen
    if not vocab_gen.OUT.exists():
        return
    for v in json.loads(vocab_gen.OUT.read_text(encoding="utf-8")):
        assert ("why" in v) == (v.get("drew") is False), v["id"]


def test_set_flags_drops_with_and_why_from_a_row_that_now_draws():
    rows = [row(id="e"), setting("e", "hit"), sweep("e.hit", True)]
    vocab = [{"engine": "fc", "field": "param", "id": "e.hit", "drew": False, "why": "old", "with": {"m": True}, "spec": {"id": "hit", "type": "float"}}]
    got = set_flags(vocab, rows)[0]
    assert "why" not in got and "with" not in got and "drew" not in got


def test_every_companion_sits_on_a_flat_row_and_names_a_setting_of_the_same_effect():
    """C11: a FilmCraft setting may carry `with` too (ultra_key beside setting=Custom, lighting_effects beside its light's type)."""
    import json
    from app import convert, ec
    from tools import vocab_gen
    if not vocab_gen.OUT.exists():
        return
    for v in json.loads(vocab_gen.OUT.read_text(encoding="utf-8")):
        if "with" in v:
            assert v["engine"] in ("ec", "fc") and v["field"] == "param" and v.get("drew") is False, v["id"]
            effect = v["id"][: -len(v["spec"]["id"]) - 1]
            cat = ec.catalogue() if v["engine"] == "ec" else convert.effect_catalogue()
            assert set(v["with"]) <= set(cat[effect]) - {v["spec"]["id"]}, v["id"]
