"""T0c pair clips (docs/T0c-Pair-Data-Plan.md): one short plain clip with exactly one edit, rendered with the edit ("after": the training
sample, the same input the model sees at run time) and without it ("before": never an input; it proves the edit shows and makes the
"no edit" samples). The edits are drawn by tools/synth_real.py's own builders, so a pair target is the same template language as a reel's.

    specs(index)            -> the 2,400 specs, every group spread evenly through the list, so any slice has the same mix
    build(spec, fills)      -> (after, before, window): two valid templates and the frames the edit lives in; before is None for "no edit"
    measure / visible       -> does the edit show in the render? A clip that does not is dropped, never relabelled
    python -m tools.synth_pairs sheet <shard.tar> <out dir> [--clips 40]   a sheet to judge the labels by (after alone, then before / after)

Rendering is tools/synth_local.py --mode pairs (data/synth_d3). Sources are the D1 fill pool, never gold footage."""
import argparse
import collections
import hashlib
import json
import random
import tarfile
import tempfile
from functools import lru_cache
from pathlib import Path

from app import ec, ir
from tools import synth_real as sy, synth_reels as sr

W, H = sr.W, sr.H
SEED = 0
FRAMES = (16, 30)  # a clip's length; a transition clip is two shots, so longer
TRANSITION_FRAMES = (24, 36)
PRESET_HOLD = 8  # frames a text preset's clip runs past its own animation: a preset cut short is invisible (cardFlipIn shows nothing in 14 frames)
FLASH_FRAMES, LONG_SHARE = (3, 10), (0.6, 1.0)  # an effect is a flash of 3 to 10 frames or covers 60 to 100% of the clip (half each, as in the reels)
PICTURES = {1: 0.5, 2: 0.3, 3: 0.2}  # floating pictures in an overlay clip
MASK_TRIES = 30

# Gold's ids as the T0b model got them wrong (score_model --by-id on session 4; aggregate ids only, U6), then ids the reels hardly drew. 20 in all.
PRIORITY_EFFECTS = ["black_white", "proc_amp", "vignette", "gaussian_blur", "brightness_contrast", "horizontal_flip", "vertical_flip", "rgb_split",
                    "light_leaks", "offset", "move", "mosaic", "spherize", "wiggle", "channel_mix", "noise", "lens_distortion", "strobe", "lens_flare",
                    "brush_strokes"]
PRIORITY_COPIES, TAIL_IDS, TAIL_COPIES = 24, 40, 4  # clips an id; the long tail stays weak on purpose (plan section 3)
# Counts an id (the plan's section 3.1 scaled for 2,400 clips). Camera follows the T0b diagnosis: gold is about 54% `other`, which the model never answered.
CAMERA = {"other": 150, "zoom_in": 60, "zoom_out": 50, "pan_left": 15, "pan_right": 15, "tilt_up": 15, "tilt_down": 15}
SPEED = {"slow": 50, "fast": 50, "ramp": 30, "reverse": 30}
LAYOUT = {"blur_fill": 55, "pip": 15, "collage": 15, "split_h": 3, "split_v": 2}
TRANSITION = {"dip_to_black": 35, "glow": 35, "zoom_blur": 35}  # the three gold uses most
MASK = {"circle": 30, "rounded_rect": 30, "band": 10}
OVERLAY, NONE, PLAIN_TEXT, PRESET_TEXTS, PRESET_COPIES = 320, 480, 95, 12, 10  # no-edit clips are 20% of all
N_PAIRS = 2400

# How much of the clip must differ, before against after, over the edit's window. Estimates until the pilot (plan phase B) shows the
# spread of real renders. A clip under them is dropped: a label for an edit nobody can see teaches the model to hallucinate.
PIXEL_STEP = 20  # a pixel counts as changed when any channel moved more than this (0 to 255)
MEAN_MIN, CHANGED_MIN = 3.0, 0.02  # mean absolute difference, or the share of changed pixels: a small picture changes few pixels but plainly
TEXT_CHANGED_MIN = 0.004  # a word is small: about 1% of the frame, and 0.4% over the frames before a preset has drawn it
LONG_MEAN_MIN, LONG_CHANGED_MIN = 8.0, 0.30  # strength floor of a long effect: with no flash to compare with, only a clear look can be told from plain footage


