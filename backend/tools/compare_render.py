"""Render a template over one fill photo and compare it with its reference reel, frame by frame.

    .venv\\Scripts\\python -m tools.compare_render <gold reel dir> <fill photo> [--out DIR] [--template FILE]

Writes into --out (default <gold reel dir>/render): render.mp4 (reference audio copied, never analysed), compare.mp4
(reference left, ours right), scores.json (per frame: mean pixel difference, and the framing of both pictures against the
fill photo) and sheet_<first frame>.png strips (reference over ours, every frame). FilmCraft draws; FFmpeg only decodes,
fits the photo to the frame and joins files."""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import convert, export, ir  # noqa: E402
from app.clients import ff  # noqa: E402

SIZE = (270, 480)  # frames are compared and sheeted at this size: enough for layout and colour, fast to read
FILL_SECONDS = 15  # longer than any slot's source cursor on a short reel
MATCHES = 25  # fewer feature matches than this and the framing is not trusted (blur, flash, black)
SHEET = 22  # frames per strip


def fill_clip(photo: Path, w: int, h: int, out: Path) -> Path:
    """The photo as a still video of the frame's size, cover-cropped (what a user's shot dropped on a slot looks like)."""
    w, h = w - w % 2, h - h % 2
    ff.run(["-y", "-loop", "1", "-framerate", "30", "-i", photo, "-t", str(FILL_SECONDS),
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1",
            "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", out])
    return out


def photo_clip(photo: Path, out: Path) -> Path:
    """The photo at its own size as a still video: what a collage box covers itself from."""
    ff.run(["-y", "-loop", "1", "-framerate", "30", "-i", photo, "-t", str(FILL_SECONDS), "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
            "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", out])
    return out


def frames(video: Path) -> list[np.ndarray]:
    cap, out = cv2.VideoCapture(str(video)), []
    while True:
        ok, fr = cap.read()
        if not ok:
            return out
        out.append(cv2.resize(fr, SIZE, interpolation=cv2.INTER_AREA))


class Framing:
    """Which part of the photo a frame shows: [visible width, centre x, centre y] as shares of the photo, or None."""

    def __init__(self, photo: Path):
        self.img = cv2.imread(str(photo), cv2.IMREAD_GRAYSCALE)
        self.orb = cv2.ORB_create(4000)
        self.kp, self.d = self.orb.detectAndCompute(self.img, None)

    def __call__(self, frame: np.ndarray) -> list[float] | None:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        kp, d = self.orb.detectAndCompute(g, None)
        if d is None or len(kp) < MATCHES:
            return None
        m = [p[0] for p in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d, self.d, k=2) if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
        if len(m) < MATCHES:
            return None
        a = np.float32([kp[x.queryIdx].pt for x in m])
        b = np.float32([self.kp[x.trainIdx].pt for x in m])
        mat, inl = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=3)
        if mat is None or inl.sum() < MATCHES:
            return None
        (h, w), (ph, pw) = g.shape, self.img.shape
        cx, cy = mat @ np.array([w / 2, h / 2, 1.0])
        return [round(float(w * np.hypot(mat[0, 0], mat[1, 0]) / pw), 3), round(float(cx / pw), 3), round(float(cy / ph), 3)]


def sheets(ref: list, ours: list, out: Path) -> None:
    for old in out.glob("sheet_*.png"):
        old.unlink()
    n = min(len(ref), len(ours))
    for a in range(0, n, SHEET):
        row = lambda fr: np.hstack([cv2.resize(fr[i], (90, 160)) if i < n else np.zeros((160, 90, 3), np.uint8) for i in range(a, a + SHEET)])  # noqa: E731
        cv2.imwrite(str(out / f"sheet_{a:03d}.png"), np.vstack([row(ref), np.full((6, 90 * SHEET, 3), (0, 255, 255), np.uint8), row(ours)]))


def compare(reel: Path, photo: Path, out: Path, template: Path | None = None) -> dict:
    t = ir.Template.model_validate_json((template or reel / "template.json").read_text(encoding="utf-8"))
    src = t.narrative.get("source", {})
    out.mkdir(parents=True, exist_ok=True)
    cover = fill_clip(photo, int(src.get("width") or 1080), int(src.get("height") or 1920), out / "fill.mp4")
    whole = photo_clip(photo, out / "photo.mp4")
    assets = convert.assets(t)  # one fill per asset: single shots get the frame-sized picture, collage boxes the whole photo
    boxed = {a for slot, row in zip(t.slots, assets) if slot.layout_boxes for a in row}
    fill = [whole if a in boxed else cover for a in range(1 + max(a for row in assets for a in row) + len(convert.media_overlays(t)))]
    report = export.export(t, out / "silent.mp4", fill=fill, effectcraft=out / "ec", work=out / "work")
    ref_video = reel / "reel.mp4"
    ff.run(["-y", "-i", out / "silent.mp4", "-i", ref_video, "-map", "0:v", "-map", "1:a?", "-c", "copy", out / "render.mp4"])
    ff.run(["-y", "-i", ref_video, "-i", out / "render.mp4", "-filter_complex",
            "[0:v]scale=540:960,setsar=1[a];[1:v]scale=540:960,setsar=1[b];[a][b]hstack=shortest=1[v]",
            "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "18", "-c:a", "copy", out / "compare.mp4"])
    ref, ours = frames(ref_video), frames(out / "render.mp4")
    framing = Framing(photo)
    rows = [{"n": i, "diff": round(float(np.abs(a.astype(np.int16) - b).mean()), 1), "ref": framing(a), "ours": framing(b)}
            for i, (a, b) in enumerate(zip(ref, ours))]
    sheets(ref, ours, out)
    both = [r for r in rows if r["ref"] and r["ours"]]
    summary = {"frames": len(rows), "mean_diff": round(float(np.mean([r["diff"] for r in rows])), 2),
               "framed": len(both),
               "framing_within_002": sum(max(abs(x - y) for x, y in zip(r["ref"], r["ours"])) <= 0.02 for r in both),
               "report_rows": len(report)}
    (out / "scores.json").write_text(json.dumps({"summary": summary, "report": report, "frames": rows}), encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("reel", type=Path)
    p.add_argument("photo", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--template", type=Path)
    a = p.parse_args()
    print(json.dumps(compare(a.reel.resolve(), a.photo.resolve(), (a.out or a.reel / "render").resolve(), a.template)))


if __name__ == "__main__":
    main()
