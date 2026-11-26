"""ec_deps: the companion search, with a fake renderer whose ground truth is known (the real one needs EffectCraft)."""
from tools import ec_deps as ed

SETTINGS = {
    "radius": {"type": "float", "default": 5.0},
    "enable": {"type": "bool", "default": False},
    "mode": {"type": "choice", "default": 0, "options": ["a", "b", "c"]},
    "ghost": {"type": "bool", "default": True},
    "tint": {"type": "color", "default": [1, 0, 0, 1]},
}


def test_companions_are_the_other_bools_then_the_other_choice_options():
    assert ed.companions(SETTINGS, "radius") == [("enable", True), ("ghost", False), ("mode", 1), ("mode", 2)]
    assert ed.companions(SETTINGS, "enable") == [("ghost", False), ("mode", 1), ("mode", 2)]  # never the setting itself
    assert ed.companions({"radius": SETTINGS["radius"]}, "radius") == []


def test_find_returns_the_first_companion_that_shows_the_setting():
    shows = lambda cp, cv, path, v: (cp, cv, path) == ("mode", 2, "radius") and v == 50.0  # noqa: E731  radius draws only in mode c
    assert ed.find("radius", [20.0, 50.0], ed.companions(SETTINGS, "radius"), shows) == {"with": {"mode": 2}, "value": 50.0}
    assert ed.find("radius", [20.0], ed.companions(SETTINGS, "radius"), lambda *a: False) is None  # nothing shows it: no row, stays drew:false


def test_the_companion_list_is_capped_per_effect():
    many = {f"b{i}": {"type": "bool", "default": False} for i in range(40)} | {"x": {"type": "float", "default": 1.0}}
    assert len(ed.companions(many, "x")) == ed.MAX_COMPANIONS


def test_far_values_start_with_the_sweeps_own_far_value():
    assert ed.far_values({"type": "float", "default": 5.0}, "radius")[0] == 20.0  # d * 4, the rule of ec_settings.candidates
    assert ed.far_values({"type": "bool", "default": False}, "enable") == [True]


def test_main_write_saves_each_find_onto_its_row_and_does_not_raise(tmp_path, monkeypatch):
    """C11 Q0: `--write` used to raise NameError (an undefined COMPANIONS) after the first effect that found a companion."""
    import json
    import sys
    vocab = tmp_path / "vocabulary.json"
    flat = {"engine": "ec", "field": "param", "id": "ec.x.a", "drew": False}
    vocab.write_text(json.dumps([flat]), encoding="utf-8")
    monkeypatch.setattr(ed, "VOCAB", vocab)
    monkeypatch.setattr(ed, "flat_rows", lambda: {"ec.x": ["a"]})
    monkeypatch.setattr(ed, "measure_effect", lambda e, p, work, fill: {"ec.x.a": {"with": {"mode": "b"}}})
    monkeypatch.setattr(ed.rc, "fill_clip", lambda root: root / "fill.mov")
    monkeypatch.setattr(sys, "argv", ["ec_deps", "--write"])
    ed.main()
    assert json.loads(vocab.read_text(encoding="utf-8")) == [flat | {"with": {"mode": "b"}}]


def test_from_notes_reads_a_companion_back_from_a_sweep_rows_note():
    note = "real footage (data/data), fixture clip: no change at any value alone or with every switch on, best peak 0.0; shows once {} is set (companion, peak 2.1) [re-sweep 2026-11-26]"
    rows = [{"via": "sweep", "id": "ec.x.size", "note": note.format("viewingMode=Noise Samples")},
            {"via": "sweep", "id": "ec.x.on", "note": note.format("mode=True")},  # a bool companion comes back as a bool
            {"via": "sweep", "id": "ec.x.p/q", "note": note.format("a/b=False")},  # a path with a slash
            {"via": "sweep", "id": "ec.x.plain", "note": "real footage: peak frame change 9.0"},
            {"via": "converter", "id": "ec.x.conv", "note": note.format("m=a")}]  # only sweep rows
    assert ed.from_notes(rows) == {"ec.x.size": {"with": {"viewingMode": "Noise Samples"}}, "ec.x.on": {"with": {"mode": True}}, "ec.x.p/q": {"with": {"a/b": False}}}


def test_attach_sets_with_on_rows_that_draw_nothing_alone_and_adds_no_row():
    flat = {"engine": "ec", "field": "param", "id": "ec.x.a", "drew": False}
    draws = {"engine": "ec", "field": "param", "id": "ec.x.b"}  # draws alone: a companion would be a stale hint
    other = {"engine": "fc", "field": "text", "id": "ec.x.a"}  # not a setting row: never gets a companion
    fc_flat = {"engine": "fc", "field": "param", "id": "ultra_key.tolerance", "drew": False}  # C11: a FilmCraft setting may carry `with` too
    found = {"ec.x.a": {"with": {"mode": "Triangle"}}, "ec.x.b": {"with": {"mode": "Square"}}, "ec.x.gone": {"with": {"m": True}},
             "ultra_key.tolerance": {"with": {"setting": "Custom"}}}
    got = ed.attach([flat, draws, other, fc_flat], found)
    assert got == [flat | {"with": {"mode": "Triangle"}}, draws, other, fc_flat | {"with": {"setting": "Custom"}}]  # nothing added, nothing else touched
    assert ed.attach([draws], found, only_flat=False)[0]["with"] == {"mode": "Square"}  # a fresh measure always writes
