"""D1 synthetic reels: 30 s templates that between them use every id the converter rows of docs/capability.json say FilmCraft draws, rendered over
the user's own photos and videos (data/data/files/<n>/). The label is the template that was drawn, so ground truth is exact.

    .venv\\Scripts\\python -m tools.synth_reels [-j 2] [reel numbers, 1..10]

Writes training/synthetic/reel_NN/{reel.mp4, template.json (ir.compact), record.json}; record.json is
{reel_id, source: synthetic, frames, gap_notes, label, covers}. Folder n of the media feeds reel n."""
import json
import os
from functools import lru_cache
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert, ec, export, ir  # noqa: E402
from tools import prompt_gen  # noqa: E402
from tools import render_check as rc  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MEDIA = ROOT / "data" / "data" / "files"
OUT = ROOT / "training" / "synthetic"
W, H, N = 544, 960, 900  # 30 s at 30 fps; the model plan's frame size (a 9:16 reel)
REELS = 10  # a round: one reel per media folder; ids are dealt round-robin so ten reels cover the whole table
TOTAL = 100  # ten rounds; round k > 0 shuffles the ids and the slot lengths, so its reels differ from round 0's
SOURCE_SECONDS = 12  # each photo / video is normalised to this length: the longest slot at 2x speed stays inside it
LENGTHS = [80, 85, 75, 90, 80, 85, 75, 90, 80, 80, 80]  # slot lengths, sum N; every slot has room for a transition's handles
WINDOW = 9  # half of a transition window, frames
EFFECT_LEN, TEXT_LEN = 45, 80
COLOURS = ["#FF3B30", "#34C759", "#0A84FF", "#FFD60A", "#FF2D92"]
WORDS = ["SUMMER VIBES", "WATCH THIS", "NEW DROP", "LOVE IT", "DAY ONE", "GOOD TIMES", "TRY IT", "SO CLEAN"]
LAYOUTS = ["split_v", "split_h", "collage", "pip", "blur_fill"]  # one collage slot per reel, rotating
BOXES = {
    "split_v": [(0, 0, .5, 1), (.5, 0, .5, 1)],
    "split_h": [(0, 0, 1, .5), (0, .5, 1, .5)],
    "collage": [(0, 0, .5, .5), (.5, 0, .5, .5), (0, .5, .5, .5), (.5, .5, .5, .5)],
    "pip": [(0, 0, 1, 1), (.62, .06, .32, .22)],
    "blur_fill": [(.05, .28, .9, .44)],
}
PHOTOS = {"1", "2", "5", "6"}  # files 1, 2, 5, 6 of every folder are photos (selfie_and_video.csv)
MOVES = ["speed", "reverse", "freeze", "camera", "rotation", "shake"]  # slots 1..6 each take one, rotated per reel
ZOOMS = {"zoom_in": (.2, .2, .6, .6), "zoom_out": (-.0, 0, 1, 1), "pan_left": (.3, 0, .7, 1), "pan_right": (0, 0, .7, 1),
         "tilt_up": (0, .3, 1, .7), "tilt_down": (0, 0, 1, .7)}


D1_FIELDS = {"transition", "transition_param", "effect", "effect_strength", "text_preset", "overlay", "layer", "tiles", "speed", "reverse", "freeze",
             "camera", "rotation", "shake", "effect_param", "blend", "mask", "text_style", "shape_style", "key_ease", "key", "caption", "cutout"}  # the fields build() deals (C5b: C4's too)
SHUFFLED = ("transition", "effect", "text_preset", "effect_param", "blend", "mask", "text_style", "shape_style", "key_ease", "caption")  # lists a later round deals in another order
EFFECT_GAP = 45  # least frames between two effect starts: an effect lasts EFFECT_LEN, so the windows never stack
FIT = (N - 1 - 30) // EFFECT_GAP + 1  # effects one reel can hold (starts 30, 75, ... before the last frame): 20. C11's 302 effect ids need about 30 a reel, so each reel drops its last ones and a later round's shuffle places them
SPREAD = ("effect", "effect_strength", "key")  # fields a round of REELS cannot cover on its own (more effects than FIT a reel): missing() skips them; synth_vocab.under_covered checks them over the whole run
SETTING_KINDS = ("float", "angle", "bool", "choice", "color")  # the setting types a template can write (convert.coerce)


