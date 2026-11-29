"""render.mp4 and compare.mp4 for every gold reel, each slot filled with that reel's own footage.

    .venv\\Scripts\\python -m tools.render_gold [reel name prefix ...] [--force] [--pool DIR] [--skip prefix ...]

A slot (or collage box) gets the VN project's original media for it, from the clip's own in point. Where the project does
not hold that file (or only a placeholder), it gets the same frames cut from reel.mp4; those already carry the reference's
look, so the template's grade and motion apply twice there. Colour cards are drawn as their colour.
--pool DIR holds stand-in user footage, one folder per person: every swappable shot is filled from it (one folder per reel,
photos for photo slots, videos for video slots) instead of the original or reel.mp4; the template's own locked media stays.
--skip leaves the named reels' renders as they are.
Writes gold/<reel>/render/{render.mp4, compare.mp4, fills.json}; reels without reel.mp4 get a silent render.mp4 only."""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import convert, export, ir  # noqa: E402
from app.clients import ff  # noqa: E402
from tools import app_readers as ar  # noqa: E402
from tools import vn_gold as vg  # noqa: E402

STILL = {".jpg", ".jpeg", ".png", ".webp"}
SPARE = 45  # frames kept past what a slot needs: transition tails and speed rounding
FLAT_STD = 6.0  # pixel spread below which a picture is one colour
GREY = "#808080"  # a box with neither media nor a reference to cut it from


def media_index() -> dict[str, Path]:
    """File name -> path over every VN project: copies of one template share their media."""
    return {p.name: p for p in vg.VN_DIR.rglob("*") if p.is_file() and not p.name.startswith("placeholder") and "preview" not in p.name}


def scene_of(name: str) -> tuple[dict | None, ir.Template | None]:
    d = vg.project_dir(vg.VN_DIR / name)
    scene = ar.read(d) if d else None
    return scene, ar.to_template(scene, name) if scene else None


def sources(scene: dict) -> dict[tuple[str, int], dict]:
    """(slot id, box number) -> the scene item (main clip or layer) drawn there."""
    out = {}
    for sc in scene["slots"]:
        if sid := sc.get("sid"):
            for j, owner in enumerate(sc.get("owners") or [None]):
                out[sid, j] = owner or sc
    return out


def pool_pick(folder: list[Path], photo: bool, used: dict[bool, int]) -> Path:
    """The next file of the wanted kind (any kind when the folder has none), in turn."""
    kind = [f for f in folder if (f.suffix.lower() in STILL) == photo] or folder
    used[photo] = used.get(photo, 0) + 1
    return kind[(used[photo] - 1) % len(kind)]


def flat(p: Path | None) -> bool:
    """A picture of one colour the template ships (a black card saved as a photo): it is template art, not a user's shot."""
    if not p or p.suffix.lower() not in STILL:
        return False
    im = cv2.imread(str(p))
    return im is not None and float(im.std()) < FLAT_STD


