"""A realistic reel sampler (T0b, docs/T0b-Data-Plan.md C1): uneven pacing, mostly hard cuts, blurred-background shots, short captions,
floating pictures with simple masks, and effects, at rates set from gold AGGREGATES only (never a gold template, text, colour list or
timing) and drawn wider than gold. synth_reels.build stays the coverage dealer.

    build_real(r, fills) -> ir.Template      # the same r and fills give the same reel; fills = N_FILLS clips, "..._photo" for stills
"""
import math
import random
from functools import lru_cache
from pathlib import Path

from app import convert, ec, ir
from tools import synth_reels as sr

W, H = sr.W, sr.H
N_FILLS = 64  # clips a reel draws from, asset n taking clip n modulo this: more repeats less, but every clip is probed at each render
PHOTO_SHARE = 0.30  # fills that are stills

LENGTH = (150, 900)  # frames, log-uniform (median about 370): gold runs 152 to 826
FAST_SHARE = 0.70  # reels cut quickly
FAST = (15, 3, 120)  # slot length: median, min, max
CALM = (45, 10, 240)
SLOT_SIGMA = 0.9  # log-normal spread of slot lengths: larger gives more very short and very long shots

TRANSITION_SHARE = 0.27  # boundaries tried as a transition; some are forced back to a cut (no room, converter limits), leaving about 75% cuts
TRANSITIONS = {"dip_to_black": 0.3, "glow": 0.2, "zoom_blur": 0.2, "radial_blur": 0.05, "dip_to_white": 0.05, "push": 0.05, "whip": 0.05}
TRANSITION_REST = 0.1  # spread over the converter's other transitions, so they stay known
WINDOW = (8, 4, 24)  # transition window: median, min, max
WINDOW_SIGMA = 0.5

BLUR_FILL = {True: 0.40, False: 0.186}  # chance of a blurred-background shot, by "is a photo": 25% of slots overall
BOXED = 0.03  # collage, pip and splits together
BOXED_LAYOUTS = ["collage", "pip", "split_h", "split_v"]

MOVES_SHARE = 0.40  # slots with a camera move
MOVES = {"zoom_in": 0.20, "zoom_out": 0.16, "other": 0.54, "tilt_up": 0.025, "tilt_down": 0.025, "pan_left": 0.025, "pan_right": 0.025}  # gold's kind mix (aggregate counts, session-4 score_model --by-id): T0b drew 30% each of the three, and its model never answered `other`
ZOOM = (1.1, 1.35)  # how far a zoom, tilt or pan goes in

SPEED_SHARE = 0.05  # slots with a speed change or reverse: T0b's 0.03 gave 0.044 a chunk against gold's 0.075
MAX_SOURCE = 330  # source frames a clip may use: the fills are 360 long

TEXTS_P = 0.159  # geometric number of texts a reel, median 3
MAX_TEXTS = 30
CAPTION_REELS = 0.20  # reels with word captions: one short text after another
CAPTION_EVERY = (6, 20)  # frames per caption word
TEXT_FRAMES = (40, 8, 300)  # on screen: median, min, max
TEXT_SIGMA = 0.6
FONTS = ["Inter", "Inter", "Inter", "Arial", "Calibri", "Impact"]
FILLS_TEXT = {"#FFFFFF": 0.55, "#FFD60A": 0.30, "#000000": 0.15}
TEXT_SIZE = (0.035, 0.07)  # glyph height as a share of the frame
PRESET_SHARE = 0.15  # texts with an EffectCraft entrance preset
WORDS = ("about across again alone always around beach begin better between bright bring broken calm carry change city close cloud coffee colour "
         "corner dance dream drive early easy empty enough evening every faster feel field final find first follow forever friend garden gentle "
         "golden good great green happy harbour here hold home hour inside island joy just keep kind last late laugh learn light little live look "
         "love made magic maybe mind minute moment morning mountain move music near never new night nothing ocean only open outside over paper path "
         "people place play pretty quiet rain read ready real rest right river road room run same save season see short simple slow small smile "
         "snow soft some song soon start stay still stone story street strong summer sun sweet take talk than thank then there thing think "
         "through time today together tonight touch town travel tree true try turn under until upon very view visit wait walk want warm watch "
         "water way week weekend well where while white whole why wide wild window winter wish with without wonder wood work world year yellow yet "
         "young your").split()