def capability() -> dict[str, list[str]]:
    """Ids the converter writes and FilmCraft draws, by field."""
    out: dict[str, list[str]] = {}
    for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")):
        if r.get("via", "converter") != "converter":  # a raw row is drawn by the engine, not written by the converter: ir.py has no such id
            continue
        if r["field"] not in D1_FIELDS:  # crop rows are FilmCraft's own, under the collage
            continue
        if r["writes"] and r["renders"] is True and not (r["field"] == "transition" and r["id"] in convert.PROMOTED_TRANSITIONS):
            out.setdefault(r["field"], []).append(r["id"])
    return out


PHOTO_TAG = "_photo"  # a normalised clip whose stem ends like this was a still (the numbered folders mark theirs by PHOTOS instead)


def is_photo(p: Path) -> bool:
    return p.stem.endswith(PHOTO_TAG) or p.stem.split("_")[-1] in PHOTOS


def normalise(f: Path, out: Path, codec: str = "libx264") -> Path:
    """One photo or video as a 12 s clip at W x H, 30 fps (`codec` h264_nvenc on a GPU box). A photo drifts in slowly so speed and zoom show on it."""
    if not out.exists():
        cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        if f.suffix.lower() in (".jpg", ".jpeg", ".png"):
            src = ["-loop", "1", "-framerate", "30", "-i", str(f)]
            vf = f"scale={2 * W}:{2 * H}:force_original_aspect_ratio=increase,crop={2 * W}:{2 * H},zoompan=z='1+0.0006*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps=30,format=yuv420p"
        else:
            src = ["-stream_loop", "-1", "-i", str(f)]
            vf = f"{cover},fps=30,format=yuv420p"
        tmp = out.with_suffix(".part.mp4")  # a killed run leaves no half-written clip that `exists()` would trust
        subprocess.run(["ffmpeg", "-v", "error", "-y", *src, "-t", str(SOURCE_SECONDS), "-vf", vf, "-an", "-c:v", codec, str(tmp)], check=True, timeout=300)
        tmp.replace(out)
    return out


def sources(folder: Path, work: Path) -> list[Path]:
    """The folder's photos and videos as 12 s clips at W x H, 30 fps."""
    work.mkdir(parents=True, exist_ok=True)
    return [normalise(f, work / f"{folder.name}_{f.stem}.mp4") for f in sorted(folder.iterdir(), key=lambda p: int(p.stem))]


def box(x: float, y: float, w: float, h: float) -> ir.Box:
    return ir.Box(x=x, y=y, w=w, h=h)


def jitter(r: int) -> int:
    """0 to REELS - 1: the offset positions and angles take from the reel number. It changes across the reels of a round and across rounds, and stays
    inside what the first 20 reels used: positions written as `a + 9 * r` ran past frame 900 from reel 21 on (2026-11-27, 962 of 1,000 planned reels)."""
    rnd, r0 = divmod(r, REELS)
    return (r0 + rnd) % REELS


def move(s: ir.Slot, kind: str, r: int) -> None:
    """Set one motion field on a slot; the values change with the reel number so reels differ."""
    last, v = s.end - 1, jitter(r)
    if kind == "speed":
        s.speed = [(0.0, 1.0), (0.5, [1.5, 2.0, 0.5][r % 3])]
        s.speed_ramp = r % 2 == 1  # every other reel ramps smoothly, the rest step
    elif kind == "reverse":
        s.reverse = True
    elif kind == "freeze":
        s.freeze = [(10 + v, 40 + v)]
    elif kind == "camera":
        name = list(ZOOMS)[r % len(ZOOMS)]
        s.camera = ir.F[ir.CameraMove](value=name)
        s.camera_path = [ir.Key(frame=s.start, box=box(0, 0, 1, 1)), ir.Key(frame=last, box=box(*ZOOMS[name]))]
    elif kind == "rotation":
        s.camera_path = [ir.Key(frame=s.start, box=box(0, 0, 1, 1)), ir.Key(frame=last, box=box(0, 0, 1, 1), rotation=10 + 3 * v)]
    else:
        s.shake = {"amp": 0.01 + 0.005 * (r % 3), "hz": 3 + r % 4}


