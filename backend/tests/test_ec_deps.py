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


def test_attach_sets_with_on_rows_that_draw_nothing_alone_and_adds_no_row():
    flat = {"engine": "ec", "field": "param", "id": "ec.x.a", "drew": False}
    draws = {"engine": "ec", "field": "param", "id": "ec.x.b"}  # draws alone: a companion would be a stale hint
    other = {"engine": "fc", "field": "param", "id": "ec.x.a"}
    found = {"ec.x.a": {"with": {"mode": "Triangle"}}, "ec.x.b": {"with": {"mode": "Square"}}, "ec.x.gone": {"with": {"m": True}}}
    got = ed.attach([flat, draws, other], found)
    assert got == [flat | {"with": {"mode": "Triangle"}}, draws, other]  # nothing added, nothing else touched
    assert ed.attach([draws], found, only_flat=False)[0]["with"] == {"mode": "Square"}  # a fresh measure always writes