PICTURE_REELS = 0.90  # T0b's 0.5 and 0.29 gave 0.48 floating pictures a chunk against gold's 1.97; these two give about 1.7 (estimate, checked with data_stats)
PICTURES_P = 0.15  # geometric number of pictures in such a reel, from 1, median 5
MAX_PICTURES = 35
PICTURE_FRAMES = (40, 8, 300)
PICTURE_SIGMA = 0.7
MASK_SHARE = 0.35
MASK_SHAPES = {"circle": 0.4, "rounded_rect": 0.4, "band": 0.1, "linear": 0.1}
INVERTED_SHARE = 0.15
MOVING_SHARE = 0.45

EFFECT_REELS = 0.40
EFFECT_COUNT = (1, 4)
EFFECTS = ["black_white", "proc_amp", "vignette", "gaussian_blur", "brightness_contrast", "horizontal_flip", "vertical_flip", "rgb_split", "light_leaks"]
EFFECT_REST = 0.1  # spread over the converter's other native effects. ec.* filters and generators are left out: each needs its own EffectCraft pass
KEYING = {"ultra_key", "color_key", "luma_key"}  # instructions about the user's shot, not looks
FLASH, LONG = (1, 10), (60, 330)  # effect lengths: half are flashes, half long
EFFECTS_AT_ONCE = 3


def pick(rng: random.Random, weights: dict):
    return rng.choices(list(weights), list(weights.values()))[0]


def lognormal(rng: random.Random, spec: tuple[int, int, int], sigma: float) -> int:
    median, lo, hi = spec
    return max(lo, min(hi, round(rng.lognormvariate(math.log(median), sigma))))


def geometric(rng: random.Random, p: float) -> int:
    """0, 1, 2, ... with P(k) = p (1 - p)^k."""
    return int(math.log(1 - rng.random()) / math.log(1 - p))


@lru_cache(maxsize=1)
def drawable() -> dict[str, list[str]]:
    return sr.capability()


def spread(weights: dict[str, float], rest: float, others: list[str]) -> dict[str, float]:
    return weights | {i: rest / len(others) for i in others if i not in weights} if others else dict(weights)


@lru_cache(maxsize=1)
def transition_weights() -> dict[str, float]:
    return spread(TRANSITIONS, TRANSITION_REST, [i for i in drawable()["transition"] if i not in TRANSITIONS])


@lru_cache(maxsize=1)
def effect_weights() -> dict[str, float]:
    others = [i for i in drawable()["effect"] if i not in EFFECTS and i not in KEYING and not i.startswith("ec.")]
    return spread({i: (1 - EFFECT_REST) / len(EFFECTS) for i in EFFECTS}, EFFECT_REST, others)


def effect_settings(ty: str, rng: random.Random) -> dict:
    """Settings that make an effect visible where its defaults draw little."""
    own = {"proc_amp": lambda: {"saturation": rng.choice([0.0, 40.0, 160.0, 190.0])},
           "brightness_contrast": lambda: {"brightness": rng.choice([-35.0, -20.0, 20.0, 35.0])},
           "vignette": lambda: {"amount": -float(rng.randint(40, 90)), "midpoint": 90.0},
           "gaussian_blur": lambda: {"blurriness": float(rng.randint(10, 40))}}
    return own[ty]() if ty in own else sr.shown(ty)


def lengths(rng: random.Random, n: int) -> list[int]:
    """Slot lengths that sum to n; a left-over too short to be a shot joins the one before."""
    spec = FAST if rng.random() < FAST_SHARE else CALM
    out: list[int] = []
    while sum(out) < n:
        out.append(lognormal(rng, spec, SLOT_SIGMA))
    out[-1] -= sum(out) - n
    if len(out) > 1 and out[-1] < spec[1]:
        last = out.pop()  # not out[-2] += out.pop(): that stores one place too early
        out[-1] += last
    return out