def transition_params(id_: str, n: int) -> dict:
    p = {k: opts[n % len(opts)] for k, (opts, owners) in convert.TRANSITION_CHOICES.items() if id_ in owners}
    if id_ in convert.TRANSITION_COLOUR:
        p["color"] = COLOURS[n % len(COLOURS)]
    return p


def grade_params() -> dict[str, dict]:
    """Color Grading row id -> the template settings that measure it (render_check's own cases)."""
    return {id_: cands[0][1] for id_, _, cands in rc.grade_tasks()}


def shown(ty: str) -> dict:
    """Settings that make the effect visible when its defaults draw nothing (render_check.SHOWN), and the key colours."""
    return dict(rc.SHOWN.get(ty) or rc.KEY_SHOWN.get(ty) or {})


@lru_cache(maxsize=1)
def drawing_settings() -> dict[str, set[str]]:
    """effect id -> its settings a `via: sweep` render showed drawing (a choice counts when any option did)."""
    out: dict[str, set[str]] = {}
    for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")):
        if r.get("via") == "sweep" and r["engine"] == "fc" and r["renders"] is True:
            eff, _, setting = r["id"].partition(".")
            out.setdefault(eff, set()).add(setting.split("=")[0])
    return out


def pick_settings(ty: str, rng: random.Random) -> dict:
    """1 to 3 of an effect's own settings at a value away from FilmCraft's default, inside its range, so the model learns that settings exist."""
    cat, flat, menu = convert.effect_catalogue().get(ty, {}), prompt_gen.flat(), prompt_gen.listed()
    names = [k for k, i in cat.items() if i["type"] in SETTING_KINDS and not k.endswith("_on") and f"{ty}.{k}" not in flat and f"{ty}.{k}" in menu]  # only what the vocabulary offers
    drew = drawing_settings().get(ty)  # C7: when a one-setting sweep measured this effect, deal only the settings it saw draw
    names = [k for k in names if k in drew] if drew else names
    out = {}
    for k in rng.sample(names, min(len(names), rng.randint(1, 3))):
        i = cat[k]
        d = prompt_gen.default(i["type"], i)
        if i["type"] in ("float", "angle"):
            lo, hi = i.get("min"), i.get("max")
            v = round(lo + (hi - lo) * rng.choice([0.25, 0.75]), 2) if lo is not None and hi is not None else (rng.choice([45.0, 135.0, 270.0]) if i["type"] == "angle" else None)
        elif i["type"] == "bool":
            v = not d
        elif i["type"] == "choice":
            opts = [o for n, o in enumerate(i.get("options", [])) if n != d]
            v = rng.choice(opts) if opts else None
        else:
            v = rng.choice(COLOURS)
        if v is not None:
            out[k] = v
    return out


