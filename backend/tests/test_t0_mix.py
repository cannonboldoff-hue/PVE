"""tools/t0_mix.py on a tiny fake tree: exact counts, no chunk drawn twice across batches, frames linked for added reels only,
and a different SYSTEM prompt or code refuses the mix."""
import json

import pytest

from tools import t0_mix


def prep(d, reels, split_of=lambda r: "train", system="SYSTEM", code="X = 1"):
    """A fake t0_prep output: each reel has two chunks (S 0 and 50) and one frame."""
    (d / "code" / "app").mkdir(parents=True)
    (d / "system.txt").write_text(system)
    (d / "code" / "app" / "ir.py").write_text(code)
    rows = []
    for r in reels:
        (d / "frames" / r).mkdir(parents=True)
        (d / "frames" / r / "000.jpg").write_bytes(b"jpg")
        rows += [{"reel_id": r, "split": split_of(r), "S": s, "E": s + 50, "target": "{}"} for s in (0, 50)]
    (d / "samples.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    return d


@pytest.fixture
def trees(tmp_path):
    base = prep(tmp_path / "base", [f"real_{i}" for i in range(10)], split_of=lambda r: "val" if r == "real_9" else "train")  # 18 train chunks, 2 val
    pairs = prep(tmp_path / "pairs", [f"pair_{i}" for i in range(3)])
    return tmp_path, base, pairs


def test_a_batch_is_val_plus_replay_plus_everything_added(trees):
    tmp, base, pairs = trees
    got = t0_mix.mix(tmp / "b1", base, [pairs], replay=5)
    rows = t0_mix.load(tmp / "b1")
    assert got == {"val": 2, "replayed": 5, "added": 6, "added_reels": 3, "train": 11, "chunks": 13} and len(rows) == 13
    assert sum(x["reel_id"].startswith("pair_") for x in rows) == 6 and sum(x["split"] == "val" for x in rows) == 2
    assert (tmp / "b1" / "system.txt").read_text() == "SYSTEM" and (tmp / "b1" / "code" / "app" / "ir.py").exists()


def test_only_the_added_reels_frames_are_linked(trees):
    tmp, base, pairs = trees
    t0_mix.mix(tmp / "b1", base, [pairs], replay=5)
    assert sorted(p.name for p in (tmp / "b1" / "frames").iterdir()) == ["pair_0", "pair_1", "pair_2"]  # replayed frames stay on Kaggle already
    assert (tmp / "b1" / "frames" / "pair_0" / "000.jpg").read_bytes() == b"jpg"


def test_a_later_batch_never_replays_a_chunk_an_earlier_one_did(trees):
    tmp, base, pairs = trees
    t0_mix.mix(tmp / "b1", base, [], replay=10)
    used = {tuple(k) for k in json.loads((tmp / "b1" / "replay_used.json").read_text())}
    assert len(used) == 10
    t0_mix.mix(tmp / "b2", base, [], replay=8, used=used)  # exactly the 8 left
    again = {tuple(k) for k in json.loads((tmp / "b2" / "replay_used.json").read_text())}
    assert len(again) == 18
    with pytest.raises(AssertionError, match="left"):
        t0_mix.mix(tmp / "b3", base, [], replay=1, used=again)


def test_the_same_inputs_give_the_same_batch(trees):
    tmp, base, pairs = trees
    t0_mix.mix(tmp / "a", base, [pairs], replay=6)
    t0_mix.mix(tmp / "b", base, [pairs], replay=6)
    assert (tmp / "a" / "samples.jsonl").read_text() == (tmp / "b" / "samples.jsonl").read_text()


def test_another_system_prompt_or_code_is_refused(trees, tmp_path):
    tmp, base, pairs = trees
    other = prep(tmp / "other", ["pair_9"], system="OTHER")
    with pytest.raises(AssertionError, match="system.txt or code"):
        t0_mix.mix(tmp / "b1", base, [other], replay=1)
    other = prep(tmp / "other2", ["pair_8"], code="X = 2")
    with pytest.raises(AssertionError, match="system.txt or code"):
        t0_mix.mix(tmp / "b2", base, [other], replay=1)


def test_a_reel_that_shares_a_name_with_a_base_reel_is_refused(trees):
    tmp, base, _ = trees
    clash = prep(tmp / "clash", ["real_0"])
    with pytest.raises(AssertionError, match="twice"):
        t0_mix.mix(tmp / "b1", base, [clash], replay=18)
