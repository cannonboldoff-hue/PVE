"""Pack a t0_prep output as Kaggle Dataset folders, so a re-chunk uploads only the small one:

- chunks (CHUNKS_ID, tens of MB): samples.jsonl cut to the packed reels, stats.json, system.txt and code/. With --base (a frames
  folder already on Kaggle, such as training/t0/frames = pve-t0 version 2), also frames_extra/<reel>/: only the frames the new
  chunks show that the base lacks (new chunk starts the gate had dropped; 1,430 frames, 78 MB for the 2 s chunks).
- frames (FRAMES_ID, many GB), only without --base: every packed reel's JPEGs, hard-linked into folders of PART_REELS train
  reels (frames_01/, frames_02/, ...) and frames_val/; the Kaggle CLI's --dir-mode zip uploads each folder as its own zip.
  With --extra-as-frames (T0c) a base's missing frames go here too, so the chunks dataset stays tiny and a later batch only
  versions it: the replayed reels, whose frames the base already holds, add none. --base can be given more than once.

TRAIN_REELS train reels are drawn as T0-Kaggle.ipynb's t0.py draws them (all of them by default), plus every val reel. With
samples.jsonl cut to the packed reels, the notebook's own draw takes all of them, so the two draws cannot disagree.
The source is only read: hard links cost no disk space and nothing is moved or deleted.

    cd backend && .venv\\Scripts\\python -m tools.t0_pack ..\\training\\t0b ..\\training\\t0b_upload --meta ..\\training\\t0\\dataset-metadata.json
    cd ..\\training\\t0b_upload\\frames && kaggle datasets create -p . --dir-mode zip    (then the same in ..\\chunks)
Kaggle CLI 2.2.5 on Windows: run it from inside the folder with -p . (a path in -p breaks its resume-cache file name).
"""
import argparse
import json
import os
import random
import shutil
from pathlib import Path
from typing import Sequence

TRAIN_REELS = 849  # as t0.py TRAIN_REELS; at least the 848 train reels D1 made, so all of them. Fewer: a shorter epoch and a smaller upload
SEED = 0  # as t0.py SEED
PART_REELS = 100  # reels per uploaded frames folder: a failed part is redone alone; more parts mean more uploads
FRAMES_ID, CHUNKS_ID = "pve-t0b", "pve-t0b-chunks"  # dataset slugs (T0b-Kaggle: t0.py CHUNKS_ID must match) under the owner named in --meta
SMALL = ["stats.json", "system.txt"]


def _meta(base: dict, slug: str, title: str, subtitle: str) -> dict:
    owner = base["id"].split("/")[0]
    return {**base, "id": f"{owner}/{slug}", "title": title, "subtitle": subtitle}


def _link(f: Path, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    os.link(f, to / f.name)


def pack(src: Path, dst: Path, meta: dict | None = None, base: Path | Sequence[Path] | None = None, train_reels: int = TRAIN_REELS,
         part_reels: int = PART_REELS, extra_as_frames: bool = False, frames_id: str = FRAMES_ID, chunks_id: str = CHUNKS_ID) -> dict:
    bases = [base] if isinstance(base, Path) else list(base or [])
    held = lambda r, f: any((b / r / f.name).exists() for b in bases)  # noqa: E731 (a frame some base already holds)
    samples = [json.loads(line) for line in open(src / "samples.jsonl", encoding="utf-8")]
    train = sorted({x["reel_id"] for x in samples if x["split"] == "train"})
    picked = set(random.Random(SEED).sample(train, min(train_reels, len(train))))
    val = sorted({x["reel_id"] for x in samples if x["split"] == "val"})
    keep = picked | set(val)
    frames, chunks = dst / "frames", dst / "chunks"
    dst.mkdir(parents=True, exist_ok=False)  # a fresh folder: never mix two packs
    chunks.mkdir()
    got = {"train_reels": len(picked), "val_reels": len(val), "chunks": sum(x["reel_id"] in keep for x in samples)}
    if bases and not extra_as_frames:
        extra = [f for r in sorted(keep) for f in (src / "frames" / r).glob("*.jpg") if not held(r, f)]
        for f in extra:
            _link(f, chunks / "frames_extra" / f.parent.name)
        got["extra_frames"] = len(extra)
    else:
        mine = {r: [f for f in (src / "frames" / r).glob("*.jpg") if not held(r, f)] for r in keep}  # no base: every frame
        mine = {r: fs for r, fs in mine.items() if fs}  # a replayed reel adds none, and gets no folder
        order = sorted((r for r in picked if r in mine), key=lambda r: int(r.split("_")[-1]))
        parts = {f"frames_{i // part_reels + 1:02d}": order[i:i + part_reels] for i in range(0, len(order), part_reels)}
        parts["frames_val"] = [r for r in val if r in mine]
        for part, reels in parts.items():
            for r in reels:
                (frames / part / r).mkdir(parents=True)
                for f in mine[r]:
                    _link(f, frames / part / r)
        got["parts"] = {p: len(r) for p, r in parts.items()}
        if bases:
            got["extra_frames"] = sum(map(len, mine.values()))
        if meta:
            (frames / "dataset-metadata.json").write_text(json.dumps(_meta(
                meta, frames_id, frames_id, f"Synthetic reel frames for the PVE {frames_id} run; chunks in {chunks_id}"[:80]), indent=2))  # Kaggle: 20 to 80 characters
    with open(chunks / "samples.jsonl", "w", encoding="utf-8") as out:
        for x in samples:
            if x["reel_id"] in keep:
                out.write(json.dumps(x) + "\n")
    for f in SMALL:
        if (src / f).exists():
            shutil.copy2(src / f, chunks / f)
    shutil.copytree(src / "code", chunks / "code")
    if meta:
        (chunks / "dataset-metadata.json").write_text(json.dumps(_meta(
            meta, chunks_id, chunks_id, f"Chunked samples and template JSON targets over the {frames_id} frames"[:80]), indent=2))
    return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--base", type=Path, action="append", help="a frames folder already uploaded: pack only the frames it lacks, in chunks/frames_extra/ (repeat for several)")
    ap.add_argument("--extra-as-frames", action="store_true", help="with --base: the frames it lacks go to a frames dataset of their own, not into chunks/")
    ap.add_argument("--frames-id", default=FRAMES_ID, help="the frames dataset slug")
    ap.add_argument("--chunks-id", default=CHUNKS_ID, help="the chunks dataset slug: t0.py CHUNKS_ID in the notebook must match")
    ap.add_argument("--train-reels", type=int, default=TRAIN_REELS, help="train reels packed: at least all of them to take every chunk of samples.jsonl")
    ap.add_argument("--meta", type=Path, help="the existing frames dataset's dataset-metadata.json (owner, licence, description)")
    a = ap.parse_args()
    meta = json.loads(a.meta.read_text(encoding="utf-8")) if a.meta else None
    print(json.dumps(pack(a.src, a.dst, meta, a.base, a.train_reels, extra_as_frames=a.extra_as_frames, frames_id=a.frames_id, chunks_id=a.chunks_id), indent=1))


if __name__ == "__main__":
    main()