def build(r: int, cap: dict[str, list[str]], media: list[Path]) -> ir.Template:
    """Reel r (0-based) as a template: its share of every capability field, dealt round-robin over the ten reels."""
    rnd, r0 = divmod(r, REELS)  # r0 deals the ids inside the round; r varies the values
    v = jitter(r)  # frame positions and angles move with v, never with r itself
    lengths = list(LENGTHS)
    if rnd:
        deal = random.Random(rnd)  # one shuffle per round, so the ten reels of a round still split the table between them
        cap = {f: deal.sample(ids, len(ids)) if f in SHUFFLED else ids for f, ids in cap.items()}
        random.Random(r).shuffle(lengths)
    cuts, at = [], 0
    for n in lengths:
        cuts.append((at, at + n))
        at += n
    slots = [ir.Slot(id=f"s{i + 1:02d}", start=a, end=b) for i, (a, b) in enumerate(cuts)]
    for i, kind in enumerate(MOVES):
        move(slots[1 + (i + r) % len(MOVES)], kind, r)  # a different slot takes each move in each reel
    layout = LAYOUTS[r % len(LAYOUTS)]  # slot 8 is the collage; slots 7 and 9 stay single (the converter hosts the join)
    slots[7].layout = ir.F[ir.Layout](value=layout)
    slots[7].layout_boxes = [box(*b) for b in BOXES[layout]]
    trans = []
    free = [i for i in range(len(slots) - 1) if i not in (5, 8)]  # shortcut: convert.to_project crashes on a transition between two singles when one is hosted on a collage's track (slots 7 and 9); keep those two cuts hard until it is fixed
    for i, s_ in enumerate(slots[:-1]):
        n = free.index(i) * REELS + r0 if i in free else len(cap["transition"])  # global deal: transition n goes to reel n % REELS; the rest are hard cuts
        id_ = cap["transition"][n] if n < len(cap["transition"]) else "cut"
        hard = id_ == "cut"
        trans.append(ir.Transition(after_slot=s_.id, type=id_, start=s_.end - (0 if hard else WINDOW),
                                   end=s_.end + (0 if hard else WINDOW), params={} if hard else transition_params(id_, i + r)))
    strength = set(cap["effect_strength"])
    rng = random.Random(r)
    share = cap["effect"][r0::REELS]
    grades: list[dict] = []  # Color Grading effects that carry this reel's settings; two settings of one choice (two looks) need two effects
    for i in cap["effect_param"][r0::REELS]:
        p = grade_params()[i]
        home = next((g for g in grades if not set(g) & set(p)), None)
        grades.append(dict(p)) if home is None else home.update(p)
    share = share[:max(0, FIT - len(grades))]  # an effect that would start after the last frame is in no picture: left out, not labelled (the grades keep their place)
    n_fx = len(share) + len(grades)
    step = min(170, max(EFFECT_GAP, (N - 60 - EFFECT_LEN) // max(1, n_fx - 1)))
    effects = []
    for k, id_ in enumerate(share + ["lumetri"] * len(grades)):
        a = 30 + k * step + (v * 7 if step == 170 else 0)
        params = grades[k - len(share)] if k >= len(share) else (shown(id_) or (pick_settings(id_, rng) if id_ in convert.effect_catalogue() and not id_.startswith("ec.") else {}))
        effects.append(ir.Effect(id=f"e{k + 1:02d}", type=id_, start=a, end=min(N, a + EFFECT_LEN), params=params,
                                 strength=[0.5, 0.7, 0.9][(k + r) % 3] if id_ in strength else 1.0))
    ins = [p for p in cap["text_preset"] if ec.presets()[p]["direction"] == "in"]
    outs = [p for p in cap["text_preset"] if ec.presets()[p]["direction"] == "out"]
    texts = []
    for k, p in enumerate(ins[r0::REELS]):
        a, o = min(12 + k * 290 + v * 3, N - TEXT_LEN), outs[(k * REELS + r0) % len(outs)]  # clamped: the late reels' last text would end past the reel
        y = [0.12, 0.45, 0.75][(k + r) % 3]
        texts.append(ir.TextEvent(id=f"t{k + 1:02d}", start=a, end=a + TEXT_LEN, text=WORDS[(k + r) % len(WORDS)],
                                  keys=[ir.Key(frame=a, box=box(0.08, y, 0.84, 0.14))], style=ir.TextStyle(size=0.07, shadow=True),
                                  anim_in=p, anim_out=o, anim_in_frames=12 if p == "fadeIn" else 0, anim_out_frames=12 if o == "fadeOut" else 0))
    for j, sid in enumerate(cap["text_style"][r0::REELS]):  # styled texts carry no EffectCraft preset: with one only fill, font and size are drawn
        a = 40 + 330 * j + 7 * v
        texts.append(ir.TextEvent(id=f"t{len(texts) + 1:02d}", start=a, end=a + TEXT_LEN, text=WORDS[(r + j) % len(WORDS)],
                                  keys=[ir.Key(frame=a, box=box(0.08, [0.3, 0.55][j % 2], 0.84, 0.14))],
                                  style=ir.TextStyle(size=0.07, **rc.TEXT_STYLE_VARIANTS[sid][0])))
    for s_ in slots:  # C8 H3: a held shot carries a title over exactly the held frames (freeze-frame with a title)
        for fa, fb in s_.freeze:
            a = s_.start + fa
            texts.append(ir.TextEvent(id=f"t{len(texts) + 1:02d}", start=a, end=s_.start + fb, text=WORDS[(r + len(texts)) % len(WORDS)], role="title",
                                      keys=[ir.Key(frame=a, box=box(0.08, 0.4, 0.84, 0.14))], style=ir.TextStyle(size=0.07)))
    kinds = cap["overlay"]
    a = 100 + 50 * (r % 15)  # wraps so the 60-frame overlay ends by frame 860, inside the 900-frame reel
    overlays = [ir.Overlay(id="o01", kind=kinds[r % len(kinds)], start=a, end=a + 60,
                           keys=[ir.Key(frame=a, box=box(0.1, 0.9 if kinds[r % len(kinds)] == "progress_bar" else 0.3, 0.8, 0.04 if kinds[r % len(kinds)] != "frame" else 0.4))])]
    for j, mode in enumerate(cap["blend"][r0::REELS]):  # a blend shows only over something: a flat shape over the shots, at 60 % (Dissolve does nothing at 100 %)
        a = 60 + 120 * j + 9 * v
        overlays.append(ir.Overlay(id=f"o{len(overlays) + 1:02d}", kind="shape", start=a, end=a + 60, blend=mode,
                                   keys=[ir.Key(frame=a, box=box(0.1, 0.55, 0.8, 0.2), opacity=rc.BLEND_OPACITY)]))
    for j, sid in enumerate(cap["shape_style"][r0::REELS]):  # a styled shape: its own look, at its own frames
        a = 250 + 110 * j + 9 * v
        overlays.append(ir.Overlay(id=f"o{len(overlays) + 1:02d}", kind="shape", start=a, end=a + 60, style=ir.ShapeStyle(**rc.SHAPE_STYLE_VARIANTS[sid][0]),
                                   keys=[ir.Key(frame=a, box=box(0.2, 0.62, 0.6, 0.2))]))
    for j, kind in enumerate(cap["key_ease"][r0::REELS]):  # a bar that slides and back, leaving its keys with this easing
        a = 450 + 100 * j + 9 * v
        overlays.append(ir.Overlay(id=f"o{len(overlays) + 1:02d}", kind="shape", start=a, end=a + 30,
                                   keys=[ir.Key(frame=a + f, box=box(x, 0.4, 0.3, 0.1), ease=kind) for f, x in ((0, 0.05), (15, 0.65), (30, 0.05))]))
    layers = [ir.Layer(id="l01", kind="shape_mask", start=600, end=660, bg=COLOURS[r % len(COLOURS)],
                       keys=[ir.Key(frame=600, box=box(0.1, 0.46, 0.8, 0.05), rotation=15.0 * (v + 1))])]
    for j, case in enumerate(c for c in cap["mask"][r0::REELS]):  # a mask case on a single-shot slot that carries no other move (slots 0, 9, 10); "on_layer" on the layer
        if case == "on_layer":
            layers[0].masks = [rc.ELLIPSE]
        elif case == "on_effect":
            effects[0].masks = [rc.ELLIPSE]
        else:
            slots[[0, 9, 10][j % 3]].masks.append(rc.MASK_VARIANTS[case][0])
    if r0 == 0 and cap.get("cutout"):  # one cutout per round: the subject of the last shot, boxed in the middle of the frame (Roto Brush runs at export)
        slots[-1].cutout = ir.Cutout(subject=ir.F[str](value="the subject"), box=box(0.25, 0.25, 0.5, 0.5))
    captions = [ir.CaptionTrack(id=f"c{j + 1:02d}", style=ir.CaptionStyle(**rc.CAPTION_VARIANTS[cid][0]),
                                captions=[ir.Caption(start=a, end=a + 60, text=WORDS[(r + j + k) % len(WORDS)]) for k, a in enumerate((150 + 20 * v, 480 + 20 * v))])
                for j, cid in enumerate(cap["caption"][r0::REELS])]  # subtitle lines burned in at export; one track per dealt style
    t = ir.Template(v=1, key=f"synth_{r + 1:02d}", n_frames=N, narrative={"source": {"width": W, "height": H}}, slots=slots,
                    transitions=trans, effects=effects, texts=texts, overlays=overlays, layers=layers, captions=captions)
    for s_, row in zip(slots, convert.assets(t)):  # the label says what the slot's first canvas is
        s_.media = ir.F[ir.Media](value="photo" if is_photo(media[row[0] % len(media)]) else "video")
    return t


def _mask_has(m: ir.Mask, v: ir.Mask) -> bool:
    """The mask shows what the variant `v` shows: its shape and mode, and the setting `v` changes from the plain ellipse."""
    plain = rc.ELLIPSE
    changed = {k for k in ("inverted", "feather", "expansion", "opacity") if getattr(v, k) != getattr(plain, k)}
    return m.shape == v.shape and m.mode == v.mode and all(getattr(m, k) == getattr(v, k) for k in changed)


def covers(t: ir.Template) -> set[tuple[str, str]]:
    """The capability.json (field, id) rows this template uses."""
    c = {("transition", x.type.value) for x in t.transitions if x.type.value != "cut"}
    c |= {("transition_param", f"{x.type.value}.{k}") for x in t.transitions for k in x.params}
    c |= {("effect", e.type.value) for e in t.effects} | {("effect_strength", e.type.value) for e in t.effects if e.strength != 1.0}
    for x in t.texts:
        c |= {("text_preset", v) for v in (x.anim_in.value, x.anim_out.value) if v != "none"}
    c |= {("overlay", o.kind.value) for o in t.overlays}
    c |= {("key", e.type.value) for e in t.effects if e.type.value in convert.CLIP_EFFECTS}
    grade = [e.params for e in t.effects if e.type.value == "lumetri"]
    c |= {("effect_param", i) for i, p in grade_params().items() if any(all(g.get(k) == v for k, v in p.items()) for g in grade)}
    c |= {("blend", h.blend) for h in (*t.overlays, *t.layers) if h.blend != "normal"}
    c |= {("caption", i) for tr in t.captions if tr.captions for i, (f, _) in rc.CAPTION_VARIANTS.items() if all(getattr(tr.style, k) == v for k, v in f.items())}
    c |= {("cutout", "roto")} if any(s.cutout for s in t.slots) else set()
    c |= {("key_ease", k.ease) for o in t.overlays for k in o.keys if k.ease}
    c |= {("shape_style", i) for o in t.overlays if o.style for i, (f, _) in rc.SHAPE_STYLE_VARIANTS.items() if all(getattr(o.style, k) == v for k, v in f.items())}
    masks = [(m, False) for s in t.slots for m in s.masks] + [(m, True) for L in t.layers for m in L.masks]
    for m, on_layer in masks:
        c |= {("mask", i) for i, (v, _) in rc.MASK_VARIANTS.items() if _mask_has(m, v)} | ({("mask", "on_layer")} if on_layer else set())
    if any(e.masks for e in t.effects):  # not inside the loop: a reel whose only mask is on its effect has no slot or layer mask to loop over
        c.add(("mask", "on_effect"))
    for x in t.texts:
        c |= {("text_style", i) for i, (f, _) in rc.TEXT_STYLE_VARIANTS.items() if all(getattr(x.style, k) == v for k, v in f.items())
              and x.anim_in.value == "none"}
    for s in t.slots:
        c |= set(convert.slot_fields(s)) - {("camera_label", "camera")}
        if any(k.rotation for k in s.camera_path):
            c.add(("rotation", "rotation"))
        if s.shake:
            c.add(("shake", "shake"))
    if any(k.rotation for L in t.layers for k in L.keys):
        c.add(("layer", "rotation"))
    return c


def missing(templates: list[ir.Template], cap: dict[str, list[str]]) -> list[tuple[str, str]]:
    """The capability ids these templates leave unused, SPREAD fields aside."""
    have = set().union(*(covers(t) for t in templates))
    return [(f, i) for f, ids in cap.items() if f not in SPREAD for i in ids if (f, i) not in have]


def shrink(mp4: Path) -> None:
    """FilmCraft's h264 export is fixed at about 20 Mbit/s (--quality changes nothing, measured 2026-11-23): 75 MB for 30 s.
    Re-encode on the GPU (h264_nvenc, cq 23: 6 MB for a 30 s reel, 2 s, measured 2026-11-23 on an RTX 2050); the frames and their count are unchanged."""
    tmp = mp4.with_suffix(".small.mp4")
    enc = (["-c:v", "libx264", "-crf", "23", "-preset", "veryfast"] if os.environ.get("PVE_ENCODER") == "libx264"  # a box whose ffmpeg has no NVENC
           else ["-c:v", "h264_nvenc", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-preset", "p5"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp4), *enc, "-pix_fmt", "yuv420p", "-an", str(tmp)], check=True, timeout=600)
    tmp.replace(mp4)


def render(r: int, cap: dict[str, list[str]], work: Path) -> dict:
    folder = MEDIA / str(r % REELS + 1)
    fills = sources(folder, work / "media")
    fills = fills[r % len(fills):] + fills[:r % len(fills)]  # rotate so reels open on different shots
    t = ir.expand(ir.compact(build(r, cap, fills)))  # what the model would be trained to emit: it must survive the round trip
    d = OUT / f"reel_{r + 1:02d}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "template.json").write_text(json.dumps(ir.compact(t), separators=(",", ":")), encoding="utf-8")
    gaps = export.export(t, d / "reel.mp4", fill=fills, effectcraft=work / "ec", work=work / f"slots_{r + 1:02d}")
    shrink(d / "reel.mp4")
    rec = {"reel_id": t.key, "source": "synthetic", "frames": t.n_frames, "gap_notes": gaps, "label": "template.json",
           "covers": sorted(f"{f}:{i}" for f, i in covers(t))}
    (d / "record.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["shrink"]:  # one pass over reels rendered before shrink existed
        for f in sorted(OUT.glob("reel_*/reel.mp4")):
            if f.stat().st_size > 20_000_000:
                shrink(f)
        return
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 2
    nums = [int(a) - 1 for i, a in enumerate(args) if a.isdigit() and (i == 0 or args[i - 1] != "-j")] or list(range(TOTAL))
    cap = capability()
    gone = []
    for rnd in range(TOTAL // REELS):  # each round must cover the whole table on its own
        gone += missing([build(r, cap, sources(MEDIA / str(r % REELS + 1), OUT / "_work" / "media")) for r in range(rnd * REELS, (rnd + 1) * REELS)], cap)  # also prepares the media
    if gone:
        raise SystemExit(f"the rounds leave {len(gone)} capability ids unused: {gone[:10]}")
    with ThreadPoolExecutor(jobs) as ex:
        for rec in ex.map(lambda r: render(r, cap, OUT / "_work"), nums):
            print(rec["reel_id"], f"{len(rec['covers'])} ids,", f"{len(rec['gap_notes'])} gap notes")


if __name__ == "__main__":
    main()
