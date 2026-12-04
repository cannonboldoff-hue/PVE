"""T0 dataset: the D1 shards as chunked training samples for the Kaggle notebook (T0-Kaggle.ipynb).

    cd backend && .venv\\Scripts\\python -m tools.t0_prep [--limit N]

Per reel: the target is what the pixels show (convert.rendered_label of the template and its render report), the frames are the F1
gate's (app/gate.py), the chunks F2's (app/chunk.py), one sample line per chunk. Output in training/t0/ (gitignored), uploaded as a
private Kaggle Dataset. Resumes per reel. Of the d1 reels, those rendered with effects (no "effects" field, reels 1 to 51) are skipped
(decisions log 2026-11-27); real-mode reels (data/synth_d2) keep theirs. Gold reels are never read here."""
import argparse
import hashlib
import json
import shutil
import tarfile
from pathlib import Path

from app import chunk, config, convert, gate, ir
from app.clients import ff

SHARDS = config.DATA / "synth_d1" / "shards"
OUT = config.ROOT / "training" / "t0"
VAL_EVERY = 20  # 1 reel in 20 held out (synthetic val, not gold): enough to see JSON validity, few enough to keep training data
JPEG_Q = 2  # ffmpeg mjpeg -q:v (2 is about quality 90): small text must stay readable; higher numbers are smaller files
CODE = ["__init__.py", "config.py", "ir.py", "chunk.py"]  # what the notebook needs to rebuild prompts and validate output


def split_of(reel_id: str) -> str:
    return "val" if int(hashlib.sha1(reel_id.encode()).hexdigest(), 16) % VAL_EVERY == 0 else "train"


BOOKKEEPING = {"raw", "conf", "source", "binding", "app", "narrative"}  # nothing a model can read off the frames


def _bare(o):
    if isinstance(o, list):
        return [_bare(x) for x in o]
    if not isinstance(o, dict):
        return o
    if "v" in o and set(o) <= {"v", *BOOKKEEPING}:  # a labelled value: bare, except "other", which stays {"v": "other"}
        return {"v": "other"} if o["v"] == "other" else _bare(o["v"])
    return {k: _bare(v) for k, v in o.items() if k not in BOOKKEEPING}


def target_json(t: ir.Template) -> str:
    """The text the model is trained and scored on: the compact template without raw, conf, source, binding or narrative. This is a
    projection only: template files on disk keep the raw value of every label (CLAUDE.md: a label never travels without it)."""
    return json.dumps(_bare(ir.compact(t)), separators=(",", ":"))


def boundaries(t: ir.Template) -> dict[str, list[int]]:
    """Frames where something starts or stops, by kind. One the gate dropped is a label the model cannot see: the prompt says a slow change
    can begin inside a gap (docs/model-prompt.md), and stats.json counts how often (about 1 transition or text boundary in 10, first 100 reels)."""
    n = t.n_frames
    out = {"cut": [s.start for s in t.slots[1:]],
           "transition": [f for x in t.transitions if x.start != x.end for f in (x.start, x.end)],
           "text": [f for x in t.texts for f in (x.start, x.end)],
           "overlay": [f for x in t.overlays for f in (x.start, x.end)],
           "caption": [f for c in t.captions for x in c.captions for f in (x.start, x.end)]}
    return {k: [f for f in v if 0 < f < n] for k, v in out.items()}


def extract(mp4: Path, frames: list[int], dest: Path) -> None:
    """The listed frames as 544 x 960 JPEGs named <frame>.jpg, in one decode. Every frame is written and the rest deleted:
    a select expression over hundreds of frames is more than ffmpeg's expression parser takes."""
    dest.mkdir(parents=True, exist_ok=True)
    ff.run(["-i", mp4, "-fps_mode", "passthrough", "-q:v", JPEG_Q, "-start_number", 0, dest / "%d.jpg"])
    keep = {f"{f}.jpg" for f in frames}
    for p in dest.glob("*.jpg"):
        if p.name not in keep:
            p.unlink()
    missing = keep - {p.name for p in dest.glob("*.jpg")}
    assert not missing, f"{mp4}: no JPEG for {sorted(missing)[:5]}"