def view(z: float, cx: float, cy: float) -> ir.Box:
    """The region of the shot a camera at zoom z centred on (cx, cy) shows, kept inside the shot."""
    side = 1 / z
    clamp = lambda v: min(max(v, side / 2), 1 - side / 2)  # noqa: E731
    return ir.Box(x=round(clamp(cx) - side / 2, 4), y=round(clamp(cy) - side / 2, 4), w=round(side, 4), h=round(side, 4))


def camera(rng: random.Random, a: int, b: int, name: str | None = None) -> tuple[str, list[ir.Key]]:
    """(label, keys) of one camera move over the frames [a, b), in VN's sense of the labels. `name` forces the kind (tools/synth_pairs.py)."""
    name, z = name or pick(rng, MOVES), rng.uniform(*ZOOM)
    edge, last = (1 - 1 / z) / 2, b - 1
    two = lambda v0, v1: [ir.Key(frame=a, box=view(*v0)), ir.Key(frame=last, box=view(*v1))]  # noqa: E731
    full = (1.0, 0.5, 0.5)
    if name == "zoom_in":
        return name, two(full, (z, 0.5, 0.5))
    if name == "zoom_out":
        return name, two((z, 0.5, 0.5), full)
    if name != "other":
        dx, dy = {"pan_left": (1, 0), "pan_right": (-1, 0), "tilt_down": (0, -1), "tilt_up": (0, 1)}[name]
        return name, two((z, 0.5 + dx * edge, 0.5 + dy * edge), (z, 0.5 - dx * edge, 0.5 - dy * edge))
    kind = rng.choice(["push", "drift", "punch", "wiggle"])
    off = lambda: 0.5 + rng.uniform(-edge, edge)  # noqa: E731
    if kind == "push":  # a slow push toward an off-centre point
        return name, two(full, (z, off(), off()))
    if kind == "drift":
        return name, two((z, off(), off()), (z, off(), off()))
    if kind == "punch" and b - a > 8:  # a quick zoom that then holds
        at = a + rng.randint(2, 6)
        return name, [ir.Key(frame=a, box=view(*full)), ir.Key(frame=at, box=view(z, 0.5, 0.5)), ir.Key(frame=last, box=view(z, 0.5, 0.5))]
    frames = sorted({a, last, *(rng.randrange(a, b) for _ in range(rng.randint(3, 6)))})
    return name, [ir.Key(frame=f, box=view(z, off(), off())) for f in frames]


def slot_move(rng: random.Random, s: ir.Slot) -> None:
    """A speed change or reverse, a camera move, both or neither; on the box's tile when the shot sits in a box."""
    tile = s.tiles[0] if s.tiles else None
    target = tile or s
    if rng.random() < SPEED_SHARE:
        factor = rng.choice([0.5, 1.5, 2.0, None])
        if factor is None or (factor > 1 and (s.end - s.start) * factor > MAX_SOURCE):
            target.reverse = True
        else:
            target.speed = [(0.0, 1.0), (0.5, factor)]
    if s.end - s.start >= 3 and rng.random() < MOVES_SHARE:
        name, keys = camera(rng, s.start, s.end)
        target.camera, target.camera_path = (name if tile else ir.F[ir.CameraMove](value=name)), keys


def layout(rng: random.Random, s: ir.Slot, photo: bool, kind: str | None = None) -> None:
    """`kind` forces blur_fill or a boxed layout (tools/synth_pairs.py); the roll is still drawn, so a default call's stream is unchanged."""
    roll = rng.random()
    if kind == "blur_fill" or (kind is None and roll < BLUR_FILL[photo]):
        w, h = rng.uniform(0.8, 1.0), rng.uniform(0.35, 0.75)
        boxes, kind = [ir.Box(x=round((1 - w) / 2, 4), y=round((1 - h) / 2, 4), w=round(w, 4), h=round(h, 4))], "blur_fill"
    elif kind in BOXED_LAYOUTS or (kind is None and roll < BLUR_FILL[photo] + BOXED):
        kind = kind or rng.choice(BOXED_LAYOUTS)
        boxes = [sr.box(*b) for b in sr.BOXES[kind]]
    else:
        return
    s.layout, s.layout_boxes = ir.F[ir.Layout](value=kind), boxes
    s.tiles = [ir.Tile(box=j) for j in range(len(boxes))]


