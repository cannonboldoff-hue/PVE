"""Pack the gold reels as a Kaggle Dataset (pve-gold) for the T0 notebook's gold eval, the same way tools/t0_prep.py
builds the training samples: the F1 gate's frames, F2's chunks, and per chunk the target `rendered_label` clipped to
[S, E) (what the render shows). Gold is the test set, never trained on; this only reads gold/ and writes the pack.

    cd backend && .venv\\Scripts\\python -m tools.t0_gold --out ..\\training\\gold_pack [--meta ..\\training\\t0\\dataset-metadata.json]
    cd ..\\training\\gold_pack && kaggle datasets create -p . --dir-mode zip   # first time; `version` after

The pack holds frames/<reel>/*.jpg (every gold reel in one folder, like t0_pack's frames_val), gold_samples.jsonl
(one line a chunk: reel_id, S, E, items, target), and code/ (app/ plus tools/score_model.py) so the notebook can
expand and score without the training dataset. The notebook attaches pve-gold beside the newest checkpoint, decodes
each gold chunk, and scores predictions against the targets with tools.score_model (per-track F1)."""
import argparse
import json
import os
import shutil
from pathlib import Path

from app import chunk, config, convert, gate, ir
from tools import t0_prep

GOLD = config.ROOT / "gold"
CODE_APP = t0_prep.CODE  # what the notebook imports at eval time: __init__, config, ir, chunk (not convert/gate, used only here)
OWNER_FALLBACK = "kirannandi123"


def reels():
    return sorted(p for p in GOLD.iterdir() if p.is_dir() and (p / "template.json").exists() and (p / "reel.mp4").exists())


def prep_reel(mp4: Path, template: dict, report: list, dest: Path):
    """As tools.t0_prep.prep_reel, but tolerant of a render one frame longer than the template (real VN exports are;
    synth renders are exact). The gate is trimmed to the template's frame count, which is the truth for the edits."""
    label = convert.rendered_label(ir.expand(template), report)
    g = gate.gate(mp4)
    assert 0 <= g.n_frames - label.n_frames <= 1, f"{mp4}: render {g.n_frames} frames, template {label.n_frames}"
    if g.n_frames != label.n_frames:  # drop the render's trailing frame; keep the gate's choices below it
        kept = [k for k in g.kept if k < label.n_frames]
        g = gate.Gated(kept=kept, gaps=gate.gaps_of(kept, label.n_frames), n_frames=label.n_frames, diff=g.diff[:label.n_frames])
    plan = chunk.plan(g)
    shown = sorted(set(g.kept) | {s for s, _ in plan})
    t0_prep.extract(mp4, shown, dest)
    samples = [{"reel_id": label.key, "split": "gold", "n_frames": g.n_frames, "S": s, "E": e, "items": chunk.items(g, s, e),
                "target": json.dumps(ir.compact(chunk.clip(label, s, e)), separators=(",", ":"))} for s, e in plan]
    return samples, {"reel_id": label.key, "kept": len(g.kept), "n_frames": g.n_frames, "chunks": len(plan)}


def prep(out: Path, meta: dict | None) -> dict:
    frames, tmp = out / "frames", out / "_tmp"
    out.mkdir(parents=True, exist_ok=False)  # a fresh folder: never mix two packs
    rows, stats = [], []
    for d in reels():
        template = json.loads((d / "template.json").read_text(encoding="utf-8"))
        rec = json.loads((d / "record.json").read_text(encoding="utf-8"))
        dest = tmp / d.name
        samples, st = prep_reel(d / "reel.mp4", template, rec["convert_report"], dest)
        for x in samples:
            x["split"] = "gold"
        rows += samples
        stats.append({"reel_id": st["reel_id"], "chunks": st["chunks"], "kept": st["kept"], "n_frames": st["n_frames"]})
        for f in dest.glob("*.jpg"):
            (frames / d.name).mkdir(parents=True, exist_ok=True)
            os.link(f, frames / d.name / f.name)
        print(f"{d.name}: {st['kept']} kept, {st['chunks']} chunks", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    (out / "gold_samples.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
    (out / "code" / "app").mkdir(parents=True)
    for f in CODE_APP:
        shutil.copy2(config.ROOT / "backend" / "app" / f, out / "code" / "app" / f)
    (out / "code" / "tools").mkdir()
    (out / "code" / "tools" / "__init__.py").write_text("")
    shutil.copy2(config.ROOT / "backend" / "tools" / "score_model.py", out / "code" / "tools" / "score_model.py")
    owner = meta["id"].split("/")[0] if meta else OWNER_FALLBACK
    licenses = meta.get("licenses", [{"name": "other"}]) if meta else [{"name": "other"}]
    (out / "dataset-metadata.json").write_text(json.dumps({
        "id": f"{owner}/pve-gold", "title": "pve-gold", "licenses": licenses,
        "subtitle": "Gold reel frames and chunk targets for the PVE T0 eval (test set)",
        "description": ("The PVE gold/test reels: real editor templates read from VN projects, held out of training. Per reel the "
                        "F1-gated frames (544x960 JPEG at 30 fps) and one sample line a chunk in gold_samples.jsonl, whose target "
                        "is the compact ir.Template the render shows, clipped to the chunk. Private test data; not for redistribution.")}, indent=2))
    return {"reels": len(stats), "chunks": len(rows), "frames": sum(1 for _ in frames.rglob("*.jpg")),
            "chunk_tokens": chunk.CHUNK_TOKENS}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=config.ROOT / "training" / "gold_pack")
    ap.add_argument("--meta", type=Path, help="an existing dataset's dataset-metadata.json (owner, licence)")
    a = ap.parse_args()
    meta = json.loads(a.meta.read_text(encoding="utf-8")) if a.meta else None
    print(json.dumps(prep(a.out, meta), indent=1))


if __name__ == "__main__":
    main()
