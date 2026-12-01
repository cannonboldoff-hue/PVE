"""One picture per rendered reel for a person to check labels against frames (docs/T0b-Data-Plan.md C4): a row for every shot, picture
and effect start, with its frames on the left and its label on the right.

    cd backend && .venv\\Scripts\\python -m tools.contact_sheet ..\\data\\synth_d2\\shards\\shard_000.tar <out dir> [--reels 10]

Writes <out dir>/<reel>.png. FFmpeg / OpenCV only decode."""
import argparse
import json
import tarfile
import tempfile
from pathlib import Path

import cv2
import numpy as np

from app import ir
from tools import t0_prep

TILE = (162, 288)  # a frame on the sheet: small enough for a long reel, large enough to see a mask edge
LABEL_W = 620
SHOWN = 3  # frames a row shows: first, middle and last of what the row labels


def rows(t: ir.Template) -> list[tuple[str, int, int]]:
    """(label, start, end) per shot, floating picture and effect, in start order."""
    join = {tr.after_slot: tr for tr in t.transitions}
    out = []
    for s in t.slots:
        cam = [x.camera for x in s.tiles if x.camera != "static"] or ([s.camera.value] if s.camera.value != "static" else [])
        tr = join.get(s.id)
        bits = [s.id, s.media.value, s.layout.value, f"camera {cam[0]}" if cam else "", f"then {tr.type.value}" if tr and tr.type.value != "cut" else ""]
        bits += [f"text '{x.text.value}'" for x in t.texts if x.start < s.end and x.end > s.start][:3]
        out.append((" | ".join(b for b in bits if b), s.start, s.end))
    for o in t.overlays:
        m = o.masks[0] if o.masks else None
        out.append((f"{o.id} picture {o.media}{f' | mask {m.shape}' + (' inverted' if m.inverted else '') if m else ''} | {len(o.keys)} keys", o.start, o.end))
    out += [(f"{e.id} effect {e.type.value}", e.start, e.end) for e in t.effects]
    return sorted(out, key=lambda r: r[1])


def sheet(mp4: Path, t: ir.Template) -> np.ndarray:
    cap, frames = cv2.VideoCapture(str(mp4)), []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames.append(cv2.resize(fr, TILE, interpolation=cv2.INTER_AREA))
    out = []
    for label, a, b in rows(t):
        at = [a, (a + b) // 2, b - 1][:SHOWN]
        pics = np.hstack([frames[min(f, len(frames) - 1)] for f in at])
        text = np.full((TILE[1], LABEL_W, 3), 255, np.uint8)
        lines = [f"frames {a}-{b} (shown {', '.join(map(str, at))})", *label.split(" | ")]
        for i, line in enumerate(lines):
            cv2.putText(text, line, (8, 22 + 24 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1, cv2.LINE_AA)
        out += [np.hstack([pics, text]), np.full((4, pics.shape[1] + LABEL_W, 3), (0, 200, 255), np.uint8)]
    return np.vstack(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("shard", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--reels", type=int, default=10)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(a.shard) as tar, tempfile.TemporaryDirectory() as tmp:
        for name, m in list(t0_prep.reels(tar))[:a.reels]:
            tar.extract(m["reel.mp4"], tmp, filter="data")
            t = ir.expand(json.load(tar.extractfile(m["template.json"])))
            cv2.imwrite(str(a.out / f"{name}.png"), sheet(Path(tmp) / name / "reel.mp4", t))
            print(a.out / f"{name}.png", t.n_frames, "frames,", len(t.slots), "shots,", len(t.overlays), "pictures,", len(t.effects), "effects")


if __name__ == "__main__":
    main()