@lru_cache(maxsize=1)
def effect_ids() -> tuple[list[str], list[str]]:
    """(priority, tail): the priority ids that can be drawn (topped up from the rest if one cannot), then 40 more, fixed by SEED."""
    drawn = [i for i in sy.drawable()["effect"] if i not in sy.KEYING and not i.startswith("ec.")]
    priority = [i for i in PRIORITY_EFFECTS if i in drawn]
    rest = sorted(set(drawn) - set(priority))
    random.Random(SEED).shuffle(rest)
    short = len(PRIORITY_EFFECTS) - len(priority)
    tail = rest[short:short + TAIL_IDS]
    assert len(tail) == TAIL_IDS, f"only {len(rest)} drawable effect ids besides the priority ones"
    return priority + rest[:short], tail


@lru_cache(maxsize=1)
def text_presets() -> list[str]:
    presets = sorted(p for p in sy.drawable()["text_preset"] if ec.presets()[p]["direction"] == "in")
    return sorted(random.Random(SEED).sample(presets, PRESET_TEXTS))


def preset_frames(preset: str) -> int:
    """Frames a text preset needs to show its whole animation; a looping one (jitter) needs only a few."""
    return ec.shown_frames(preset, 10_000) if ec.presets()[preset]["seconds"] > 0 else 8


def interleave(parts: list[list]) -> list:
    """Every part spread evenly through the result (the k-th of m items sits at (k + 0.5) / m), so a slice of it holds each part in proportion."""
    keyed = [((k + 0.5) / len(p), j, k, x) for j, p in enumerate(parts) for k, x in enumerate(p)]
    return [x for *_, x in sorted(keyed, key=lambda t: t[:3])]


def clips() -> list[tuple[str, str]]:
    """(group, id) of all N_PAIRS clips, in the order they are rendered and sliced into batches."""
    priority, tail = effect_ids()
    each = lambda g, counts: interleave([[(g, i)] * c for i, c in counts.items()])  # noqa: E731
    groups = [interleave([[("effect", i)] * PRIORITY_COPIES for i in priority] + [[("effect", i)] * TAIL_COPIES for i in tail]),
              [("overlay", "picture")] * OVERLAY, each("camera", CAMERA), each("speed", SPEED),
              each("text", {"plain": PLAIN_TEXT, **{p: PRESET_COPIES for p in text_presets()}}),
              each("transition", TRANSITION), each("layout", LAYOUT), each("mask", MASK), [("none", "plain")] * NONE]
    return interleave(groups)


class Pool:
    """Sources dealt round-robin from a seeded shuffle, so none is used much more than another and a clip never repeats one inside an id."""

    def __init__(self, index: list[dict], rng: random.Random):
        self.ids, self.at = {}, {"video": 0, "photo": 0}
        for kind in self.at:
            self.ids[kind] = sorted(e["id"] for e in index if e["kind"] == kind)
            rng.shuffle(self.ids[kind])

    def take(self, kind: str, avoid: set[str]) -> str:
        ids = self.ids[kind]
        for _ in range(len(ids)):
            x = ids[self.at[kind] % len(ids)]
            self.at[kind] += 1
            if x not in avoid:
                return x
        raise ValueError(f"no {kind} source left that is not already used")


def assets(group: str, id_: str) -> int:
    """Fill clips the slots take: one a shot, one a box of a boxed layout."""
    return len(sr.BOXES[id_]) if group == "layout" else 2 if group == "transition" else 1


def specs(index: list[dict], seed: int = SEED) -> list[dict]:
    """All N_PAIRS specs: {i, r, group, id, n, long, k, media}. `media` are source ids in the order the converter takes fills: the
    slots' assets, then k floating pictures. Speed clips take videos only (a still shows no speed); the rest are 30% stills as in reels."""
    pool, used, out = Pool(index, random.Random(seed)), collections.defaultdict(set), []
    for i, (g, id_) in enumerate(clips()):
        rng = random.Random(seed * 1_000_003 + i)
        k = rng.choices(list(PICTURES), list(PICTURES.values()))[0] if g == "overlay" else 1 if g == "mask" else 0
        media: list[str] = []
        for _ in range(assets(g, id_) + k):
            kind = "video" if g == "speed" or rng.random() >= sy.PHOTO_SHARE else "photo"
            media.append(pool.take(kind, used[g, id_] | set(media)))
        used[g, id_].update(media)
        n = rng.randint(*(TRANSITION_FRAMES if g == "transition" else FRAMES))
        if g == "text" and id_ != "plain":
            n = max(n, preset_frames(id_) + PRESET_HOLD)
        out.append({"i": i, "r": i, "group": g, "id": id_, "n": n,
                    "long": g == "effect" and rng.random() < 0.5, "k": k, "media": media})
    assert len(out) == N_PAIRS
    return out


