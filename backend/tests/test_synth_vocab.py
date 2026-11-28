"""synth_vocab: the dealt vocabulary rows are exactly what the template carries, and the template survives ir.expand."""
from pathlib import Path

from app import ir
from tools import synth_reels as sr
from tools import synth_vocab as sv

MEDIA = [Path(f"m{i}{sr.PHOTO_TAG if i % 4 == 0 else '_vid'}.mp4") for i in range(11)]


VOCAB_ONLY_EVERY = sv.VOCAB_ONLY_EVERY


def built(r: int) -> ir.Template:
    return sv.deal(sr.build(r, sr.capability(), MEDIA), r, r // sr.REELS)


def test_value_is_valid_and_away_from_default():
    assert sv.value({"type": "float", "min": 0.0, "max": 100.0, "default": {"Float": 0.0}}, 0) == 25.0
    assert sv.value({"type": "float", "min": 0.0, "max": 100.0, "default": {"Float": 0.0}}, 1) == 75.0
    assert sv.value({"type": "float", "default": 0.0}, 0) == 50.0  # EffectCraft lists no range: the sweep's far value
    assert sv.value({"type": "float", "default": 5.0}, 0) == 20.0
    assert sv.value({"type": "bool", "default": True}, 0) is False
    assert sv.value({"type": "choice", "default": 0, "options": ["a", "b", "c"]}, 0) == "b"
    assert sv.value({"type": "choice", "default": 0, "options": ["a", "b", "c"]}, 1) == "c"
    assert sv.value({"type": "color", "default": [1, 0, 0, 1]}, 0) == sr.COLOURS[0]
    assert sv.value({"type": "point2", "default": [0.5, 0.5]}, 1) == [0.75, 0.25]


def test_every_effect_carries_its_rotating_share_of_settings():
    t = built(0)
    for e in t.effects:
        lst = sv.settings().get(e.type.value)
        if lst:
            want = {lst[(sv.PER_EFFECT * 0 + i) % len(lst)][0] for i in range(min(sv.PER_EFFECT, len(lst)))}
            assert want <= set(e.params), (e.type.value, want, set(e.params))
    # a later round deals other settings of an effect that has more than PER_EFFECT of them
    t1 = built(sr.REELS)
    many = {ty for ty, lst in sv.settings().items() if len(lst) > sv.PER_EFFECT}
    both = [ty for ty in many if any(e.type.value == ty for e in t.effects) and any(e.type.value == ty for e in t1.effects)]
    for ty in both:
        a = next(e for e in t.effects if e.type.value == ty)
        b = next(e for e in t1.effects if e.type.value == ty)
        assert set(a.params) != set(b.params)


def test_drew_false_rows_are_dealt_and_listed_invisible(monkeypatch):
    """The vocabulary file has no drew:false row right now (the user regenerated it 2026-11-25); the sampler still deals one if it comes back."""
    row = {"engine": "fc", "field": "param", "id": "brightness_contrast.brightness", "drew": False,
           "spec": {"id": "brightness", "type": "float", "min": -100.0, "max": 100.0, "default": {"Float": 0.0}}}
    monkeypatch.setattr(sv, "rows", lambda: [row])
    monkeypatch.setattr(sv, "known_values", lambda: {})  # the range point, not a sweep's value
    sv.settings.cache_clear()
    try:
        t = ir.Template(v=1, key="x", n_frames=900, slots=[ir.Slot(id="s01", start=0, end=900)],
                        effects=[ir.Effect(id="e1", type=ir.F[ir.EffectType](value="brightness_contrast"), start=0, end=45)])
        sv.deal(t, 0, 0)
        assert t.effects[0].params == {"brightness": -50.0}  # 25 % of -100..100, away from the default 0
        assert sv.invisible(sv.carries(t)) == ["param:brightness_contrast.brightness"]
    finally:
        monkeypatch.undo()
        sv.settings.cache_clear()


def test_carried_fields_and_roundtrip():
    t = built(3)
    assert any(x.behavior != "none" for x in t.texts)
    assert {x.style.font for x in t.texts if x.anim_in.value != "none"} <= set(sv.ids("font"))
    assert t.slots[0].fit == "native"  # r odd
    assert built(2).slots[0].fit == "fit"
    back = ir.expand(ir.compact(t))
    assert sv.carries(back) == sv.carries(t)  # nothing the sampler wrote is lost by the round trip the model is trained on


def test_slow_motion_follows_the_slowed_slot():
    t = built(2)  # reel 2 ramps 0.5x on its speed slot (sr.move: [1.5, 2.0, 0.5][r % 3])
    slowed = [s for s in t.slots if any(f < 1 for _, f in s.speed)]
    assert slowed and all(s.slow_motion in sv.SLOW for s in slowed)
    assert all(s.slow_motion == "sampling" for s in t.slots if s not in slowed)


def test_unrepresentable_rows_are_raw_or_without_a_form():
    un = set(sv.unrepresentable())
    assert "lut:cube" in un
    assert not any(k.startswith("crop:") for k in un)  # implicit, not unrepresentable
    assert all(k.split(":")[0] in {"param", "text", "shape", "effect", "transition", "motion", "time_remap", "opacity", "keyed_param", "lut"} for k in un)


def test_under_covered_counts_every_dealt_row_drew_false_included(monkeypatch):
    from collections import Counter
    rows = [{"engine": "fc", "field": "param", "id": "gaussian_blur.blurriness", "spec": {"id": "blurriness", "type": "float"}},
            {"engine": "fc", "field": "param", "id": "gaussian_blur.repeat_edge", "drew": False, "spec": {"id": "repeat_edge", "type": "bool"}},
            {"engine": "fc", "field": "lut", "id": "cube"}]  # no template form: never asked of the data
    monkeypatch.setattr(sv, "rows", lambda: rows)
    sv.settings.cache_clear()
    try:
        assert sv.dealt_keys() == {"param:gaussian_blur.blurriness", "param:gaussian_blur.repeat_edge"}
        have = Counter({"param:gaussian_blur.blurriness": 20, "param:gaussian_blur.repeat_edge": 19})
        assert sv.under_covered(have) == ["param:gaussian_blur.repeat_edge"]  # 19 < 20: the drew:false row counts like the rest
        assert sv.under_covered(have, 19) == []
        assert sv.under_covered(Counter()) == ["param:gaussian_blur.blurriness", "param:gaussian_blur.repeat_edge"]
    finally:
        monkeypatch.undo()
        sv.settings.cache_clear()


def test_a_row_with_a_companion_is_written_beside_it(monkeypatch):
    monkeypatch.setattr(sv, "known_values", lambda: {})  # the range point, not a sweep's value
    row = {"engine": "fc", "field": "param", "id": "gaussian_blur.blurriness", "drew": False,
           "spec": {"id": "blurriness", "type": "float", "min": 0.0, "max": 100.0, "default": {"Float": 0.0}}}
    monkeypatch.setattr(sv, "rows", lambda: [row])
    sv.settings.cache_clear()
    sv.companions.cache_clear()
    try:
        def deal(comp):
            monkeypatch.setattr(sv, "companions", lambda: comp)
            t = ir.Template(v=1, key="x", n_frames=900, slots=[ir.Slot(id="s01", start=0, end=900)],
                            effects=[ir.Effect(id="e1", type=ir.F[ir.EffectType](value="gaussian_blur"), start=0, end=45)])
            return ir.expand(ir.compact(sv.deal(t, 0, 0))).effects[0].params
        assert deal({"gaussian_blur.blurriness": {"with": {"repeat_edge": True}}}) == {"blurriness": 25.0, "repeat_edge": True}
        assert deal({}) == {"blurriness": 25.0}  # no companion known: as before
    finally:
        monkeypatch.undo()
        sv.settings.cache_clear()
        sv.companions.cache_clear()


def test_an_effect_only_the_vocabulary_has_is_dealt_by_swapping_one_effect():
    only = sv.vocab_only()
    assert "ec.noise.matchgrain" in only and "lumetri" not in only and not set(only) & set(sr.capability()["effect"])
    swapped = [e for r in range(0, 10 * VOCAB_ONLY_EVERY, VOCAB_ONLY_EVERY) for e in built(r).effects if e.type.value in only]
    assert len(swapped) == 10 and {e.type.value for e in swapped} <= set(only)  # reels 0, 10, .. 90: one swap each
    assert any(e.params for e in swapped)  # its settings are dealt like any other effect's
    assert not [e for e in built(1).effects if e.type.value in only]  # the other nine reels of ten are untouched
    assert ("effect:" + only[0]) not in sv.unrepresentable()  # the effect row can now be dealt, so the gate asks for it


def test_an_effect_with_an_empty_window_covers_nothing():
    t = ir.Template(v=1, key="x", n_frames=900, slots=[ir.Slot(id="s01", start=0, end=900)],
                    effects=[ir.Effect(id="e1", type=ir.F[ir.EffectType](value="vignette"), start=0, end=45),
                             ir.Effect(id="e2", type=ir.F[ir.EffectType](value="tint"), start=930, end=900)])  # what synth_reels.build wrote for its 21st+ effect
    assert "effect:vignette" in sv.all_covers(t) and "effect:tint" not in sv.all_covers(t)


def test_companions_are_the_with_field_of_the_rows(monkeypatch):
    rows = [{"engine": "ec", "field": "param", "id": "ec.x.a", "drew": False, "with": {"mode": "Triangle"}},
            {"engine": "ec", "field": "param", "id": "ec.x.b", "drew": False}]
    monkeypatch.setattr(sv, "rows", lambda: rows)
    sv.companions.cache_clear()
    try:
        assert sv.companions() == {"ec.x.a": {"with": {"mode": "Triangle"}}}
    finally:
        monkeypatch.undo()
        sv.companions.cache_clear()


def test_a_setting_is_dealt_the_value_a_sweep_saw_draw_and_never_its_default(monkeypatch):
    known = sv.known_values()
    assert known["brush_strokes.length"] == 40 and known["color_key.color"] == "#FF0000"  # a sweep's probe: a number, a colour as the template writes it
    assert all(isinstance(v, (int, float, bool, str)) for v in known.values())
    row = {"id": "x.length", "spec": {"id": "length", "type": "float", "min": 0.0, "max": 100.0, "default": 25.0}}
    assert sv.dealt(row, 0) == 75.0 and sv.dealt(row, 1) == 75.0  # k=0 would pick 25 = the default, so the other end
    monkeypatch.setattr(sv, "known_values", lambda: {"x.length": 40})
    assert sv.dealt(row, 0) == 40  # a value known to draw wins over the range's point


def test_a_safe_cap_wins_over_the_sweep_value():
    row = next(r for r in sv.rows() if r["id"] == "ec.distort.upscale.scale")
    assert sv.known_values()[row["id"]] == 1000.0  # the sweep's value: about 8 GB in EffectCraft
    assert sv.dealt(row, 0) == sv.dealt(row, 1) == 400.0