def make_clip(src: list, vf: list[str], frames: int, pad: int, out: Path) -> None:
    chain = ["fps=30", *vf, "setsar=1", f"tpad=start={pad}:start_mode=clone:stop=-1:stop_mode=clone", "format=yuv420p"]
    ff.run([*src, "-vf", ",".join(chain), "-frames:v", str(frames), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", out])


def even(v: float) -> int:
    return max(2, int(v) - int(v) % 2)


def cover(w: int, h: int) -> list[str]:
    return [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}"]


def fills(t: ir.Template, scene: dict, ref: Path | None, index: dict[str, Path], work: Path,
          folder: list[Path] | None = None) -> tuple[list[Path], list[str]]:
    """One clip per asset (convert.assets), and where each came from."""
    src_info = t.narrative.get("source", {})
    w, h = even(src_info.get("width") or 1080), even(src_info.get("height") or 1920)
    rows = convert.assets(t)
    handle = [0] * len(t.slots)  # frames FilmCraft shows before a slot's cut: the converter starts the source that far in
    for tr in t.transitions:
        i = next((n for n, s in enumerate(t.slots) if s.id == tr.after_slot), None)
        if tr.type.value != "cut" and i is not None and i + 1 < len(t.slots) and (win := convert.window(t, tr)):
            handle[i + 1] = max(handle[i + 1], t.slots[i].end - win[0])
    items = sources(scene)
    out: dict[int, Path] = {}
    origin: dict[int, str] = {}
    used: dict[bool, int] = {}
    def make(asset: int, item: dict, boxed: bool, crop_own: bool, at: int, length: int, lead: int, photo: bool) -> None:
        """The clip of one asset: `boxed` keeps the whole shot (the box or layer frames it), else it fills the frame."""
        clip = out[asset] = work / f"asset_{asset}.mp4"
        frames = lead + length * 2 + SPARE
        colour = item.get("colour") or item.get("color")
        if not colour and re.fullmatch(r"[0-9A-Fa-f]{8}\.svg", item.get("path") or ""):
            colour = "#" + item["path"][:6]
        media = index.get(item.get("path") or "")
        if colour:
            make_clip(["-f", "lavfi", "-i", f"color=c={colour}:s={w}x{h}:r=30"], [], frames, 0, clip)
            origin[asset] = "colour"
        elif folder and (item.get("swap", True) or not media) and not flat(media):
            shot = pool_pick(folder, photo, used)
            vf = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"] if boxed else cover(w, h)
            loop = ["-loop", "1", "-framerate", "30"] if shot.suffix.lower() in STILL else ["-stream_loop", "-1"]
            make_clip([*loop, "-i", shot], vf, frames, 0, clip)
            origin[asset] = "pool"
        elif media and media.suffix.lower() != ".svg":
            crop = (item.get("raw") or {}).get("crop") or {}
            left, top = crop.get("left", 0.0), crop.get("top", 0.0)
            own = f"crop=trunc(iw*{crop.get('right', 1.0) - left}/2)*2:trunc(ih*{crop.get('bottom', 1.0) - top}/2)*2:iw*{left}:ih*{top}"
            vf = [own, *cover(w, h)] if not boxed else [own] if crop_own else ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
            if media.suffix.lower() in STILL:
                make_clip(["-loop", "1", "-framerate", "30", "-i", media], vf, frames, 0, clip)
            else:
                begin = (item.get("raw") or {}).get("src_in_us", 0) / 1e6
                start = max(0.0, begin - lead / 30)
                make_clip(["-ss", f"{start:.4f}", "-i", media], vf, frames, lead - round((begin - start) * 30), clip)
            origin[asset] = "original"
        elif ref and not crop_own:
            make_clip(["-ss", f"{at / 30:.4f}", "-i", ref], [f"scale={w}:{h}", f"trim=end_frame={max(1, length)}"], frames, lead, clip)
            origin[asset] = "reference"
        else:  # a floating layer moves, so there is nothing fixed to cut from the reference
            make_clip(["-f", "lavfi", "-i", f"color=c={GREY}:s={w}x{h}:r=30"], [], frames, 0, clip)
            origin[asset] = "grey"

    for i, (s, row) in enumerate(zip(t.slots, rows)):
        for j, asset in enumerate(row):
            if asset not in out:
                box = j < len(s.layout_boxes)
                make(asset, items.get((s.id, j)) or {}, box, False, s.start, s.end - s.start, handle[i], s.media.value == "photo")
    layers = {x["oid"]: x for x in scene["layers"] if "oid" in x}  # floating shots follow the slot assets (convert.media_overlays)
    first = 1 + max((a for row in rows for a in row), default=-1)
    for n, o in enumerate(convert.media_overlays(t)):
        item = layers.get(o.id) or {}
        make(first + n, item, True, True, o.start, o.end - o.start, 0, item.get("media") == "photo")
    return [out[a] for a in sorted(out)], [origin[a] for a in sorted(out)]


def render(gold: Path, index: dict[str, Path], folder: list[Path] | None = None) -> dict:
    scene, _ = scene_of(gold.name)
    t = ir.Template.model_validate_json((gold / "template.json").read_text(encoding="utf-8"))
    out = gold / "render"
    work = out / "tmp"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    ref = gold / "reel.mp4" if (gold / "reel.mp4").exists() else None
    clips, origin = fills(t, scene, ref, index, work, folder)
    export.export(t, work / "silent.mp4", fill=clips, effectcraft=work / "ec", work=work / "slots")
    if ref:
        ff.run(["-i", work / "silent.mp4", "-i", ref, "-map", "0:v", "-map", "1:a?", "-c", "copy", out / "render.mp4"])
        ff.run(["-i", ref, "-i", out / "render.mp4", "-filter_complex",
                "[0:v]scale=540:960,setsar=1,fps=30[a];[1:v]scale=540:960,setsar=1,fps=30[b];[a][b]hstack=shortest=1[v]",
                "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "20", "-c:a", "copy", out / "compare.mp4"])
    else:
        shutil.copyfile(work / "silent.mp4", out / "render.mp4")
    counts = {k: origin.count(k) for k in sorted(set(origin))}
    (out / "fills.json").write_text(json.dumps({"counts": counts, "assets": origin}), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("reels", nargs="*")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--pool", type=Path)
    ap.add_argument("--skip", nargs="+", default=[])
    a = ap.parse_args()
    people = sorted((d for d in a.pool.iterdir() if d.is_dir()), key=lambda d: (len(d.name), d.name)) if a.pool else []
    index = media_index()
    for n, gold in enumerate(sorted(p for p in vg.GOLD.iterdir() if (p / "template.json").exists())):
        if (a.reels and not any(gold.name.startswith(w) for w in a.reels)) or any(gold.name.startswith(w) for w in a.skip):
            continue
        folder = sorted(people[n % len(people)].iterdir()) if people else None
        if not a.force and (gold / "render" / "fills.json").exists():
            print(gold.name[:8], "already done", flush=True)
            continue
        try:
            print(gold.name[:8], "ok", render(gold, index, folder), people[n % len(people)].name if people else "", "compare" if (gold / "reel.mp4").exists() else "no reel.mp4: render only", flush=True)
        except Exception as e:  # one broken reel must not stop the batch
            print(gold.name[:8], f"FAIL {type(e).__name__}: {str(e)[-300:]}", flush=True)


if __name__ == "__main__":
    main()