def slots_for(rng: random.Random, n: int, fills: list[Path]) -> list[ir.Slot]:
    out, at, asset = [], 0, 0
    for i, d in enumerate(lengths(rng, n)):
        s = ir.Slot(id=f"s{i + 1:02d}", start=at, end=at + d)
        photo = sr.is_photo(fills[asset % len(fills)])  # convert.assets numbers one asset a box, in order
        layout(rng, s, photo)
        if len(s.layout_boxes) > 1 and any(sr.is_photo(fills[(asset + j) % len(fills)]) != photo for j in range(len(s.layout_boxes))):
            photo = False  # a mixed collage counts as video
        s.media = ir.F[ir.Media](value="photo" if photo else "video")
        slot_move(rng, s)
        asset += max(1, len(s.layout_boxes))
        at += d
        out.append(s)
    return out


def transitions_for(rng: random.Random, slots: list[ir.Slot]) -> list[ir.Transition]:
    """One entry per boundary. A window never passes the middle of either shot, so two never overlap. The converter hosts a single
    shot next to a boxed one on a box track and cannot then join it to another single shot, or to two different top boxes."""
    types, windows = ["cut"] * (len(slots) - 1), [0] * (len(slots) - 1)
    for i, (a, b) in enumerate(zip(slots, slots[1:])):
        if rng.random() >= TRANSITION_SHARE:
            continue
        w = min(lognormal(rng, WINDOW, WINDOW_SIGMA), a.end - a.start, b.end - b.start)
        if w >= WINDOW[1]:
            types[i], windows[i] = pick(rng, transition_weights()), w
    boxed = [bool(s.layout_boxes) for s in slots]
    host: dict[int, int] = {}  # single slot -> the top box it is hosted on
    for i, t in enumerate(types):
        if t != "cut" and boxed[i] != boxed[i + 1]:
            single, coll = (i + 1, i) if boxed[i] else (i, i + 1)
            if host.setdefault(single, len(slots[coll].layout_boxes) - 1) != len(slots[coll].layout_boxes) - 1:
                types[i] = "cut"
    for i, t in enumerate(types):
        if t != "cut" and not boxed[i] and not boxed[i + 1] and (i in host or i + 1 in host):
            types[i] = "cut"
    out = []
    for i, (a, t) in enumerate(zip(slots, types)):
        start = a.end - windows[i] // 2 if t != "cut" else a.end
        out.append(ir.Transition(after_slot=a.id, type=t, start=start, end=start + (windows[i] if t != "cut" else 0),
                                 params={} if t == "cut" else sr.transition_params(t, rng.randrange(1000))))
    return out


def words(rng: random.Random, most: int = 3) -> str:
    text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, most)))
    return pick(rng, {text: 0.5, text.upper(): 0.3, text.capitalize(): 0.2})


