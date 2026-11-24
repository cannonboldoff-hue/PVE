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
    assert all(e.end <= 900 and e.start >= 0 for t in ts for e in t.effects)
