"""Per-chunk item rates and label counts of a samples file (docs/T0b-Data-Plan.md 0.1 and C2).

    cd backend && .venv\\Scripts\\python -m tools.data_stats ..\\training\\t0b\\samples.jsonl [--n 3000]

Every line's `target` is expanded and counted with the scorer's own tracks, so a rate here is what the score counts."""
import argparse
import json
import random
from collections import Counter
from pathlib import Path

from app import ir
from tools import score_model

TRACKS = ("cut", "transition", "effect", "text", "text_anim", "speed", "camera", "layout", "overlay")
LABELLED = ("transition", "effect", "camera", "layout", "overlay", "text_anim")


def stats(path: Path, n: int | None = None) -> dict:
    """{chunks, per_chunk: {track: mean items}, labels: {track: {label: count}}} over `n` lines drawn with a fixed seed (all when None)."""
    lines = [line for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if n is not None and n < len(lines):
        lines = random.Random(0).sample(lines, n)
    counts, labels = Counter(), {t: Counter() for t in LABELLED}
    for line in lines:
        tracks = score_model._tracks(ir.expand(json.loads(json.loads(line)["target"])))
        for t in TRACKS:
            counts[t] += len(tracks[t])
        for t in LABELLED:
            labels[t].update(x[0] for x in tracks[t])
    k = max(1, len(lines))
    return {"chunks": len(lines), "per_chunk": {t: round(counts[t] / k, 3) for t in TRACKS}, "labels": {t: dict(v.most_common()) for t, v in labels.items()}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", type=Path)
    ap.add_argument("--n", type=int, help="count this many lines, drawn with a fixed seed")
    a = ap.parse_args()
    print(json.dumps(stats(a.samples, a.n), indent=1))


if __name__ == "__main__":
    main()