def text_event(rng: random.Random, i: int, a: int, b: int, text: str, size: float, y: float, anim: str | None = None) -> ir.TextEvent:
    """`anim` forces an entrance preset, or "none" for plain (tools/synth_pairs.py); None leaves it to PRESET_SHARE as before."""
    fill, font = pick(rng, FILLS_TEXT), rng.choice(FONTS)
    frames = 0
    if anim is None:
        anim = "none"
        if rng.random() < PRESET_SHARE:
            presets = [p for p in drawable()["text_preset"] if ec.presets()[p]["direction"] == "in"]
            anim = rng.choice(presets)
    if anim != "none":
        frames = min(12, b - a) if anim == "fadeIn" else ec.shown_frames(anim, b - a)
    style = ir.TextStyle(size=round(size, 4), fill=fill, font=font, outline=None)
    if anim == "none":  # a preset draws fill, font and size only
        if fill == "#000000":
            style.outline, style.outline_w = "#FFFFFF", 0.004
        elif rng.random() < 0.4:
            style.outline, style.outline_w = "#000000", 0.004
        style.shadow = rng.random() < 0.3
    w = min(0.96, len(text) * size * 0.55 * H / W)
    x = 0.5 - w / 2 if rng.random() < 0.8 else rng.uniform(0.02, max(0.02, 0.98 - w))
    box = ir.Box(x=round(x, 4), y=round(y, 4), w=round(w, 4), h=round(size * 1.2, 4))
    return ir.TextEvent(id=f"t{i:02d}", start=a, end=b, text=text, keys=[ir.Key(frame=a, box=box)], style=style,
                        anim_in=anim, anim_in_frames=frames)


