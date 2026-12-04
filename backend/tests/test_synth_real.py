"""The realistic generator (tools/synth_real.py): the same reel number gives the same reel, every reel is a valid template the
converter draws, and the sampled rates stay inside their priors."""
import random
from collections import Counter
from pathlib import Path

import pytest

from app import convert, ir
from tools import synth_local as sl
from tools import synth_real as sy

STILL = set(random.Random(0).sample(range(sy.N_FILLS), round(sy.N_FILLS * sy.PHOTO_SHARE)))  # placed at random, as synth_local.pick_media does
FILLS = [Path(f"fill_{i:02d}{'_photo' if i in STILL else '_vid'}.mp4") for i in range(sy.N_FILLS)]  # none exists: placeholders are drawn
N = 200


@pytest.fixture(scope="module")
def reels():
    return [sy.build_real(r, FILLS) for r in range(N)]


def test_the_same_reel_number_gives_the_same_reel():
    assert sy.build_real(7, FILLS) == sy.build_real(7, FILLS)
    assert sy.build_real(7, FILLS) != sy.build_real(8, FILLS)


def test_every_reel_is_a_valid_template_that_tiles_its_frames(reels):
    for t in reels:
        assert ir.expand(ir.compact(t)).slots[-1].end == t.n_frames
        assert sy.LENGTH[0] <= t.n_frames <= sy.LENGTH[1] and t.slots[0].start == 0 and t.slots[-1].end == t.n_frames
        assert all(a.end == b.start for a, b in zip(t.slots, t.slots[1:])) and all(s.end > s.start for s in t.slots)
        assert [tr.after_slot for tr in t.transitions] == [s.id for s in t.slots[:-1]]
        for x in (*t.effects, *t.texts, *t.overlays):
            assert 0 <= x.start < x.end <= t.n_frames, (t.key, x.id)
        for o in t.overlays:
            assert o.kind.value == "picture" and all(o.start <= k.frame < o.end for k in o.keys)


def test_the_converter_draws_every_reel_without_a_loss(reels):
    for t in reels:
        report = convert.to_project(t)[1]
        assert [r for r in report if not r["kind"].startswith("text_preset")] == [], t.key  # presets need EffectCraft, absent here


def test_the_sampled_rates_stay_inside_the_priors(reels):
    trans = [tr.type.value for t in reels for tr in t.transitions]
    slots = [s for t in reels for s in t.slots]
    texts = [x for t in reels for x in t.texts]
    pictures = [o for t in reels for o in t.overlays]
    share = lambda xs, f: sum(map(f, xs)) / len(xs)  # noqa: E731
    assert 0.70 <= share(trans, lambda x: x == "cut") <= 0.80
    assert Counter(x for x in trans if x != "cut").most_common(1)[0][0] == "dip_to_black"
    assert 0.20 <= share(slots, lambda s: s.layout.value == "blur_fill") <= 0.30
    assert 0.01 <= share(slots, lambda s: s.layout.value not in ("single", "blur_fill")) <= 0.05
    assert 0.32 <= share(slots, lambda s: s.camera.value != "static" or any(x.camera != "static" for x in s.tiles)) <= 0.48
    assert 0.035 <= share(slots, lambda s: s.speed != [(0.0, 1.0)] or s.reverse or any(x.reverse or x.speed != [(0.0, 1.0)] for x in s.tiles)) <= 0.065
    assert 12 <= sorted(s.end - s.start for s in slots)[len(slots) // 2] <= 28
    assert 0.80 <= share(reels, lambda t: bool(t.overlays)) <= 1.0  # T0c: 0.90, to reach gold's overlays a chunk
    assert 0.30 <= share(reels, lambda t: bool(t.effects)) <= 0.50
    assert 0.80 <= share(texts, lambda x: x.anim_in.value == "none") <= 0.90
    assert 0.27 <= share(pictures, lambda o: bool(o.masks)) <= 0.43 and 0.37 <= share(pictures, lambda o: len({tuple(k.box.model_dump().values()) for k in o.keys}) > 1) <= 0.53
    assert 0.22 <= share(slots, lambda s: s.media.value == "photo") <= 0.35  # measured mean 0.25 over 1,000 reels (2026-12-03): the old 0.25 floor sat on it


def test_no_more_than_three_effects_at_once(reels):
    for t in reels:
        assert all(sum(a.start <= f < a.end for a in t.effects) <= sy.EFFECTS_AT_ONCE for f in (e.start for e in t.effects))


def test_real_mode_has_its_own_folder_and_keeps_effects(monkeypatch):
    before = (sl.MODE, sl.OUT, sl.EFFECTS)
    monkeypatch.setenv("PVE_SYNTH_MODE", "d1")  # restored after the test, so workers started later see the real environment
    try:
        sl.use_mode("real")
        assert sl.OUT.name == "synth_d2" and sl.EFFECTS
        assert sl.build_reel(3, FILLS) == ir.expand(ir.compact(sy.build_real(3, FILLS)))
    finally:
        sl.MODE, sl.OUT, sl.EFFECTS = before


def test_the_camera_kinds_follow_golds_mix_not_a_third_each(reels):
    kinds = Counter(s.camera.value for t in reels for s in t.slots if s.camera.value not in ("static",) and not s.tiles)
    n = sum(kinds.values())
    assert 0.45 <= kinds["other"] / n <= 0.62 and 0.14 <= kinds["zoom_in"] / n <= 0.27 and 0.09 <= kinds["zoom_out"] / n <= 0.23, kinds


def test_two_effects_of_one_kind_never_overlap(reels):  # stacked they look like one: a label no frame shows
    for t in reels:
        assert not [(a.id, b.id) for i, a in enumerate(t.effects) for b in t.effects[i + 1:] if a.type.value == b.type.value and a.start < b.end and b.start < a.end], t.key
