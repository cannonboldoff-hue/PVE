"""Pack a t0_prep output as Kaggle Dataset folders, so a re-chunk uploads only the small one:

- chunks (CHUNKS_ID, tens of MB): samples.jsonl cut to the packed reels, stats.json, system.txt and code/. With --base (a frames
  folder already on Kaggle, such as training/t0/frames = pve-t0 version 2), also frames_extra/<reel>/: only the frames the new
  chunks show that the base lacks (new chunk starts the gate had dropped; 1,430 frames, 78 MB for the 2 s chunks).
- frames (FRAMES_ID, many GB), only without --base: every packed reel's JPEGs, hard-linked into folders of PART_REELS train
  reels (frames_01/, frames_02/, ...) and frames_val/; the Kaggle CLI's --dir-mode zip uploads each folder as its own zip.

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


def pack(src: Path, dst: Path, meta: dict | None = None, base: Path | None = None, train_reels: int = TRAIN_REELS,
         part_reels: int = PART_REELS) -> dict:
    samples = [json.loads(line) for line in open(src / "samples.jsonl", encoding="utf-8")]
    train = sorted({x["reel_id"] for x in samples if x["split"] == "train"})
    picked = set(random.Random(SEED).sample(train, min(train_reels, len(train))))
    val = sorted({x["reel_id"] for x in samples if x["split"] == "val"})
    keep = picked | set(val)
    frames, chunks = dst / "frames", dst / "chunks"
    dst.mkdir(parents=True, exist_ok=False)  # a fresh folder: never mix two packs
    chunks.mkdir()
    got = {"train_reels": len(picked), "val_reels": len(val), "chunks": sum(x["reel_id"] in keep for x in samples)}
    if base is not None:
        extra = [f for r in sorted(keep) for f in (src / "frames" / r).glob("*.jpg") if not (base / r / f.name).exists()]
        for f in extra:
            _link(f, chunks / "frames_extra" / f.parent.name)
        got["extra_frames"] = len(extra)
    else:
        order = sorted(picked, key=lambda r: int(r.split("_")[-1]))
        parts = {f"frames_{i // part_reels + 1:02d}": order[i:i + part_reels] for i in range(0, len(order), part_reels)}
        parts["frames_val"] = val
        for part, reels in parts.items():
            for r in reels:
                (frames / part / r).mkdir(parents=True)
                for f in (src / "frames" / r).glob("*.jpg"):
                    _link(f, frames / part / r)
        got["parts"] = {p: len(r) for p, r in parts.items()}
        if meta:
            (frames / "dataset-metadata.json").write_text(json.dumps(_meta(
                meta, FRAMES_ID, FRAMES_ID, "Synthetic reel frames for the PVE T0b run; chunks in pve-t0b-chunks"), indent=2))  # Kaggle: 20 to 80 characters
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
            meta, CHUNKS_ID, CHUNKS_ID, "Chunked samples and template JSON targets over the pve-t0b frames"), indent=2))
    return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--base", type=Path, help="a frames folder already uploaded: pack only the frames it lacks, in chunks/frames_extra/")
    ap.add_argument("--meta", type=Path, help="the existing frames dataset's dataset-metadata.json (owner, licence, description)")
    a = ap.parse_args()
    meta = json.loads(a.meta.read_text(encoding="utf-8")) if a.meta else None
    print(json.dumps(pack(a.src, a.dst, meta, a.base), indent=1))


if __name__ == "__main__":
    main()