def texts_for(rng: random.Random, n: int) -> list[ir.TextEvent]:
    if rng.random() < CAPTION_REELS:  # word captions: same look and place, one after another
        a, out = rng.randrange(0, n // 3), []
        size, y = rng.uniform(*TEXT_SIZE), rng.uniform(0.4, 0.75)
        stop = rng.randint(min(n, a + 60), n)
        while a < stop - CAPTION_EVERY[0] and len(out) < MAX_TEXTS:
            b = min(stop, a + rng.randint(*CAPTION_EVERY))
            out.append(text_event(rng, len(out) + 1, a, b, words(rng, 2), size, y))
            a = b
        return out
    spans = []
    for _ in range(min(MAX_TEXTS, geometric(rng, TEXTS_P))):
        d = min(lognormal(rng, TEXT_FRAMES, TEXT_SIGMA), n)
        a = rng.randrange(0, n - d + 1)
        spans.append((a, a + d))
    out = []
    for a, b in sorted(spans):
        y = rng.uniform(0.40, 0.55) if rng.random() < 0.7 else rng.uniform(0.05, 0.88)
        out.append(text_event(rng, len(out) + 1, a, b, words(rng), rng.uniform(*TEXT_SIZE), y))
    return out


def mask_for(rng: random.Random, box: ir.Box, shape: str | None = None) -> ir.Mask:
    """A simple mask sitting on a picture's box. `shape` forces it (tools/synth_pairs.py)."""
    shape = shape or pick(rng, MASK_SHAPES)
    center = (round(box.x + box.w / 2, 4), round(box.y + box.h / 2, 4))
    m = ir.Mask(shape=shape, center=center, size=(1.0, 0.0), inverted=rng.random() < INVERTED_SHARE)
    if shape == "circle":
        d = min(box.w * W, box.h * H) * rng.uniform(0.6, 1.0)
        m.size = (round(d / W, 4), round(d / H, 4))
    elif shape == "rounded_rect":
        m.size = (round(box.w * rng.uniform(0.7, 1.0), 4), round(box.h * rng.uniform(0.7, 1.0), 4))
        m.radius = round(rng.uniform(0.0, 0.3), 4)
    elif shape == "band":
        m.size = (1.0, round(box.h * rng.uniform(0.35, 0.75), 4))
        m.rotation = float(rng.choice([0, 0, 0, 90, -30, 30]))
        m.inverted = False
    else:
        m.size = (1.0, 0.0)
        m.rotation = float(rng.choice([0, 90, 180, 270]))
    return m


def picture(rng: random.Random, i: int, n: int, media: str) -> ir.Overlay:
    d = min(lognormal(rng, PICTURE_FRAMES, PICTURE_SIGMA), n, MAX_SOURCE)
    a = rng.randrange(0, n - d + 1)
    w, h = rng.uniform(0.3, 1.0), rng.uniform(0.2, 0.8)
    box = ir.Box(x=round(rng.uniform(-0.05, 1.05 - w), 4), y=round(rng.uniform(-0.05, 1.05 - h), 4), w=round(w, 4), h=round(h, 4))
    keys = [ir.Key(frame=a, box=box)]
    if rng.random() < MOVING_SHARE:  # slides in from a side, and perhaps drifts and leaves
        dx, dy = rng.choice([(-1, 0), (1, 0), (0, -1), (0, 1)])
        off = box.model_copy(update={"x": round(box.x + dx * (box.w + 0.2), 4), "y": round(box.y + dy * (box.h + 0.2), 4)})
        near = box.model_copy(update={"x": round(box.x + rng.uniform(-0.08, 0.08), 4), "y": round(box.y + rng.uniform(-0.08, 0.08), 4)})
        count = rng.randint(2, min(5, d))
        arrive = min(d - 1, rng.randint(3, 12))
        shape = {2: [(0, off), (arrive, box)], 3: [(0, off), (arrive, box), (d - 1, near)],
                 4: [(0, off), (arrive, box), (d - 1 - min(arrive, (d - 1) // 3), box), (d - 1, off)],
                 5: [(0, off), (arrive, box), (d // 2, near), (d - 1 - min(arrive, (d - 1) // 3), box), (d - 1, off)]}[count]
        last = -1
        keys = []
        for f, b in shape:
            if f > last:
                keys.append(ir.Key(frame=a + f, box=b))
                last = f
    masks = []
    if rng.random() < MASK_SHARE:
        m = mask_for(rng, box)
        if len(keys) > 1:  # the mask rides on the picture
            at = lambda k: (round(m.center[0] + k.box.x - box.x, 4), round(m.center[1] + k.box.y - box.y, 4))  # noqa: E731
            m.keys = [(k.frame, at(k), m.size, m.rotation) for k in keys]
            m.center = m.keys[0][1]
        masks = [m]
    return ir.Overlay(id=f"o{i:02d}", kind="picture", media=media, start=a, end=a + d, keys=keys, masks=masks)


def pictures_for(rng: random.Random, n: int, slots: list[ir.Slot], fills: list[Path]) -> list[ir.Overlay]:
    if rng.random() >= PICTURE_REELS:
        return []
    first = sum(max(1, len(s.layout_boxes)) for s in slots)  # their fill clips follow the slot assets (convert.media_overlays)
    count = min(MAX_PICTURES, 1 + geometric(rng, PICTURES_P))
    return [picture(rng, i + 1, n, "photo" if sr.is_photo(fills[(first + i) % len(fills)]) else "video") for i in range(count)]


def effects_for(rng: random.Random, n: int) -> list[ir.Effect]:
    if rng.random() >= EFFECT_REELS:
        return []
    out: list[ir.Effect] = []
    for _ in range(rng.randint(*EFFECT_COUNT)):
        d = min(n, rng.randint(*(FLASH if rng.random() < 0.5 else LONG)))
        a = rng.randrange(0, n - d + 1)
        ty = pick(rng, effect_weights())
        if any(sum(e.start <= f < e.end for e in out) >= EFFECTS_AT_ONCE for f in range(a, a + d)) or any(
                e.type.value == ty and e.start < a + d and a < e.end for e in out):  # two of one kind stacked look like one
            continue
        out.append(ir.Effect(id="e00", type=ty, start=a, end=a + d, params=effect_settings(ty, rng)))
    out.sort(key=lambda e: e.start)
    for i, e in enumerate(out):
        e.id = f"e{i + 1:02d}"
    return out


def build_real(r: int, fills: list[Path]) -> ir.Template:
    """Reel r: everything drawn from random.Random(r), so the same number and fills give the same reel."""
    rng = random.Random(r)
    n = round(math.exp(rng.uniform(math.log(LENGTH[0]), math.log(LENGTH[1]))))
    slots = slots_for(rng, n, fills)
    return ir.Template(v=1, key=f"real_{r + 1}", n_frames=n, slots=slots, transitions=transitions_for(rng, slots),
                       effects=effects_for(rng, n), texts=texts_for(rng, n), overlays=pictures_for(rng, n, slots, fills),
                       narrative={"source": {"width": W, "height": H}})
