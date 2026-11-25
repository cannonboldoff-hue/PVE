from tools.vocab_gen import derive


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
    assert all(set(v) <= {"engine", "field", "id", "probe", "spec", "drew"} for v in vocab)  # no bookkeeping column leaks
    if vocab_gen.OUT.exists():  # the written file is what the table derives (regenerate with `python -m tools.vocab_gen --write`)
        assert json.loads(vocab_gen.OUT.read_text(encoding="utf-8")) == vocab