def prep_reel(mp4: Path, template: dict, record: dict, dest: Path) -> tuple[list[dict], dict]:
    """Sample lines and stats for one reel; frames go to dest."""
    label = convert.rendered_label(ir.expand(template), record["gap_notes"])
    g = gate.gate(mp4)
    assert g.n_frames == label.n_frames, f"{mp4}: {g.n_frames} frames, label says {label.n_frames}"
    plan = chunk.plan(g)
    shown = sorted(set(g.kept) | {s for s, _ in plan})
    extract(mp4, shown, dest)
    split = split_of(label.key)
    samples = [{"reel_id": label.key, "split": split, "n_frames": g.n_frames, "S": s, "E": e, "items": chunk.items(g, s, e),
                "target": target_json(chunk.clip(label, s, e))} for s, e in plan]
    seen = set(shown)
    stats = {"reel_id": label.key, "split": split, "kept": len(g.kept), "n_frames": g.n_frames, "chunks": len(plan),
             "target_chars": [len(x["target"]) for x in samples],
             "unseen": {k: sum(f not in seen for f in v) for k, v in boundaries(label).items()},
             "boundaries": {k: len(v) for k, v in boundaries(label).items()}}
    return samples, stats


def usable(record: dict) -> bool:
    """Real-mode reels (tools.synth_real) and pair clips (tools.synth_pairs, T0c) hold effects on purpose; of the older reels, only those rendered without effects."""
    return record.get("source") in ("synthetic_real", "synthetic_pair") or record.get("effects") is False


def reels(tar: tarfile.TarFile):
    """(name, member dict) per reel folder that has its four files."""
    by: dict[str, dict] = {}
    for m in tar.getmembers():
        if m.isfile() and "/" in m.name:
            d, f = m.name.split("/", 1)
            by.setdefault(d, {})[f] = m
    for d in sorted(by):
        if {"record.json", "template.json", "reel.mp4"} <= set(by[d]):
            yield d, by[d]


def write_code(out: Path) -> None:
    (out / "code" / "app").mkdir(parents=True, exist_ok=True)
    for f in CODE:
        shutil.copy2(config.ROOT / "backend" / "app" / f, out / "code" / "app" / f)
    (out / "system.txt").write_text(chunk.system_prompt(), encoding="utf-8")


def summary(rows: list[dict]) -> dict:
    if not rows:
        return {"reels": 0}
    chars = sorted(c for r in rows for c in r["target_chars"])
    total = lambda k: {x: sum(r[k][x] for r in rows) for x in rows[0][k]}  # noqa: E731
    return {"reels": len(rows), "val_reels": sum(r["split"] == "val" for r in rows), "chunks": sum(r["chunks"] for r in rows),
            "chunks_per_reel": [min(r["chunks"] for r in rows), max(r["chunks"] for r in rows)],
            "kept_share": round(sum(r["kept"] for r in rows) / sum(r["n_frames"] for r in rows), 3),
            "target_chars_p50_p95_max": [chars[len(chars) // 2], chars[int(len(chars) * 0.95)], chars[-1]],
            "boundaries": total("boundaries"), "boundaries_not_shown": total("unseen"),
            "estimate": {"frame_tokens": chunk.FRAME_TOKENS, "chunk_tokens": chunk.CHUNK_TOKENS, "target_reserve": chunk.TARGET_RESERVE}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="stop after this many reels (done ones count)")
    ap.add_argument("--shards", type=Path, default=SHARDS, help="a folder of shard_*.tar, or one tar")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    out, tmp = a.out, a.out / "_tmp"
    write_code(out)
    rows, n = [], 0
    for shard in [a.shards] if a.shards.is_file() else sorted(a.shards.glob("shard_*.tar")):
        with tarfile.open(shard) as tar:
            for d, m in reels(tar):
                if a.limit is not None and n >= a.limit:
                    break
                record = json.load(tar.extractfile(m["record.json"]))
                if not usable(record):
                    continue
                n += 1
                dest = out / "frames" / record["reel_id"]
                if (dest / "done.json").exists():
                    rows.append(json.loads((dest / "done.json").read_text(encoding="utf-8")))
                    continue
                shutil.rmtree(dest, ignore_errors=True)
                tmp.mkdir(parents=True, exist_ok=True)
                tar.extract(m["reel.mp4"], tmp, filter="data")
                samples, stats = prep_reel(tmp / d / "reel.mp4", json.load(tar.extractfile(m["template.json"])), record, dest)
                (dest / "samples.jsonl").write_text("".join(json.dumps(x) + "\n" for x in samples), encoding="utf-8")
                (dest / "done.json").write_text(json.dumps(stats), encoding="utf-8")  # written last: a reel with it is complete
                shutil.rmtree(tmp / d, ignore_errors=True)
                rows.append(stats)
                print(f"{record['reel_id']}: {stats['kept']} kept, {stats['chunks']} chunks, unseen {stats['unseen']}", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    with open(out / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write((out / "frames" / r["reel_id"] / "samples.jsonl").read_text(encoding="utf-8"))
    s = summary(rows)
    (out / "stats.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
