"""D1 synthetic reels: the ten templates are 30 s, tile exactly, survive compact/expand and use every capability id."""
from pathlib import Path

from app import ir
from tools import synth_reels as S

FAKE = [Path(f"x_{i}.mp4") for i in range(1, 9)]


def reels():
    cap = S.capability()
    return cap, [ir.expand(ir.compact(S.build(r, cap, FAKE))) for r in range(S.TOTAL)]


def test_reels_tile_900_frames():
    _, ts = reels()
    for t in ts:
        assert t.n_frames == 900 and t.slots[0].start == 0 and t.slots[-1].end == 900
        assert all(a.end == b.start for a, b in zip(t.slots, t.slots[1:]))


def test_every_capability_id_is_used():
    cap, ts = reels()
    for k in range(0, S.TOTAL, S.REELS):  # every round of ten covers the table on its own
        assert S.missing(ts[k:k + S.REELS], cap) == []
    assert len({t.model_dump_json() for t in ts}) == S.TOTAL


def test_the_c4_parts_are_dealt_and_the_converter_draws_all_of_them():
    from app import convert
    cap, ts = reels()
    drawn = {"effect_param", "mask", "blend", "text_style", "shape_style", "key_ease", "effect"}
    for t in ts[:S.REELS]:
        assert t.effects and any(e.type.value == "lumetri" for e in ts[0].effects)
        lost = {(r["kind"], r["value"]) for r in convert.to_project(t)[1] if r["kind"] in drawn - {"effect"}}
        assert lost == set(), (t.key, lost)  # the filters and the EffectCraft sources are other rows: they need the export
    assert all(0 <= e.start < e.end <= 900 for t in ts for e in t.effects)  # an effect past the last frame would be a label with no picture


def test_late_reels_stay_inside_the_reel():
    """The 10,000-reel run: positions came from `a + 9 * r` and ran past frame 900 from reel 21 on (962 of 1,000 planned reels)."""
    cap = S.capability()
    for r in (20, 21, 137, 999, 9_999, 40_017):
        t = ir.expand(ir.compact(S.build(r, cap, FAKE)))
        items = [*t.effects, *t.texts, *t.overlays, *t.layers, *(c for tr in t.captions for c in tr.captions)]
        assert all(0 <= x.start < x.end <= t.n_frames for x in items), (r, [(x.id if hasattr(x, "id") else x.text, x.start, x.end) for x in items if not 0 <= x.start < x.end <= t.n_frames])
        assert all(0 <= x.start <= x.end <= t.n_frames for x in t.transitions)  # a hard cut has no window: start == end
        for s in t.slots:
            assert all(0 <= a < b <= s.end - s.start for a, b in s.freeze), (r, s.id, s.freeze)  # a hold lies inside its own shot
        angles = [k.rotation for s in t.slots for k in s.camera_path] + [k.rotation for L in t.layers for k in L.keys]
        assert max(abs(a or 0) for a in angles) <= 360, (r, angles)
