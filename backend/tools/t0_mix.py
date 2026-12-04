"""T0c: one training batch = chunks replayed from an earlier run (so the model does not forget the reels) + the chunks of new t0_prep outputs
(pair clips, new reels). Nothing is re-prepared and no frame moves: replayed chunks keep the frames already on Kaggle, and only the added
reels' frames are hard-linked into <out>/frames/.

    cd backend && .venv\\Scripts\\python -m tools.t0_mix ..\\training\\t0c_b1 --base ..\\training\\t0b --replay 520 --add ..\\training\\t0c_pairs
        [--used ..\\training\\t0c_b0\\replay_used.json] [--seed 0]

Writes <out>/samples.jsonl (the base's val chunks, REPLAY train chunks drawn at random from those not in --used, then every --add chunk),
<out>/replay_used.json (the --used list plus this draw, for the next batch), system.txt, stats.json, code/ (the base's) and frames/.
All inputs must share one SYSTEM prompt and one copy of the code: a batch trained on two prompts teaches the wrong one."""
import argparse
import hashlib
import json
import os
import random
import shutil
from pathlib import Path

SEED = 0  # the replay draw: the same inputs give the same batch


def load(d: Path) -> list[dict]:
    return [json.loads(line) for line in (d / "samples.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def digest(d: Path) -> dict[str, str]:
    """file name -> sha1 of system.txt and of every file under code/: what must be the same everywhere."""
    files = [d / "system.txt", *sorted((d / "code").rglob("*.py"))]
    return {str(f.relative_to(d)): hashlib.sha1(f.read_bytes()).hexdigest() for f in files}


def link(f: Path, to: Path) -> None:
    to.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(f, to)
    except OSError:  # another drive: copy
        shutil.copy2(f, to)


def mix(out: Path, base: Path, adds: list[Path], replay: int, used: set[tuple] | None = None, seed: int = SEED) -> dict:
    same = digest(base)
    for d in adds:
        assert digest(d) == same, f"{d} was prepared with another system.txt or code than {base}: prepare it again from one checkout"
    used = used or set()
    pool = load(base)
    val = [x for x in pool if x["split"] == "val"]
    train = [x for x in pool if x["split"] == "train" and (x["reel_id"], x["S"]) not in used]
    assert replay <= len(train), f"asked for {replay} replayed chunks, {len(train)} are left in {base}"
    drawn = random.Random(seed).sample(train, replay)
    added = [x for d in adds for x in load(d)]
    keys = [(x["reel_id"], x["S"]) for x in [*val, *drawn, *added]]
    assert len(keys) == len(set(keys)), "a chunk is in the batch twice (an added reel shares a name with a base reel?)"
    out.mkdir(parents=True, exist_ok=False)
    with open(out / "samples.jsonl", "w", encoding="utf-8") as f:
        for x in [*val, *drawn, *added]:
            f.write(json.dumps(x) + "\n")
    (out / "system.txt").write_bytes((base / "system.txt").read_bytes())
    shutil.copytree(base / "code", out / "code")
    reels = sorted({x["reel_id"] for x in added})
    for d in adds:
        for r in {x["reel_id"] for x in load(d)}:
            for jpg in (d / "frames" / r).glob("*.jpg"):
                link(jpg, out / "frames" / r / jpg.name)
    (out / "replay_used.json").write_text(json.dumps(sorted(used | {(x["reel_id"], x["S"]) for x in drawn})), encoding="utf-8")
    got = {"val": len(val), "replayed": len(drawn), "added": len(added), "added_reels": len(reels),
           "train": sum(x["split"] == "train" for x in [*drawn, *added]), "chunks": len(keys)}
    (out / "stats.json").write_text(json.dumps(got, indent=1), encoding="utf-8")
    return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path, help="a new folder")
    ap.add_argument("--base", type=Path, required=True, help="the earlier run's t0_prep output (training/t0b): where replayed chunks and code come from")
    ap.add_argument("--add", type=Path, action="append", default=[], help="a t0_prep output whose chunks all join the batch (repeat)")
    ap.add_argument("--replay", type=int, required=True, help="train chunks drawn from --base")
    ap.add_argument("--used", type=Path, help="replay_used.json of the batches before: those chunks are not drawn again")
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args()
    used = {tuple(k) for k in json.loads(a.used.read_text(encoding="utf-8"))} if a.used else None
    print(json.dumps(mix(a.out, a.base, a.add, a.replay, used, a.seed), indent=1))


if __name__ == "__main__":
    main()