def plan(n: int, index: list[dict], path: Path) -> list[dict]:
    """synth_local's plan.jsonl for pairs: rows {i, r, attempt, media, sha1, spec}, written once and then only read, so a rerun or a
    later batch keeps every clip it already has. n is how many of the N_PAIRS to plan."""
    assert n <= N_PAIRS, f"only {N_PAIRS} pair specs exist"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []
    if len(rows) < n:
        with path.open("a", encoding="utf-8") as f:
            for s in specs(index)[len(rows):n]:
                rows.append({"i": s["i"], "r": s["r"], "attempt": 0, "media": s["media"],
                             "sha1": hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest(), "spec": s})
                f.write(json.dumps(rows[-1]) + "\n")
    return rows[:n]


def build(spec: dict, fills: list[Path]) -> tuple[ir.Template, ir.Template | None, tuple[int, int]]:
    """(after, before, window). Both templates are one plain shot (two for a transition) that differ by the one edit; window is the frames
    the edit lives in. The same spec and fills give the same pair."""
    g, id_, n = spec["group"], spec["id"], spec["n"]
    rng, photo = random.Random(spec["r"] * 7919 + 13), [sr.is_photo(f) for f in fills]

    def fresh() -> ir.Template:
        shots = [(0, n // 2), (n // 2, n)] if g == "transition" else [(0, n)]
        slots = [ir.Slot(id=f"s{j + 1:02d}", start=a, end=b, media=ir.F[ir.Media](value="photo" if photo[j] else "video")) for j, (a, b) in enumerate(shots)]
        return ir.Template(v=1, key=f"pair_{spec['r']:05d}", n_frames=n, slots=slots, narrative={"source": {"width": W, "height": H}})

    after, before, window = fresh(), fresh(), (0, n)
    s0 = after.slots[0]
    if g == "none":
        before = None
    elif g == "effect":
        d = min(n, rng.randint(max(3, int(n * LONG_SHARE[0])), n) if spec["long"] else rng.randint(*FLASH_FRAMES))
        a = rng.randint(0, n - d)
        after.effects, window = [ir.Effect(id="e01", type=id_, start=a, end=a + d, params=sy.effect_settings(id_, rng))], (a, a + d)
    elif g == "overlay":
        after.overlays = [sy.picture(rng, j + 1, n, "photo" if photo[1 + j] else "video") for j in range(spec["k"])]
        window = (min(o.start for o in after.overlays), max(o.end for o in after.overlays))
    elif g == "mask":
        for _ in range(MASK_TRIES):  # a still picture: its mask then needs no keys
            o = sy.picture(rng, 1, n, "photo" if photo[1] else "video")
            if len(o.keys) == 1 and not o.masks:
                break
        o.keys, o.masks = o.keys[:1], []
        before.overlays = [o.model_copy(deep=True)]
        o.masks = [sy.mask_for(rng, o.keys[0].box, id_)]
        after.overlays, window = [o], (o.start, o.end)
    elif g == "camera":
        name, keys = sy.camera(rng, 0, n, id_)
        s0.camera, s0.camera_path = ir.F[ir.CameraMove](value=name), keys
    elif g == "speed":
        if id_ == "reverse":
            s0.reverse = True
        else:
            f = rng.choice({"slow": [0.5], "fast": [1.5, 2.0]}.get(id_, [0.5, 1.5, 2.0]))
            s0.speed = [(0.0, 1.0), (0.5, f)] if id_ == "ramp" or rng.random() < 0.5 else [(0.0, f)]  # a step or a ramp from the start
            s0.speed_ramp = id_ == "ramp"
    elif g == "text":
        if id_ == "plain":
            a = rng.randint(0, n // 3)
            b = rng.randint(min(n, a + 8), n)
        else:  # the whole animation, then a hold
            a = rng.randint(0, min(4, n - preset_frames(id_) - PRESET_HOLD))
            b = min(n, a + preset_frames(id_) + rng.randint(PRESET_HOLD // 2, PRESET_HOLD))
        after.texts, window = [sy.text_event(rng, 1, a, b, sy.words(rng), rng.uniform(*sy.TEXT_SIZE), rng.uniform(0.40, 0.55), "none" if id_ == "plain" else id_)], (a, b)
    elif g == "transition":
        w = rng.randint(6, min(12, n // 2, n - n // 2))
        a = n // 2 - w // 2
        after.transitions = [ir.Transition(after_slot="s01", type=id_, start=a, end=a + w, params=sr.transition_params(id_, rng.randrange(1000)))]
        before.transitions, window = [ir.Transition(after_slot="s01", type="cut", start=n // 2, end=n // 2, params={})], (a, a + w)
    elif g == "layout":
        ph = photo[0]
        sy.layout(rng, s0, ph, id_)
        s0.media = ir.F[ir.Media](value="photo" if ph and all(photo[j] for j in range(len(s0.layout_boxes))) else "video")  # a mixed collage counts as video
    else:
        raise ValueError(f"unknown group {g!r}")
    if g != "transition":
        after.transitions = []
    check = lambda t: ir.expand(ir.compact(t))  # noqa: E731 (what the model would be trained to emit must survive the round trip)
    return check(after), (check(before) if before else None), window


def measure(before: Path, after: Path, window: tuple[int, int]) -> dict:
    """Mean absolute difference and share of changed pixels between the two renders over the window's frames, at compare_render's size."""
    import numpy as np  # noqa: PLC0415
    from tools import compare_render as cr  # noqa: PLC0415
    a, b = cr.frames(before)[window[0]:window[1]], cr.frames(after)[window[0]:window[1]]
    assert a and len(a) == len(b), f"{len(a)} frames before, {len(b)} after, in {window}"
    d = [np.abs(x.astype(np.int16) - y.astype(np.int16)).max(axis=2) for x, y in zip(a, b)]  # per pixel, the largest channel move
    mean = float(np.mean([np.abs(x.astype(np.int16) - y.astype(np.int16)).mean() for x, y in zip(a, b)]))
    return {"mean": round(mean, 2), "changed": round(float(np.mean([(x > PIXEL_STEP).mean() for x in d])), 4)}


def visible(spec: dict, m: dict) -> bool:
    """Does the edit show enough to be a label? A long effect needs the strength floor; any other edit the lower one."""
    if spec["group"] == "effect" and spec["long"]:
        return m["mean"] >= LONG_MEAN_MIN or m["changed"] >= LONG_CHANGED_MIN
    if spec["group"] == "text":
        return m["changed"] >= TEXT_CHANGED_MIN or m["mean"] >= MEAN_MIN
    return m["mean"] >= MEAN_MIN or m["changed"] >= CHANGED_MIN


def sheet(shard: Path, out: Path, clips_wanted: int = 40, per_sheet: int = 10) -> list[Path]:
    """Sheets of clips from one shard: after alone with no label (to judge the edit without a reference), then before | after with the label."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    from tools import compare_render as cr, t0_prep  # noqa: PLC0415
    tile, label_w, rows_alone, rows_pairs = (135, 240), 520, [], []
    out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(shard) as tar, tempfile.TemporaryDirectory() as tmp:
        for name, m in list(t0_prep.reels(tar))[:clips_wanted]:
            if "before.mp4" not in m:
                continue  # a "no edit" clip has none
            for f in ("reel.mp4", "before.mp4"):
                tar.extract(m[f], tmp, filter="data")
            rec = json.load(tar.extractfile(m["record.json"]))["pair"]
            a, b = rec["window"]
            at = [a, (a + b) // 2, b - 1]
            show = lambda f: np.hstack([cv2.resize(cr.frames(Path(tmp) / name / f)[i], tile, interpolation=cv2.INTER_AREA) for i in at])  # noqa: E731
            after, before = show("reel.mp4"), show("before.mp4")
            text = np.full((tile[1], label_w, 3), 255, np.uint8)
            for j, line in enumerate([f"{name}  {rec['group']} / {rec['id']}" + (" (long)" if rec.get("long") else ""), f"frames {a}-{b}",
                                      f"mean {rec['mean']}  changed {rec['changed']}"]):
                cv2.putText(text, line, (8, 24 + 26 * j), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 1, cv2.LINE_AA)
            alone, pair = np.hstack([after, np.full((tile[1], label_w, 3), 255, np.uint8)]), np.hstack([before, after, text])
            rows_alone += [alone, np.full((4, alone.shape[1], 3), (0, 200, 255), np.uint8)]
            rows_pairs += [pair, np.full((4, pair.shape[1], 3), (0, 200, 255), np.uint8)]
    paths = []
    for kind, rows in (("after_only", rows_alone), ("pairs", rows_pairs)):
        for k in range(0, len(rows), per_sheet * 2):  # rows are (clip, bar) twos; the widest row sets the sheet's width
            width = max(r.shape[1] for r in rows)
            p = out / f"{kind}_{k // (per_sheet * 2):02d}.png"
            cv2.imwrite(str(p), np.vstack([np.pad(r, ((0, 0), (0, width - r.shape[1]), (0, 0)), constant_values=255) for r in rows[k:k + per_sheet * 2]]))
            paths.append(p)
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("sheet",))
    ap.add_argument("shard", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--clips", type=int, default=40)
    a = ap.parse_args()
    for p in sheet(a.shard, a.out, a.clips):
        print(p)


if __name__ == "__main__":
    main()
