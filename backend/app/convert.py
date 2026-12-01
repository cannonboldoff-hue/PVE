"""The shared core: ir.Template -> FilmCraft project (.fcproj), a loss report and the rendered label.

    project, report = to_project(template)             # the .fcproj dict and what it could not draw
    label = rendered_label(template, report)           # the template minus everything the report lists

Pipeline A (training data), B (a user's reel) and the round-trip check all call this, so nothing else turns a
template into pixels. FilmCraft refuses .mogrt / .aep by design, so it only ever sees the template, which is the
same for every app reader. Sequence layout (bottom first):
  V1     one colour-matte placeholder per slot (a seeded colour per asset): drop footage over it
  V2..   layers with a flat colour (solids) as colour mattes
  then   one graphic clip per text event (FilmCraft text layer, position and opacity keyed from the box path)
  top    preview.mp4, switched off: turn it on to compare with the original
A part is drawn only when the converter has a writer for it (WRITERS) and the converter rows of docs/capability.json (`via`
"converter"; the "raw" rows are what the engines draw that nothing here writes yet) have not measured it as not rendering. Every other part stays a sequence marker, so nothing is hidden, and a row in the report. Written as the
schema-1 project shape (FilmCraft migrates it on open; filmcraft/docs/project-files.md)."""
import colorsys
import hashlib
import json
import math
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import get_args

from app import ec, ir

TICKS = 254_016_000_000
FPS = ir.FPS
PNG_MAGIC = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A])
STICKER_DIR = Path(__file__).resolve().parents[1] / "assets" / "stickers"  # C8: the bundled sticker and emoji pictures, one PNG with alpha per id
CAPABILITY = Path(__file__).resolve().parents[2] / "docs" / "capability.json"
ALIGN = {"left": 0, "center": 1, "right": 2}  # filmcraft_project::graphic::ALIGN_OPTS
SAT, VAL = 0.65, 0.9  # asset colours: saturated enough to be far from a neighbour, not so bright they hide a white text
GOLDEN = 0.6180339887498949  # hue step between assets: neighbours are 0.38 of the wheel apart, no repeat for a long run
TRANSITIONS = [i for i in get_args(ir.TransitionType) if i not in ("cut", "other")]
# The mask parts the converter writes, as capability.json rows (field "mask"): a shape, a mode, and the four settings.
TEXT_STYLE_CASES = ["outline", "box", "gradient", "gradient_angle", "shadow", "shadow_color", "shadow_distance", "shadow_blur", "caps_all", "caps_small",
                    "tracking", "leading", "underline", "outline2", "box_opacity", "box_size", "box_radius", "shadow_opacity", "baseline_shift", "italic",
                    "vertical", "bold"]  # the text style parts the converter writes, as capability.json rows (field "text_style")
SHAPE_STYLE_CASES = ["form=ellipse", "form=polygon", "sides", "fill", "gradient", "gradient_angle", "stroke", "shadow", "shadow_color", "shadow_distance"]
CAPTION_CASES = ["caption_track", "caption_box", "caption_outline", "caption_anchor", "caption_align"]  # the caption parts the converter writes, as rows (field "caption")
FONT_CASES = ["JetBrains Mono", "Noto Serif", "Arial", "Impact", "Calibri"]  # fonts that draw other than FilmCraft's fallback (Inter); the first two are bundled, the rest are Windows system fonts
KNOWN_FONTS = {"Inter", *FONT_CASES}  # Inter is FilmCraft's fallback; any other family may not resolve headless (measured: system fonts are not all found), so it is reported
SLOW_MOTION = {"blend": "frameBlending", "flow": "opticalFlow"}  # ir.Slot.slow_motion -> FilmCraft's time_interpolation (this enum serialises in camelCase)
MASK_CASES = ["shape=ellipse", "shape=rect", "shape=polygon", *(f"mode={m}" for m in get_args(ir.MaskMode)), "inverted", "feather", "expansion", "opacity",
              "on_layer", "on_effect"]
# (field, id) pairs the converter writes natively. Text fades are keyed in text_effect; the rest grow phase by phase.
EFFECTS = [i for i in get_args(ir.EffectType) if i != "other" and not i.startswith("ec.")]
# Effect ids added by C4, after the D1 sampler was written. The sampler deals one effect per 170 frames of a 900-frame reel, so it
# cannot take them all; tools/synth_reels.py leaves these out until D1 widens it. Each C4 step adds its ids here.
PROMOTED: set[str] = {"lumetri", "levels", "proc_amp", "gamma_correction", "asc_cdl", "channel_mix", "color_replace", "extract", "sharpen",
                      "unsharp_mask", "compound_blur", "color_emboss", "four_color_gradient", "gradient", "lens_flare", "lighting_effects",
                      "rounded_crop", "basic_3d", "ultra_key", "color_key", "transform", "luma_key", "simple_text", "reduce_interlace_flicker", "alpha_adjust", "grow", "shrink", "move", "spacer", "cineon_converter", "clone", "stroke", *ec.GENERATORS[3:], "offset", "track_matte", "corner_pin", "drop_shadow", "long_shadow", "video_limiter"}  # the EffectCraft generators after the first three
# C8/C9: transitions added after D1 was written. A reel has 8 free slot boundaries, so a round of ten reels can deal 80 transitions and the table has more:
# tools/synth_reels.py leaves these out until D1 widens it (the same arrangement as PROMOTED for effects).
PROMOTED_TRANSITIONS = ("text_animator", "typewriter", "morph_cut", "motion_camera", "motion_tween", "shape_dissolve", "shape_flow")
WRITERS: set[tuple[str, str]] = ({("text_preset", "fadeIn"), ("text_preset", "fadeOut")} | {("transition", i) for i in TRANSITIONS}
                                 | {("effect", i) for i in EFFECTS} | {(f, f) for f in ("speed", "reverse", "freeze", "camera")} | {("tiles", "layout_boxes")}
                                 | {("overlay", k) for k in ("shape", "frame", "progress_bar")}
                                 | {("blend", m) for m in get_args(ir.BlendMode) if m != "normal"} | {("mask", k) for k in MASK_CASES}
                                 | {("text_style", k) for k in TEXT_STYLE_CASES} | {("shape_style", k) for k in SHAPE_STYLE_CASES} | {("slow_motion", k) for k in SLOW_MOTION} | {("caption", k) for k in CAPTION_CASES} | {("fit", "fit")} | {("font", f) for f in FONT_CASES} | {("lut", "cube")} | {("cutout", "roto")} | {("text_behavior", b_) for b_ in get_args(ir.TextBehavior) if b_ != "none"} | {("key_ease", k) for k in get_args(ir.Interp)})
# Transition parameters (filmcraft/crates/project/src/vtransition.rs): the choice lists and who has which parameter.
DIR_OPTS = ["From North", "From East", "From South", "From West"]
AXIS_OPTS = ["Horizontal", "Vertical"]
CORNER_OPTS = ["Top Left", "Top Right", "Bottom Right", "Bottom Left"]
TRANSITION_CHOICES = {
    "direction": (DIR_OPTS, {"block_motion", "flip_motion", "fold_motion", "pull_motion", "spring_motion", "travel_motion",
                             "roll_3d", "film_roll", "push", "roll", "slide", "stretch", "whip", "spin_3d", "spinback_3d",
                             "mirror_transition", "wave", "panel_wipe", "stretch_wipe"}),
    "orientation": (AXIS_OPTS, {"split", "louver", "barn_doors"}),
    "corner": (CORNER_OPTS, {"page_peel", "radial_wipe", "inset"}),
}
TRANSITION_COLOUR = {"dip_to_color", "flare", "flash", "light_leak", "light_sweep", "phosphor", "stripe", "neon_wipe"}
LOSS_NO_ROOM = "no room: empty window or no neighbouring slot"
LOSS_NO_PARAM = "this transition has no such parameter, or the value is not one of its options"
LOSS_CLAMPED = "window clamped to the two neighbouring slots"
LOSS_EFFECT_WINDOW = "empty window, or the window is outside the reel"
LOSS_EFFECT_CLAMPED = "window clamped to the reel"
LOSS_NO_EFFECT_PARAM = "this effect has no such parameter, or the value is not usable"
LOSS_PARAM_FLAT = "this setting is measured to draw nothing (docs/capability.json), so it is not written"
LOSS_FONT = "a font outside the measured list: FilmCraft may fall back to Inter"
DIPS = {"dip_to_black": "#000000", "dip_to_white": "#FFFFFF"}  # drawn as a full-frame matte when a collage is on either side
RAMP_STEP = 3  # frames per constant piece of a smooth speed ramp: smaller follows the curve more closely, but every piece is a clip in the project
LOSS_BAD_SPEED = "speed factors must be positive and positions 0..1"
LOSS_BAD_FREEZE = "freeze range outside the slot"
LOSS_LABEL_ONLY = "a camera label with no path or shake to draw"
LOSS_TILE_ROTATION = "a camera rotation inside a collage box: a source crop cannot follow a rotated view"
LOSS_SLOT_LEVEL = "motion set on a collage slot, not on its tiles"
LOSS_MIXED = "a single shot between two collages whose top boxes differ: only the first of its transitions is drawn"
# blur_fill background: the gaussian_blur radius when the reader gives none. shortcut: VN's own radius (60) is passed through
# as-is although its unit is unknown; compare a render with a real blur_fill frame to calibrate it.
BLUR_FILL = 40.0
FULL = ir.Box(x=0, y=0, w=1, h=1)
LOSS_BOXES_SINGLE = "boxes on a single layout"
LOSS_NO_BOXES = "a collage layout with no boxes"
KEYED_FADES = {("in", "fadeIn"), ("out", "fadeOut")}  # the text animations text_effect draws itself
LOSS_NO_EC = "needs EffectCraft, which is not available here"
LOSS_EC_FAILED = "EffectCraft could not render it"
LOSS_PRESET_PATH = "a text animation preset on text that also moves along a path"
LOSS_PRESET_SIDE = "the preset is not an in (or out) animation"
LOSS_PRESET_TIMING = "the preset runs for its own length, not the template's frame count"
LOSS_NO_ASSET = "a sticker or emoji that names no picture (asset is empty)"
LOSS_BAD_ASSET = "a sticker or emoji whose asset is not one of the bundled pictures (backend/assets/stickers)"
LOSS_NO_OVERLAY_KEYS = "an overlay with no box keys"
LOSS_FILTER = "a filter: it needs the shot under it, so it is drawn when the project is exported (app/export.py), not in the editable project"
LOSS_BAD_BOX = "a box is empty or outside the frame"
LOSS_BAD_TILES = "the tiles do not match the boxes one to one"
# What `strength` (0..1) moves, per effect: (param id, value at strength 0, value at strength 1). Strength 1 is the value
# measured to draw in docs/capability.json (the default where it does something, else a visible one). Effects missing
# here (black_white, color_pass, mirror, the flips, brush_strokes: no setting leaves the picture alone) have nothing to scale and ignore strength.
EFFECT_PRIMARY: dict[str, list[tuple[str, float, float]]] = {
    "rgb_split": [("amount", 0.0, 10.0)], "light_leaks": [("intensity", 0.0, 70.0)], "edge_glow": [("intensity", 0.0, 150.0)],
    "echo_glow": [("intensity", 0.0, 100.0)], "wonder_glow": [("intensity", 0.0, 100.0)], "glint": [("intensity", 0.0, 100.0)],
    "volumetric_rays": [("intensity", 0.0, 100.0)], "gaussian_blur": [("blurriness", 0.0, 40.0)],
    "directional_blur": [("length", 0.0, 20.0)], "bokeh_blur": [("amount", 0.0, 10.0)], "focus_blur": [("amount", 0.0, 20.0)],
    "channel_blur": [("red", 0.0, 60.0), ("green", 0.0, 60.0), ("blue", 0.0, 60.0)], "vignette": [("amount", 0.0, -50.0)],
    "tint": [("amount", 0.0, 100.0)], "invert": [("blend", 100.0, 0.0)], "brightness_contrast": [("brightness", 0.0, 50.0)],
    "lens_distortion": [("curvature", 0.0, 80.0)], "magnify": [("magnification", 100.0, 200.0)],
    "spherize": [("radius", 0.0, 120.0)], "twirl": [("angle", 0.0, 50.0)], "wave_warp": [("height", 0.0, 10.0)],
    "turbulent_displace": [("amount", 0.0, 50.0)], "strobe": [("blend", 100.0, 0.0)],
    "mosaic": [("horizontal", 1000.0, 10.0), ("vertical", 1000.0, 10.0)], "posterize": [("levels", 255.0, 3.0)],
    "find_edges": [("blend", 100.0, 0.0)], "roughen_edges": [("border", 0.0, 8.0)],
    "noise": [("amount", 0.0, 60.0)], "posterize_time": [("rate", 30.0, 12.0)],
    "camera_shake": [("amount", 0.0, 20.0), ("rotation", 0.0, 1.0), ("zoom", 0.0, 5.0)], "wiggle": [("amount", 0.0, 20.0)],
    "spin": [("amount", 0.0, 360.0)], "rotate_3d": [("rot_y", 0.0, 45.0)],
}
# Effects that need the clip's own time (hold frames, spin over the clip): an adjustment layer composites one instant and
# draws nothing for them, so they go on the slot clips, which are cut at the effect's edges.
CLIP_EFFECTS = {"posterize_time", "spin", "ultra_key", "color_key"}  # the keys read the shot's own pixels: an adjustment layer would key the composite
INTRINSIC = 3  # every clip starts with motion, opacity and time_remap (Builder.motion); other effects follow them
EFFECT_COLOUR = {"strobe": "color", "vignette": "color", "color_pass": "color", "edge_glow": "color", "glint": "color",
                 "volumetric_rays": "color", "light_leaks": "c1"}  # the parameter a template's "color" sets
LOSS_NO_WRITER = "no writer: marker only"
LOSS_NOT_RENDERING = "does not render"


def tk(frame: int | float) -> int:
    return int(round(frame * TICKS / FPS))


def P(kind: str, v) -> dict:
    return {"value": {kind: v}}


def rgba(hexc: str | None, a: float = 1.0) -> list[float]:
    h = (hexc or "#FFFFFF").lstrip("#")
    try:
        return [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)] + [a]
    except ValueError:
        return [1.0, 1.0, 1.0, a]


@lru_cache(maxsize=1)
def capability() -> dict[tuple[str, str], dict]:
    """The converter rows of docs/capability.json by (field, id); empty when the table is missing (then nothing counts as
    measured). A raw row (measured on an edited project, not through this converter) is left out: it says nothing about a writer.
    A row with no `via` (an older file) is a converter row."""
    try:
        rows = json.loads(CAPABILITY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {(r["field"], r["id"]): r for r in rows if r.get("via", "converter") == "converter"}


def drawn(field: str, id_: str) -> bool:
    """True when the converter writes it and the measure has not found that it does not render (null = not measured)."""
    row = capability().get((field, id_))
    return (field, id_) in WRITERS and (row is None or row["renders"] is not False)


def why(field: str, id_: str) -> str:
    return LOSS_NOT_RENDERING if (field, id_) in WRITERS else LOSS_NO_WRITER


def asset_colour(key: str, n: int) -> tuple[float, float, float]:
    """Colour of asset n of template `key`: same input, same colour, on every run and machine."""
    h0 = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) / 16 ** 8
    return colorsys.hsv_to_rgb((h0 + n * GOLDEN) % 1.0, SAT, VAL)


def assets(t: ir.Template) -> list[list[int]]:
    """Asset number per slot and box. A tile that continues keeps the asset of the same box in the slot before."""
    out: list[list[int]] = []
    n = 0
    for s in t.slots:
        prev = out[-1] if out else []
        row = []
        tiles = tiles_of(s) if s.layout.value != "single" and s.layout_boxes else []
        for j in range(max(1, len(tiles))):
            if j < len(tiles) and tiles[j].continues and j < len(prev):
                row.append(prev[j])
            else:
                row.append(n)
                n += 1
        out.append(row)
    return out


def slot_fields(s: ir.Slot) -> list[tuple[str, str]]:
    """The slot fields that differ from the default, as capability.json (field, id) rows."""
    f = []
    if s.layout_boxes or s.tiles or s.layout.value != "single":
        f.append(("tiles", "layout_boxes"))
    if [tuple(x) for x in s.speed] != [(0.0, 1.0)]:
        f.append(("speed", "speed"))
    if s.reverse:
        f.append(("reverse", "reverse"))
    if s.freeze:
        f.append(("freeze", "freeze"))
    if s.camera_path or s.shake or s.shake_windows:
        f.append(("camera", "camera"))
    elif s.camera.value != "static":
        f.append(("camera_label", "camera"))
    return f


def tiles_problem(s: ir.Slot) -> str | None:
    """Why a slot's boxes cannot be drawn as a collage (it is then drawn as a single shot), or None."""
    if s.layout.value == "single":
        return LOSS_BOXES_SINGLE
    if not s.layout_boxes:
        return LOSS_NO_BOXES
    if any(not (b.w > 0 and b.h > 0 and b.x >= 0 and b.y >= 0 and b.x + b.w <= 1.0001 and b.y + b.h <= 1.0001) for b in s.layout_boxes):
        return LOSS_BAD_BOX
    if s.tiles and sorted(x.box for x in s.tiles) != list(range(len(s.layout_boxes))):
        return LOSS_BAD_TILES
    return None


def tiles_of(s: ir.Slot) -> list[ir.Tile]:
    """One tile per box, in box order; a slot with boxes and no tiles gets plain ones."""
    return sorted(s.tiles, key=lambda x: x.box) if s.tiles else [ir.Tile(box=j) for j in range(len(s.layout_boxes))]


def tile_slot(s: ir.Slot, tile: ir.Tile) -> ir.Slot:
    """A tile as a slot of its own, so the slot helpers (pieces, problems) serve it too."""
    return ir.Slot(id=f"{s.id}:{tile.box}", start=s.start, end=s.end, speed=tile.speed, freeze=tile.freeze, reverse=tile.reverse,
                   camera=tile.camera, camera_path=tile.camera_path, shake_windows=tile.shake_windows)


def slot_problem(s: ir.Slot, field: str) -> str | None:
    """Why a slot field cannot be drawn although the converter has a writer for it."""
    n = s.end - s.start
    if field == "speed" and any(f <= 0 or not 0 <= p <= 1 for p, f in s.speed):
        return LOSS_BAD_SPEED
    if field == "freeze" and any(a < 0 or b <= a or b > n for a, b in s.freeze):
        return LOSS_BAD_FREEZE
    return None


def ramp_factor(at: list[tuple[int, float]], x: float) -> float:
    """The speed factor at frame x when it changes linearly between the points `at` (frame, factor), and holds the end values outside them."""
    if x <= at[0][0]:
        return at[0][1]
    for (a0, f0), (a1, f1) in zip(at, at[1:]):
        if a0 <= x < a1:
            return f0 + (f1 - f0) * (x - a0) / (a1 - a0)
    return at[-1][1]


def slot_pieces(s: ir.Slot, base: int, use: set[str], splits: tuple[int, ...] = ()) -> tuple[list[dict], float]:
    """Cut a slot into constant-speed pieces. Each piece is {a, b (frames from the slot start), speed, src (source frame
    it starts at), reverse, hold (the source frame it holds, or None)}. The source cursor starts at `base` (frames kept
    before the cut for a transition), moves `speed` source frames per frame and stands still during a freeze. A reversed
    slot plays the same source span backwards: every piece's range is mirrored about it. `splits` are extra cut points
    (frames from the slot start) that change nothing but where a clip ends. Returns the pieces and the end of the
    source span."""
    n = s.end - s.start
    at = [(round(p * n), f) for p, f in sorted(s.speed)] if "speed" in use else [(0, 1.0)]
    if at[0][0] > 0:
        at.insert(0, (0, 1.0))
    frozen = [(max(0, a), min(n, b)) for a, b in s.freeze] if "freeze" in use else []
    marks = {0, n} | {a for a, _ in at if 0 < a < n} | {x for ab in frozen for x in ab} | {x for x in splits if 0 < x < n}
    ramp = s.speed_ramp and "speed" in use
    if ramp:  # a smooth ramp: extra cuts every RAMP_STEP frames between two speed points
        for (a0, _), (a1, _) in zip(at, at[1:]):
            marks |= {x for x in range(a0 + RAMP_STEP, min(a1, n), RAMP_STEP) if 0 < x < n}
    pieces, cur = [], float(base)
    xs = sorted(marks)
    for a, b in zip(xs, xs[1:]):
        if any(fa <= a < fb for fa, fb in frozen):
            pieces.append({"a": a, "b": b, "speed": 1.0, "src": cur, "reverse": False, "hold": cur})
        else:
            f = ramp_factor(at, (a + b) / 2) if ramp else [f for fa, f in at if fa <= a][-1]
            pieces.append({"a": a, "b": b, "speed": f, "src": cur, "reverse": False, "hold": None})
            cur += (b - a) * f
    if "reverse" in use:
        for pc in pieces:
            if pc["hold"] is None:
                pc["src"], pc["reverse"] = base + cur - (pc["src"] + (pc["b"] - pc["a"]) * pc["speed"]), True
            else:
                pc["src"] = pc["hold"] = base + cur - 1 - pc["hold"]
    return pieces, cur


def shake_at(s: ir.Slot, frame: int) -> tuple[float, float] | None:
    """(amp, hz) of the shake active at an absolute frame, or None. Windows limit it when the slot has any."""
    rel = frame - s.start
    if s.shake_windows:
        return next(((w.amp, w.hz) for w in s.shake_windows if w.start <= rel < w.end), None)
    amp, hz = (s.shake or {}).get("amp"), (s.shake or {}).get("hz")
    return (float(amp), float(hz)) if isinstance(amp, (int, float)) and isinstance(hz, (int, float)) and amp > 0 and hz > 0 else None


def shake_offset(key: str, s: ir.Slot, frame: int, w: int) -> tuple[float, float]:
    """Pixels of shake at a frame: two sines of the given rate with seeded phases, so the same slot shakes the same way
    on every run. amp is the std as a share of the width, hence the sqrt(2) between std and peak."""
    a = shake_at(s, frame)
    if not a:
        return 0.0, 0.0
    d = hashlib.sha256(f"{key}:{s.id}".encode("utf-8")).hexdigest()
    ph = [int(d[i:i + 8], 16) / 16 ** 8 * math.tau for i in (0, 8)]
    peak, t = a[0] * w * math.sqrt(2), (frame - s.start) / FPS
    return peak * math.sin(math.tau * a[1] * t + ph[0]), peak * math.sin(math.tau * a[1] * 1.31 * t + ph[1])


def view_at(s: ir.Slot, frame: int) -> tuple[float, float, float, float]:
    """(zoom, centre x, centre y, rotation) of the camera path at an absolute frame, linear between keys."""
    ks = sorted(s.camera_path, key=lambda k: k.frame)
    if not ks:
        return 1.0, 0.5, 0.5, 0.0

    def v(k: ir.Key) -> tuple[float, float, float, float]:
        return 1 / max(k.box.w, 0.05), k.box.x + k.box.w / 2, k.box.y + k.box.h / 2, k.rotation
    if frame <= ks[0].frame:
        return v(ks[0])
    for k0, k1 in zip(ks, ks[1:]):
        if frame <= k1.frame:
            u = (frame - k0.frame) / max(1, k1.frame - k0.frame)
            return tuple(a + u * (b - a) for a, b in zip(v(k0), v(k1)))  # type: ignore[return-value]
    return v(ks[-1])


def camera_keys(t: ir.Template, s: ir.Slot, w: int, h: int, a: int, b: int) -> dict:
    """Keyed scale / position / rotation for the motion effect of the piece covering absolute frames [a, b): the camera
    path puts the visible source region on the frame (zoom z, region centre c: scale 100 z, position moved by (0.5 - c) z
    of the frame), and shake is added on top at every frame it is active. Times are frames from the piece start."""
    frames = {a, b - 1} | {k.frame for k in s.camera_path if a <= k.frame < b} | {f for f in range(a, b) if shake_at(s, f)}
    ks: dict[str, list] = {"scale": [], "position": [], "rotation": []}
    for f in sorted(frames):
        z, cx, cy, rot = view_at(s, f)
        dx, dy = shake_offset(t.key, s, f, w)
        pos = {"x": w / 2 + (0.5 - cx) * w * z + dx, "y": h / 2 + (0.5 - cy) * h * z + dy}
        for name, kind, val in (("scale", "Float", 100 * z), ("position", "Vec2", pos), ("rotation", "Float", rot)):
            ks[name].append({"time": tk(f - a), "value": {kind: val}, "interp": "Linear"})
    return ks


def source_time_keys(c: dict) -> None:
    """FilmCraft reads a clip effect's keyframe times against the source, not the clip's start (measured 2026-11-29 with a
    keyed scale on clips with a source_in and a speed of 2). Turn times counted from the clip start into source times.
    shortcut: a reversed or held clip is left as written, its time base is not measured."""
    if c.get("reverse") or "frame_hold" in c:
        return
    for fx in c["effects"]:
        for p in fx.get("params", {}).values():
            for k in p.get("keyframes") or []:
                k["time"] = c["source_in"] + round(k["time"] * c["speed"])


def grow(c: dict, before: int, after: int) -> None:
    """Lengthen a clip by `before` frames at its start and `after` frames at its end, playing the same source: the start moves
    back and the source position with it. A clip that plays backwards or holds a frame is left as it is (it would start or
    stop one frame later than the transition, which is what it did before)."""
    if c.get("reverse") or "frame_hold" in c:
        return
    back = round(tk(before) * c["speed"])
    if before > 0 and c["source_in"] >= back:
        c["start"], c["duration"], c["source_in"] = c["start"] - tk(before), c["duration"] + tk(before), c["source_in"] - back
    if after > 0:
        c["duration"] += tk(after)


def crop_effect(left: float, top: float, right: float, bottom: float, keyed: dict[str, list[tuple[int, float]]] | None = None) -> dict:
    """FilmCraft's `crop` effect: percent of the source cut from each edge. `keyed` gives {edge: [(frame from the clip start,
    percent)]} for the edges that move. It runs on the source before the clip's motion places it (measured, docs/capability.json:
    crop / order), and what it cuts away is transparent (crop / lower_track)."""
    p = {k: P("Float", round(v, 4)) for k, v in (("left", left), ("top", top), ("right", right), ("bottom", bottom))}
    p |= {"zoom": P("Bool", False), "feather": P("Float", 0.0)}
    for edge, ks in (keyed or {}).items():
        p[edge] = {"value": {"Float": round(ks[0][1], 4)}, "keyframes": [{"time": tk(f), "value": {"Float": round(v, 4)}, "interp": "Linear"} for f, v in ks]}
    return {"effect": "crop", "enabled": True, "params": p}


def box_view(sw: float, sh: float, box: ir.Box, w: int, h: int, zoom: float = 1.0, cx: float = 0.5, cy: float = 0.5,
             shake: tuple[float, float] = (0.0, 0.0)) -> dict:
    """A source of sw x sh pixels placed on a collage box of a w x h frame so that it covers the box. The shot is scaled
    evenly until it fills the box (never squeezed) and the part that sticks out is cropped. At rest the visible window is
    the box size divided by that scale, centred on the source. A camera then zooms the window (`zoom` >= 1) about (cx, cy),
    shares of the resting window, and the window is kept inside the source. `shake` is a shift of the picture in frame
    pixels: it moves the window past the source edge when it has to, so the box edges stay put and an edge of the box may
    show a gap. Returns {scale: percent, x, y: the motion position in frame pixels, crop: (left, top, right, bottom)
    percent of the source}. Motion scales about the source centre, so the position puts the window's centre on the box
    centre."""
    bw, bh = box.w * w, box.h * h
    s0 = max(bw / sw, bh / sh)
    s = s0 * max(zoom, 1.0)
    rest_w, rest_h, ww, wh = bw / s0, bh / s0, bw / s, bh / s
    left = min(max((sw - rest_w) / 2 + cx * rest_w - ww / 2, 0.0), max(sw - ww, 0.0)) - shake[0] / s
    top = min(max((sh - rest_h) / 2 + cy * rest_h - wh / 2, 0.0), max(sh - wh, 0.0)) - shake[1] / s
    crop = tuple(max(0.0, v) for v in (left / sw * 100, top / sh * 100, (sw - left - ww) / sw * 100, (sh - top - wh) / sh * 100))
    return {"scale": s * 100, "crop": crop,
            "x": (box.x + box.w / 2) * w - (left + ww / 2 - sw / 2) * s, "y": (box.y + box.h / 2) * h - (top + wh / 2 - sh / 2) * s}


CROP_EDGES = ("left", "top", "right", "bottom")


def keyed(kind: str, ks: list[tuple[int, object]]) -> dict:
    """A FilmCraft parameter animated with linear keys: [(frame from the clip start, value)]."""
    return {"value": {kind: ks[0][1]}, "keyframes": [{"time": tk(f), "value": {kind: v}, "interp": "Linear"} for f, v in ks]}


def box_keys(t: ir.Template, s: ir.Slot, sw: float, sh: float, box: ir.Box, w: int, h: int, a: int, b: int) -> dict[str, list[tuple[int, object]]]:
    """Keys for the piece of a tile covering absolute frames [a, b): {param: [(frame from the piece start, value)]} for
    scale, position and the four crop edges, from the tile's camera path and shake. The window's size is not linear in the
    zoom, so every frame is keyed when the view moves; a still tile keys its two ends. Rotation is not drawn (a source crop
    cannot follow a rotated view)."""
    moving = len({(k.box.x, k.box.y, k.box.w, k.box.h) for k in s.camera_path}) > 1 or any(shake_at(s, f) for f in range(a, b))
    frames = range(a, b) if moving else sorted({a, b - 1} | {k.frame for k in s.camera_path if a <= k.frame < b})
    out: dict[str, list[tuple[int, object]]] = {k: [] for k in ("scale", "position", *CROP_EDGES)}
    for f in frames:
        z, cx, cy, _ = view_at(s, f)
        v = box_view(sw, sh, box, w, h, z, cx, cy, shake_offset(t.key, s, f, w))
        out["scale"].append((f - a, round(v["scale"], 4)))
        out["position"].append((f - a, {"x": v["x"], "y": v["y"]}))
        for edge, pct in zip(CROP_EDGES, v["crop"]):
            out[edge].append((f - a, pct))
    return out


# A parameter group that is off until its switch is on: writing any parameter whose id starts with one of these turns the switch on
# (a template that says hsl_hue_shift means it to show). The Color Grading groups other than HSL are on by default.
LUT_PARAMS = ("input_lut", "look_lut")  # Color Grading's two LUT settings (text parameters)
EFFECT_SWITCHES: dict[str, dict[str, tuple[str, ...]]] = {"lumetri": {"hsl_on": ("hsl_",)}}


@lru_cache(maxsize=1)
def effect_catalogue() -> dict[str, dict[str, dict]]:
    """FilmCraft's own settings per video effect, {effect id: {setting id: {type, min, max, default, options}}}, from the `via: spec`
    rows of docs/capability.json (written by tools/engine_inventory.py --write-params; row id "<effect>.<setting>", the setting in
    `spec`). Empty when the table is missing: then only the settings with their own handling (strength, amount, colour) are written."""
    try:
        rows = json.loads(CAPABILITY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r.get("via") == "spec" and r.get("engine", "fc") == "fc":  # the ec rows are ec.catalogue()'s
            out.setdefault(r["id"].split(".", 1)[0], {})[r["spec"]["id"]] = r["spec"]
    return out


def share(v, lo: float = 0.0, hi: float = 1.0) -> float | None:
    """A number clamped to lo..hi, or None for anything that is not one."""
    return max(lo, min(hi, float(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def coerce(info: dict, value, w: int = 0, h: int = 0) -> dict | None:
    """A template value as the FilmCraft parameter `info` describes it, or None when it does not fit: a number is clamped to the
    parameter's range, a choice is an option name or its index, a colour is "#RRGGBB", a point is [x, y] as shares of the frame
    (w and h are the frame in pixels; no frame, no point), a wheel is [x, y] in -1..1, a curve is [[x, y], ...] in 0..1.
    Text (a LUT path) has no template form, so it is None."""
    kind = info.get("type")
    if kind == "point" and w and h and isinstance(value, (list, tuple)) and len(value) == 2:
        x, y = share(value[0], -1.0, 2.0), share(value[1], -1.0, 2.0)  # a little outside the frame is allowed (a centre, a start point)
        return P("Vec2", {"x": x * w, "y": y * h}) if x is not None and y is not None else None
    if kind == "wheel" and isinstance(value, (list, tuple)) and len(value) == 2:
        x, y = share(value[0], -1.0, 1.0), share(value[1], -1.0, 1.0)
        return P("Vec2", {"x": x, "y": y}) if x is not None and y is not None else None
    if kind == "curve" and isinstance(value, (list, tuple)) and value and all(isinstance(q, (list, tuple)) and len(q) == 2 for q in value):
        pts = [(share(q[0]), share(q[1])) for q in value]
        return P("Curve", [[x, y] for x, y in sorted(pts)]) if all(x is not None and y is not None for x, y in pts) else None
    if kind in ("float", "angle") and isinstance(value, (int, float)) and not isinstance(value, bool):
        lo, hi = info.get("min"), info.get("max")
        v = float(value)
        v = max(lo, v) if lo is not None else v
        return P("Float", min(hi, v) if hi is not None else v)
    if kind == "bool" and isinstance(value, bool):
        return P("Bool", value)
    if kind == "choice":
        opts = info.get("options", [])
        if isinstance(value, str) and value in opts:
            return P("Choice", opts.index(value))
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(opts):
            return P("Choice", value)
    if kind == "color" and is_hex(value):
        return P("Color", rgba(value))
    return None


def flat_param(ty: str, k: str) -> bool:
    """True when a converter row measured this setting and found it draws nothing (hdr_* needs an HDR sequence, hsl_hue and hsl_denoise show no change)."""
    return (capability().get(("effect_param", f"{ty}.{k}")) or {}).get("renders") is False


def effect_params(e: ir.Effect, w: int, h: int) -> tuple[dict, list[str]]:
    """FilmCraft params of an effect: strength moves the primary parameters between their two ends, "amount" replaces the
    strength-1 end of the first one, "color" sets the colour parameter, and any other key that is one of the effect's own
    parameters (effect_catalogue) is written as given, coerced to its type and range, over what strength set. Anything
    else the template gives is dropped."""
    ty, s = e.type.value, min(1.0, max(0.0, e.strength))
    prim = EFFECT_PRIMARY.get(ty, [])
    params: dict = {}
    dropped: list[str] = []
    amount = e.params.get("amount")
    for j, (pid, lo, hi) in enumerate(prim):
        if j == 0 and isinstance(amount, (int, float)) and not isinstance(amount, bool):
            hi = float(amount)
        params[pid] = P("Float", lo + s * (hi - lo))
    if ty == "spherize":
        params["center"] = P("Vec2", {"x": w / 2, "y": h / 2})  # an automatic centre is not drawn at all sizes
    for k, v in e.params.items():
        if k == "amount" and prim:
            continue
        if k == "color" and ty in EFFECT_COLOUR and is_hex(v):
            params[EFFECT_COLOUR[ty]] = P("Color", rgba(v))
        elif flat_param(ty, k):
            dropped.append(k)
        elif (val := coerce(effect_catalogue().get(ty, {}).get(k, {}), v, w, h)) is not None:
            params[k] = val
        else:
            dropped.append(k)
    for switch, prefixes in EFFECT_SWITCHES.get(ty, {}).items():
        if switch not in params and any(k.startswith(prefixes) for k in params):
            params[switch] = P("Bool", True)
    return params, dropped


def effect_window(t: ir.Template, e: ir.Effect) -> tuple[int, int] | None:
    start, end = max(0, e.start), min(t.n_frames, e.end)
    return (start, end) if end > start else None


def window(t: ir.Template, tr: ir.Transition) -> tuple[int, int] | None:
    """The transition's window clamped to its two neighbouring slots, or None when there is no room for one."""
    ids = [s.id for s in t.slots]
    if tr.after_slot not in ids or ids.index(tr.after_slot) + 1 >= len(ids):
        return None
    i = ids.index(tr.after_slot)
    start, end = max(tr.start, t.slots[i].start), min(tr.end, t.slots[i + 1].end)
    return (start, end) if end > start else None


def is_hex(v) -> bool:
    return isinstance(v, str) and len(v) == 7 and v[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in v[1:])


def transition_effect(tr: ir.Transition) -> tuple[dict, list[str]]:
    """The FilmCraft effect instance of a transition and the template params it has no place for."""
    params: dict = {}
    dropped: list[str] = []
    for k, v in tr.params.items():
        opts, owners = TRANSITION_CHOICES.get(k, ([], set()))
        if tr.type.value in owners and isinstance(v, str) and v in opts:
            params[k] = P("Choice", opts.index(v))
        elif k == "color" and tr.type.value in TRANSITION_COLOUR and is_hex(v):
            params[k] = P("Color", rgba(v))
        elif k != "match_cut":  # match_cut says how the shots line up; nothing to draw
            dropped.append(k)
    return {"effect": tr.type.value, "enabled": True, "params": params}, dropped


def layer_kind(L: ir.Layer) -> str | None:
    """How a layer is drawn: a full-frame colour matte, a rectangle on its box, or not at all."""
    if not L.keys:
        return None
    k = L.keys[1] if len(L.keys) == 3 else L.keys[0]  # [first, rest pose, last] from the readers
    raw = L.kind.raw if isinstance(L.kind.raw, dict) else {}
    if L.bg and k.box.w >= 0.98 and k.box.h >= 0.98:
        return "matte"
    return "rect" if L.bg or raw.get("stroke") else None


class Builder:
    def __init__(self, name: str, w: int, h: int):
        self.w, self.h, self.next = w, h, 2
        self.items: dict[str, dict] = {}
        self.bin_children: list = []
        self.video_tracks: list[dict] = []
        self.caption_tracks: list[dict] = []
        self.luts: list[dict] = []
        self.markers: list[dict] = []
        self.name = name

    def id(self) -> int:
        self.next += 1
        return self.next

    def video_info(self, name: str, kind: str, dur: int, w: int, h: int) -> dict:
        return {"name": name, "kind": kind, "duration": dur,
                "video": {"width": w, "height": h, "frame_rate": {"num": FPS, "den": 1}, "par": [1, 1], "codec": "", "pixel_format": "RGBA 8-bit",
                          "color": {"matrix": "Bt709", "transfer": "Srgb", "primaries": "Bt709", "range": "Full"}, "has_alpha": False, "bitrate": None},
                "audio": None, "container": "", "start_timecode": None, "file_size": None}

    def media_item(self, name: str, media: dict, info: dict) -> int:
        i = self.id()
        self.items[str(i)] = {"id": i, "name": name, "label": "Iris", "kind": {"Media": {
            "media": media, "info": info, "interpret": {"frame_rate": None, "par": None, "ignore_alpha": False, "invert_alpha": False},
            "mark_in": None, "mark_out": None, "markers": [], "offline": False, "proxy": None}}}
        self.bin_children.append({"Item": i})
        return i

    def matte(self, name: str, color: list[float], dur: int) -> int:
        return self.media_item(name, {"Generator": {"ColorMatte": {"color": color}}}, self.video_info(name, "Synthetic", dur, self.w, self.h))

    def adjustment(self, dur: int) -> int:
        """An adjustment layer: its effects apply to the tracks below it, only where its clip is."""
        i = self.id()
        self.items[str(i)] = {"id": i, "name": "Adjustment", "label": "Iris", "kind": {"AdjustmentLayer": {
            "width": self.w, "height": self.h, "rate": {"num": FPS, "den": 1}, "duration": dur}}}
        self.bin_children.append({"Item": i})
        return i

    def graphic(self) -> int:
        i = self.id()
        self.items[str(i)] = {"id": i, "name": "Graphic", "label": "Mango", "kind": {"Graphic": {"width": self.w, "height": self.h, "rate": {"num": FPS, "den": 1}}}}
        return i

    def motion(self) -> list[dict]:
        return [{"effect": "motion", "enabled": True, "params": {
                    "anchor": P("Vec2", {"x": self.w / 2, "y": self.h / 2}), "anti_flicker": P("Float", 0.0),
                    "position": P("Vec2", {"x": self.w / 2, "y": self.h / 2}), "rotation": P("Float", 0.0), "scale": P("Float", 100.0),
                    "scale_width": P("Float", 100.0), "uniform_scale": P("Bool", True)}},
                {"effect": "opacity", "enabled": True, "params": {"blend": P("Choice", 0), "opacity": P("Float", 100.0)}},
                {"effect": "time_remap", "enabled": True, "params": {"speed": P("Float", 100.0)}}]

    def clip(self, item: int, name: str, start: int, end: int, effects: list | None = None, enabled: bool = True) -> dict:
        return {"id": self.id(), "item": item, "name": name, "label": "Iris", "start": tk(start), "duration": tk(end) - tk(start),
                "source_in": 0, "speed": 1.0, "enabled": enabled, "effects": self.motion() + (effects or [])}

    def track(self, name: str, clips: list[dict], enabled: bool = True) -> None:
        self.video_tracks.append({"id": self.id(), "kind": "Video", "name": name, "items": sorted(clips, key=lambda c: c["start"]),
                                  "transitions": [], "locked": False, "sync_lock": True, "enabled": enabled, "muted": False,
                                  "solo": False, "channels": "Stereo", "volume_db": 0.0, "pan": 0.0})

    def lut(self, path) -> str | None:
        """Embed a .cube or .3dl file (at most 8 MiB, as FilmCraft takes it) as a project LUT and return its id, or None when it is no such file."""
        p = Path(path) if isinstance(path, str) else None
        if p is None or p.suffix.lower() not in (".cube", ".3dl") or not p.is_file() or p.stat().st_size > 8 << 20:
            return None
        for x in self.luts:
            if x["source_path"] == str(p):
                return x["id"]
        self.luts.append({"id": f"lut{len(self.luts) + 1}", "name": p.stem, "source_path": str(p), "format": p.suffix.lower()[1:],
                          "text": p.read_text(encoding="utf-8", errors="replace")})
        return self.luts[-1]["id"]

    def caption_track(self, tr: ir.CaptionTrack, n: int) -> list[str]:
        """A FilmCraft caption track from the template's. Captions are sorted and made not to overlap (FilmCraft rejects overlaps) and are
        clamped to the reel; returns what was dropped, one reason each."""
        s, dropped, caps, at = tr.style, [], [], 0
        for c in sorted(tr.captions, key=lambda c: c.start):
            a, z = max(c.start, at, 0), min(c.end, n)
            if not c.text.strip() or z <= a:
                dropped.append(c.text[:30] or "(empty)")
                continue
            caps.append({"id": self.id(), "start": tk(a), "duration": tk(z) - tk(a), "text": c.text})
            at = z
        style = {"font": s.font, "size": round(s.size * 1080, 2), "color": [round(v * 255) for v in rgba(s.fill)[:3]] + [255],
                 "background": bool(s.box), "background_color": [round(v * 255) for v in rgba(s.box)[:3]] + [round(s.box_opacity * 255)],
                 "align": s.align.capitalize(), "anchor": s.anchor.capitalize(), "margin": s.margin,
                 "outline": round(s.outline_w * 1080, 2) if s.outline else 0.0, "outline_color": [round(v * 255) for v in rgba(s.outline)[:3]] + [255]}
        self.caption_tracks.append({"id": self.id(), "name": tr.id, "format": "Subtitle", "language": "en", "style": style, "enabled": True,
                                    "locked": False, "sync_lock": True, "captions": caps, "vtt_blocks": []})
        return dropped

    def marker(self, frame: int, end: int, name: str, comment: str) -> None:
        self.markers.append({"id": 800000 + len(self.markers), "start": tk(frame), "duration": max(0, tk(end) - tk(frame)),
                             "name": name[:60], "comment": comment[:2000], "kind": "Comment", "color": "Green"})

    def project(self, dur: int) -> dict:
        seq = self.id()
        self.items[str(seq)] = {"id": seq, "name": self.name, "label": "Forest", "kind": {"Sequence": {
            "settings": {"width": self.w, "height": self.h, "frame_rate": {"num": FPS, "den": 1}, "par": [1, 1], "sample_rate": 48000,
                         "drop_frame": False, "preset": f"{self.w}x{self.h} {FPS}p", "audio_master": "Stereo", "preview_codec": "ProRes 422",
                         "max_bit_depth": False, "max_render_quality": False, "working_space": "Rec. 709"},
            "video_tracks": self.video_tracks, "audio_tracks": [], "caption_tracks": self.caption_tracks, "markers": sorted(self.markers, key=lambda m: m["start"]),
            "mark_in": None, "mark_out": None, "work_area": None, "start_timecode": 0}}}
        return {"name": self.name, "settings": {"renderer": "FilmCraft GPU Acceleration (wgpu)", "video_display": "Timecode",
                                                "audio_display_samples": True, "default_still_duration": 1270080000000,
                                                "default_transition_duration_frames": 24, "default_audio_transition_duration": TICKS},
                "root": {"id": 0, "name": self.name, "children": [{"Bin": {"id": 1, "name": "Placeholders and media", "children": self.bin_children}},
                                                                  {"Item": seq}]},
                "items": self.items, "luts": self.luts, "next_id": self.id() + 1, "version": 1}


KAPPA = 0.5522847498307934  # tangent length of a cubic Bezier quarter circle, as filmcraft_project::mask::KAPPA
MASK_MODES = {m: m.capitalize() for m in get_args(ir.MaskMode)}  # FilmCraft's own spelling: "add" -> "Add"
BLEND_INDEX = {m: i for i, m in enumerate(get_args(ir.BlendMode))}  # the list position is FilmCraft's Choice index (tests check it)
LOSS_CUTOUT_NO_CLIP = "a cutout: it needs the user's shot, so it is drawn when the project is exported (app/export.py), not in the editable project"
LOSS_CUTOUT_FAILED = "a cutout that Roto Brush could not make (EffectCraft missing, no background to tell the subject from, or a failed run)"
LOSS_CAPTION = "a caption with no words or no frames inside the reel"
LOSS_BAD_MASK = "a mask with no box (ellipse, rect) or fewer than three points (polygon)"
LOSS_MASK_COLLAGE = "a mask on a collage slot: only a single-shot slot is masked"


LINE_REACH = 4.0  # a linear or band mask runs this many frame sides each way, so it crosses the frame at any angle
CIRCLE_POINTS = 24  # corners of a parametric circle: more is rounder, but every moving key carries them all
CORNER_POINTS = 5  # corners per rounded corner, the same trade-off
PARAMETRIC = ("circle", "rounded_rect", "band", "linear")


def mask_polygon(m: ir.Mask, frame: int | None, w: int, h: int) -> list[tuple[float, float]] | None:
    """A mask's corners in shares of a w x h frame at `frame` (None: its resting state), or None when it has no usable shape.
    The count of corners depends only on the shape, so the keys of one mask can be interpolated."""
    moving = bool(m.keys) and frame is not None
    if m.shape == "polygon":
        pts = ir.mask_at(m.keys, frame)[0] if moving and len(m.keys[0]) == 2 else m.points
        return [(x, y) for x, y in pts] if len(pts) >= 3 else None
    center, size, rotation = m.center, m.size, m.rotation
    if m.shape in ("ellipse", "rect"):
        b = m.box
        center, size = ((b.x + b.w / 2, b.y + b.h / 2), (b.w, b.h)) if b and b.w > 0 and b.h > 0 else (None, None)
    elif moving and len(m.keys[0]) == 4:
        center, size, rotation = ir.mask_at(m.keys, frame)
    if center is None or (size is None and m.shape != "linear"):
        return None
    cx, cy = center[0] * w, center[1] * h
    r = math.radians(rotation)
    ux, uy = math.cos(r), math.sin(r)  # along the mask's own x axis, in pixels
    long = LINE_REACH * max(w, h)
    if m.shape == "linear":  # the side kept at rotation 0 is the one above the line
        vx, vy = uy, -ux
        pts = [(cx - long * ux, cy - long * uy), (cx + long * ux, cy + long * uy),
               (cx + long * (ux + vx), cy + long * (uy + vy)), (cx + long * (vx - ux), cy + long * (vy - uy))]
    elif m.shape == "band":
        half = max(0.0, size[1]) * h / 2
        nx, ny = -uy * half, ux * half
        pts = [(cx - long * ux + nx, cy - long * uy + ny), (cx + long * ux + nx, cy + long * uy + ny),
               (cx + long * ux - nx, cy + long * uy - ny), (cx - long * ux - nx, cy - long * uy - ny)]
    else:
        x1, y1 = max(0.0, size[0]) * w / 2, max(0.0, size[1]) * h / 2
        if m.shape in ("circle", "ellipse"):
            local = [(x1 * math.cos(math.tau * i / CIRCLE_POINTS), y1 * math.sin(math.tau * i / CIRCLE_POINTS)) for i in range(CIRCLE_POINTS)]
        else:
            c = min(max(m.radius, 0.0), 0.5) * 2 * min(x1, y1)
            corners = ((x1 - c, -y1 + c, -90), (x1 - c, y1 - c, 0), (-x1 + c, y1 - c, 90), (-x1 + c, -y1 + c, 180))
            local = [(px + c * math.cos(math.radians(a + 90 * i / (CORNER_POINTS - 1))), py + c * math.sin(math.radians(a + 90 * i / (CORNER_POINTS - 1))))
                     for px, py, a in corners for i in range(CORNER_POINTS)]
        pts = [(cx + x * ux - y * uy, cy + x * uy + y * ux) for x, y in local]
    return [(x / w, y / h) for x, y in pts]


def mask_path(m: ir.Mask, w: int, h: int) -> dict | None:
    """A FilmCraft mask path (filmcraft_project::mask::MaskPath) in clip pixels, or None when the mask has no usable shape."""
    if m.shape == "polygon" or m.shape in PARAMETRIC:
        pts = mask_polygon(m, None, w, h)
        return {"vertices": [{"p": {"x": x * w, "y": y * h}} for x, y in pts], "closed": True} if pts else None
    if m.box is None or m.box.w <= 0 or m.box.h <= 0:
        return None
    x0, y0, x1, y1 = m.box.x * w, m.box.y * h, (m.box.x + m.box.w) * w, (m.box.y + m.box.h) * h
    if m.shape == "rect":
        return {"vertices": [{"p": {"x": x, "y": y}} for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))], "closed": True}
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2  # top, right, bottom, left, each with mirrored tangents
    return {"vertices": [{"p": {"x": px, "y": py}, "t_in": {"x": -tx, "y": -ty}, "t_out": {"x": tx, "y": ty}}
                         for (px, py), (tx, ty) in (((cx, cy - ry), (rx * KAPPA, 0.0)), ((cx + rx, cy), (0.0, ry * KAPPA)),
                                                    ((cx, cy + ry), (-rx * KAPPA, 0.0)), ((cx - rx, cy), (0.0, -ry * KAPPA)))], "closed": True}


def mask_effect(m: ir.Mask, w: int, h: int) -> dict | None:
    path = mask_path(m, w, h)
    if path is None:
        return None
    return {"name": "mask", "path": {"value": {"Path": path}}, "feather": P("Float", m.feather * w), "opacity": P("Float", round(m.opacity * 100, 2)),
            "expansion": P("Float", m.expansion * w), "inverted": m.inverted, "mode": MASK_MODES[m.mode], "track_method": "Position"}


def finish(c: dict, blend: str, masks: list[ir.Mask], w: int, h: int) -> list[ir.Mask]:
    """Put a blend mode and masks on a clip's Opacity effect (its second effect, see Builder.motion); returns the masks that
    have no usable shape."""
    fx = c["effects"][1]
    if blend != "normal":
        fx["params"]["blend"] = P("Choice", BLEND_INDEX[blend])
    made = [(m, mask_effect(m, w, h)) for m in masks]
    if any(e for _, e in made):
        fx["masks"] = [e for _, e in made if e]
    return [m for m, e in made if e is None]


def text_layout(t: ir.TextEvent, w: int, h: int) -> tuple[str, bool]:
    """The text with plain line breaks, and whether it wraps inside a box (box text) rather than sitting on a point."""
    rest = t.keys[0].box
    size = max(1.0, t.style.size * h)
    text = t.text.value.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))
    return text, max(1, round(rest.h * h / (size * 1.2))) > text.count(chr(10)) + 1


def stickers() -> dict[str, Path]:
    """The bundled pictures by id (file name without .png); empty when the folder has none. Read on each call so a picture added later is seen."""
    return {p.stem: p for p in sorted(STICKER_DIR.glob("*.png"))} if STICKER_DIR.is_dir() else {}


def png_size(p: Path) -> tuple[int, int] | None:
    """(width, height) from a PNG's header, or None when the file is not a PNG."""
    head = p.read_bytes()[:24]
    return (int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")) if head[:8] == PNG_MAGIC and len(head) == 24 else None


def sticker_clip(b: "Builder", o: ir.Overlay, path: Path, w: int, h: int) -> dict | None:
    """An image clip for a sticker or emoji overlay: the picture scaled so its height is the box height, centred on the box, keyed along
    the overlay's box path (position, scale, rotation, opacity). None when the file is not a usable PNG."""
    size = png_size(path)
    if not size or o.end <= o.start:
        return None
    sw, sh = size
    info = b.video_info(path.name, "Movie", tk(o.end) - tk(o.start), sw, sh)
    info["video"]["has_alpha"] = True
    c = b.clip(b.media_item(path.name, {"File": {"path": str(path.resolve())}}, info), f"{o.id} {o.asset}", o.start, o.end)
    ks = sorted(o.keys, key=lambda k: k.frame)
    ks = [k for k in ks if o.start <= k.frame <= o.end] or ks[:1]
    prm, opa = c["effects"][0]["params"], c["effects"][1]["params"]
    prm["anchor"] = P("Vec2", {"x": sw / 2, "y": sh / 2})  # in source pixels: scale and rotation turn about the picture's centre
    vals = {"position": ("Vec2", lambda k: {"x": (k.box.x + k.box.w / 2) * w, "y": (k.box.y + k.box.h / 2) * h}, prm),
            "scale": ("Float", lambda k: round(k.box.h * h / sh * 100, 4), prm), "rotation": ("Float", lambda k: k.rotation, prm),
            "opacity": ("Float", lambda k: round(k.opacity * 100, 2), opa)}
    for name, (kind, fn, target) in vals.items():
        target[name] = P(kind, fn(ks[0]))
        if len(ks) > 1:
            target[name]["keyframes"] = [{"time": tk(k.frame) - tk(o.start), "value": {kind: fn(k)}, "interp": INTERP[k.ease]} for k in ks]
    return c


def overlay_shape(o: ir.Overlay, w: int, h: int) -> dict:
    """A FilmCraft shape layer for a shape, frame or progress bar overlay: white, on its box path. A frame is the outline
    only; a progress bar with a single box grows from nothing to that box over the overlay."""
    ks = sorted(o.keys, key=lambda k: k.frame)
    ks = [k for k in ks if o.start <= k.frame <= o.end] or ks[:1]
    k0, kind = ks[0], o.kind.value

    def size(k: ir.Key) -> dict:
        return {"x": k.box.w * w, "y": k.box.h * h}

    def pos(k: ir.Key) -> dict:
        return {"x": (k.box.x + k.box.w / 2) * w, "y": (k.box.y + k.box.h / 2) * h}
    params = {"name": {"value": {"Text": o.id}}, "shape": P("Choice", 0), "size": P("Vec2", size(k0)), "fill": P("Bool", kind != "frame"),
              "fill_color": P("Color", rgba("#FFFFFF")), "stroke": P("Bool", kind == "frame"), "stroke_color": P("Color", rgba("#FFFFFF")),
              "stroke_width": P("Float", max(2.0, 0.004 * h) if kind == "frame" else 0.0), "stroke_type": P("Choice", 2),
              "position": P("Vec2", pos(k0)), "opacity": P("Float", round(k0.opacity * 100, 2)), "rotation": P("Float", k0.rotation)}

    def keyed(name: str, kind_: str, frames_values: list[tuple[int, object]], eases: list[str] | None = None) -> None:
        params[name]["keyframes"] = [{"time": tk(f), "value": {kind_: v}, "interp": eases[i] if eases else "Linear"} for i, (f, v) in enumerate(frames_values)]
    d = o.end - o.start
    if len(ks) > 1:
        rel = [(k.frame - o.start, k) for k in ks]
        eases = [INTERP[k.ease] for _, k in rel]  # the segment leaving each key
        keyed("size", "Vec2", [(f, size(k)) for f, k in rel], eases)
        keyed("position", "Vec2", [(f, pos(k)) for f, k in rel], eases)
        keyed("opacity", "Float", [(f, round(k.opacity * 100, 2)) for f, k in rel], eases)
        keyed("rotation", "Float", [(f, k.rotation) for f, k in rel], eases)
    elif kind == "progress_bar" and d > 0:
        full, left = size(k0)["x"], k0.box.x * w
        keyed("size", "Vec2", [(0, {"x": 0.0, "y": size(k0)["y"]}), (d, size(k0))])
        keyed("position", "Vec2", [(0, {"x": left, "y": pos(k0)["y"]}), (d, pos(k0))])
    if o.style and kind == "shape":
        params |= shape_style_params(o.style, h)
    params |= layer_params("graphic_shape", o.params, w, h)[0]
    return {"effect": "graphic_shape", "enabled": True, "params": params}


SHAPE_FORM = {"rect": 0, "ellipse": 1, "polygon": 2}  # filmcraft_project::graphic shape options: the sides setting needs Polygon


def shape_style_params(s: ir.ShapeStyle, h: int) -> dict:
    """The graphic shape parameters a shape style asks for: form and sides, fill or gradient, stroke and shadow."""
    p: dict = {"shape": P("Choice", SHAPE_FORM[s.form]), "fill_color": P("Color", rgba(s.fill))}
    if s.form == "polygon":
        p["sides"] = P("Float", float(max(3, s.sides)))
    if len(s.gradient) == 2:
        p |= {"fill_kind": P("Choice", 1), "gradient_start": P("Color", rgba(s.gradient[0])), "gradient_end": P("Color", rgba(s.gradient[1])),
              "gradient_angle": P("Float", s.gradient_angle)}
    if s.stroke and s.stroke_w > 0:
        p |= {"stroke": P("Bool", True), "stroke_color": P("Color", rgba(s.stroke)), "stroke_width": P("Float", s.stroke_w * h)}
    if s.shadow:
        p["shadow"] = P("Bool", True)
        if s.shadow_color:
            p["shadow_color"] = P("Color", rgba(s.shadow_color))
        if s.shadow_distance > 0:
            p["shadow_distance"] = P("Float", s.shadow_distance * h)
        if s.shadow_blur > 0:
            p["shadow_blur"] = P("Float", s.shadow_blur * h)
    return p


INTERP = {"linear": "Linear", "hold": "Hold", "bezier": "Bezier", "auto_bezier": "AutoBezier", "continuous_bezier": "ContinuousBezier",
          "ease_in": "EaseIn", "ease_out": "EaseOut"}  # ir.Interp -> filmcraft_project::keyframe::Interpolation: the segment leaving the key
LOSS_EASE_CAMERA = "an easing on a camera path: the path is sampled frame by frame and drawn linearly between samples"
CAPS = {"normal": 0, "all": 1, "small": 2}  # filmcraft_project::graphic caps options
LOSS_STYLE_PRESET = "a text style beyond fill, font and size, on text drawn by an EffectCraft animation preset"
# What a lost text_style row sends back to default in the rendered label (the fields style_params writes beyond fill, font, size, align)
STYLE_RESET = {"outline_w": 0.0, "box": None, "gradient": [], "gradient_angle": 0.0, "shadow_color": None, "shadow_distance": 0.0,
               "shadow_blur": 0.0, "caps": "normal", "tracking": 0.0, "leading": 0.0, "underline": False, "outline2_w": 0.0, "box_opacity": 1.0,
               "box_size": 0.0, "box_radius": 0.0, "shadow_opacity": 1.0, "baseline_shift": 0.0, "italic": False, "vertical": False, "bold": False}


def style_params(s: ir.TextStyle, h: int) -> dict:
    """The FilmCraft text-layer parameters a text style asks for beyond fill, font, size and align: stroke, background box,
    gradient, shadow details, caps, tracking, leading and underline. Sizes are shares of the frame height, written in pixels."""
    p: dict = {}
    if s.outline and s.outline_w > 0:
        p |= {"stroke": P("Bool", True), "stroke_color": P("Color", rgba(s.outline)), "stroke_width": P("Float", s.outline_w * h)}
    if s.box:
        p |= {"background": P("Bool", True), "background_color": P("Color", rgba(s.box)), "background_opacity": P("Float", round(s.box_opacity * 100, 2))}
        if s.box_size > 0:
            p["background_size"] = P("Float", s.box_size * h)
        if s.box_radius > 0:
            p["background_radius"] = P("Float", s.box_radius * h)
    if s.outline2 and s.outline2_w > 0:
        p |= {"stroke2": P("Bool", True), "stroke2_color": P("Color", rgba(s.outline2)), "stroke2_width": P("Float", s.outline2_w * h)}
    if s.baseline_shift:
        p["baseline_shift"] = P("Float", s.baseline_shift * h)
    if s.italic:
        p["faux_italic"] = P("Bool", True)
    if s.bold:
        p["faux_bold"] = P("Bool", True)
    if s.vertical:
        p["vertical"] = P("Bool", True)
    if len(s.gradient) == 2:
        p |= {"fill_kind": P("Choice", 1), "gradient_start": P("Color", rgba(s.gradient[0])), "gradient_end": P("Color", rgba(s.gradient[1])),
              "gradient_angle": P("Float", s.gradient_angle)}
    if s.shadow:
        if s.shadow_color:
            p["shadow_color"] = P("Color", rgba(s.shadow_color))
        if s.shadow_distance > 0:
            p["shadow_distance"] = P("Float", s.shadow_distance * h)
        if s.shadow_blur > 0:
            p["shadow_blur"] = P("Float", s.shadow_blur * h)
        if s.shadow_opacity != 1.0:
            p["shadow_opacity"] = P("Float", round(s.shadow_opacity * 100, 2))
    if s.caps != "normal":
        p["caps"] = P("Choice", CAPS[s.caps])
    if s.tracking:
        p["tracking"] = P("Float", s.tracking)
    if s.leading:
        p["leading"] = P("Float", s.leading * h)
    if s.underline:
        p["underline"] = P("Bool", True)
    return p


CLIP_PARAM_EFFECT = {"motion": 0, "opacity": 1, "time_remap": 2}  # which of a clip's built-in effects (Builder.motion) a "motion.x" or "time_remap.x" setting goes to


def layer_params(layer: str, given: dict, w: int, h: int) -> tuple[dict, list[str]]:
    """Any setting of FilmCraft's text or shape layer by its id (the catalogue's `graphic_text` or `graphic_shape`), coerced to its type and
    range; a text setting takes the string. Returns the parameters and the ids it could not use."""
    cat, out, dropped = effect_catalogue().get(layer, {}), {}, []
    for k, v in given.items():
        info = cat.get(k, {})
        if info.get("type") == "text" and isinstance(v, str):
            out[k] = {"value": {"Text": v}}
        elif (val := coerce(info, v, w, h)) is not None:
            out[k] = val
        else:
            dropped.append(k)
    return out, dropped


def clip_param_values(given: dict, w: int, h: int) -> tuple[list[tuple[int, str, dict]], list[str]]:
    """(effect index, setting, parameter) for each usable "motion.x" / "time_remap.x" key of Slot.clip_params, and the keys it could not use."""
    ok, dropped = [], []
    for key, v in given.items():
        eff, _, name = key.partition(".")
        val = coerce(effect_catalogue().get(eff, {}).get(name, {}), v, w, h)
        if eff in CLIP_PARAM_EFFECT and val is not None:
            ok.append((CLIP_PARAM_EFFECT[eff], name, val))
        else:
            dropped.append(key)
    return ok, dropped


def text_effect(t: ir.TextEvent, w: int, h: int) -> dict:
    """A FilmCraft text layer from a TextEvent: rest box centre as position, opacity / position keyed from the path."""
    rest = t.keys[0].box
    size = max(1.0, t.style.size * h)
    text = t.text.value.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))
    lines = max(1, round(rest.h * h / (size * 1.2)))
    paragraph = lines > text.count(chr(10)) + 1  # wraps inside a box (AE box text): keep the measured box
    ax = {"left": 0.0, "center": 0.5, "right": 1.0}.get(t.style.align, 0.5)

    def origin(b: ir.Box) -> dict:  # paragraph: box top-left; point: alignment point on the first baseline
        if paragraph:
            return {"x": b.x * w, "y": b.y * h}
        return {"x": (b.x + b.w * ax) * w, "y": b.y * h + size * 0.8}
    params = {"name": {"value": {"Text": t.id}}, "text": {"value": {"Text": text}},
              "font": {"value": {"Text": t.style.font}}, "size": P("Float", size),
              "box_width": P("Float", rest.w * w * 1.06 if paragraph else 0.0),
              "align": P("Choice", ALIGN.get(t.style.align, 1)), "fill_color": P("Color", rgba(t.style.fill)),
              "shadow": P("Bool", t.style.shadow), "anchor": P("Vec2", {"x": 0.0, "y": 0.0}),
              "position": P("Vec2", origin(rest))} | style_params(t.style, h) | layer_params("graphic_text", t.params, w, h)[0]
    path = t.keys[1:] if len(t.keys) > 1 else []
    if path:  # keyframe times are relative to the clip start (source_in 0, speed 1)
        params["position"]["keyframes"] = [{"time": tk(k.frame - t.start), "value": {"Vec2": origin(k.box)},
                                            "interp": INTERP[k.ease]} for k in path if t.start <= k.frame <= t.end]
        params["opacity"] = {"value": {"Float": 100.0}, "keyframes": [{"time": tk(k.frame - t.start), "value": {"Float": round(k.opacity * 100, 2)}, "interp": INTERP[k.ease]}
                                                                     for k in path if t.start <= k.frame <= t.end]}
    elif "fadeIn" == t.anim_in.value or "fadeOut" == t.anim_out.value:  # no path: key the named fades
        d, ks = t.end - t.start, []
        if t.anim_in.value == "fadeIn":
            ks += [(0, 0.0), (min(d, max(1, t.anim_in_frames)), 100.0)]
        if t.anim_out.value == "fadeOut":
            ks += [(max(0, d - max(1, t.anim_out_frames)), 100.0), (d, 0.0)]
        ks = sorted(dict(ks).items())
        params["opacity"] = {"value": {"Float": 100.0}, "keyframes": [{"time": tk(f), "value": {"Float": v}, "interp": "Linear"} for f, v in ks]}
    return {"effect": "graphic_text", "enabled": True, "params": params}


def ec_drawn(field: str, id_: str) -> bool:
    """EffectCraft can draw it: the measure has not found that it does not (null = not measured)."""
    row = capability().get((field, id_))
    return row is None or row["renders"] is not False


def view_between(views: list, f: float) -> tuple[float, float, float]:
    """(scale factor, position x, position y) of a layer at frame f from its (frame, view, opacity) keys, linear between them."""
    pick = lambda v: (v["scale"] / 100, v["x"], v["y"])  # noqa: E731
    if f <= views[0][0]:
        return pick(views[0][1])
    for (f0, v0, _), (f1, v1, _) in zip(views, views[1:]):
        if f <= f1:
            u = (f - f0) / max(1, f1 - f0)
            return tuple(a + u * (b - a) for a, b in zip(pick(v0), pick(v1)))  # type: ignore[return-value]
    return pick(views[-1][1])


def layer_mask(m: ir.Mask, views: list, start: int, sw: float, sh: float, w: int, h: int) -> dict:
    """A mask given in frame shares on a floating layer, whose path is in the layer's own source pixels. The mask must have a shape."""
    def path(f: int, points: list) -> dict:
        s, x, y = view_between(views, f)
        s = max(s, 1e-4)
        return {"Path": {"vertices": [{"p": {"x": (px * w - x) / s + sw / 2, "y": (py * h - y) / s + sh / 2}} for px, py in points], "closed": True}}

    # a layer that moves under a still mask needs a path key wherever the layer has one
    still = mask_polygon(m, None, w, h)
    keys = [(max(0, k[0] - start), mask_polygon(m, k[0], w, h)) for k in m.keys] or [(f, still) for f, _, _ in views]
    made = mask_effect(m.model_copy(update={"keys": []}), w, h)
    made["path"] = {"value": path(*keys[0])}
    if len({str(path(f, p)) for f, p in keys}) > 1:
        made["path"]["keyframes"] = [{"time": tk(f), "value": path(f, p), "interp": "Linear"} for f, p in keys]
    return made


def media_overlays(t: ir.Template) -> list[ir.Overlay]:
    """Overlays drawn from a clip: every `picture` (the user's shot, from its own fields), and the VN extras that are not one
    (colour cards, locked art: kind other with raw media and a normal blend). Their fill clips follow the slot assets, in this order."""
    def extra(o: ir.Overlay) -> bool:
        return (o.kind.value == "other" and isinstance(o.kind.raw, dict) and "media" in o.kind.raw
                and o.kind.raw.get("blend") in (None, 0, "normal") and not o.kind.raw.get("vector"))
    return [o for o in t.overlays if (o.kind.value == "picture" or extra(o)) and o.keys and o.end > o.start]


def to_project(t: ir.Template, *, slots_only: bool = False, preview: Path | None = None,
               fill: Path | list[Path] | None = None, effectcraft: Path | None = None, filters: dict[str, Path] | None = None) -> tuple[dict, list[dict]]:
    """The .fcproj dict and the loss report. slots_only switches every track but the slots off (a clean render of the
    slots alone). fill is one moving clip (or a list, asset n takes clip n modulo the list) used under every slot instead of the colour canvases (training data: speed and
    camera are invisible on a flat colour); it is an input only, FilmCraft still draws the output. effectcraft is a folder
    for the clips EffectCraft renders (text animation presets, generated looks); without it those parts are report rows.
    filters maps an effect id to the clip app/export.py made for that ec.* filter (the slots over its window with the filter
    applied); None means no export was tried, so the filters stay report rows that say they are drawn at export, and a
    filter missing from a dict was tried and failed. A report row is
    {kind, id, value, start, end, reason}; id and kind are what rendered_label reads."""
    src = t.narrative.get("source", {})
    w, h = int(src.get("width") or 1080), int(src.get("height") or 1920)
    b = Builder(t.key, w, h)
    n = t.n_frames
    report: list[dict] = []
    ec_on = effectcraft is not None and ec.available()

    def lose(kind: str, id_: str, value: str, start: int, end: int, reason: str) -> None:
        report.append({"kind": kind, "id": id_, "value": value, "start": start, "end": end, "reason": reason})

    slot_at = {x.id: i for i, x in enumerate(t.slots)}
    # a slot is drawn as a collage when its boxes are usable; otherwise as one shot
    collage = [any(f == "tiles" for f, _ in slot_fields(x)) and tiles_problem(x) is None and drawn("tiles", "layout_boxes") for x in t.slots]
    # A transition joins two clips on one track. Between a single shot and a collage the shot is hosted on the collage's top
    # box track, so that track holds both clips and the boxes below show through the transparent part of the collage side.
    host: dict[int, int] = {}  # single slot -> the box track its clips sit on
    lifted: set[str] = set()  # after_slot of the transitions drawn that way
    for tr in t.transitions:
        win = window(t, tr)
        if tr.type.value != "cut" and win and drawn("transition", tr.type.value) and tr.after_slot in slot_at:
            i = slot_at[tr.after_slot]
            if collage[i] != collage[i + 1]:
                single, coll = (i + 1, i) if collage[i] else (i, i + 1)
                top = max(x.box for x in tiles_of(t.slots[coll]))
                if host.setdefault(single, top) == top:  # a shot between two collages with other top boxes keeps only its first
                    lifted.add(tr.after_slot)
    # a slot whose shot comes in through a transition needs frames before its cut, and its outgoing shot frames after its end
    handle, tail = [0] * len(t.slots), [0] * len(t.slots)
    for tr in t.transitions:
        win = window(t, tr)
        if tr.type.value != "cut" and win and drawn("transition", tr.type.value) and tr.after_slot in slot_at:
            i = slot_at[tr.after_slot]
            if collage[i] == collage[i + 1] or tr.after_slot in lifted:
                handle[i + 1] = max(handle[i + 1], t.slots[i].end - win[0])
                tail[i] = max(tail[i], win[1] - t.slots[i].end)
    for s in t.slots:  # a camera path is sampled frame by frame, so an easing on its keys is not drawn
        if any(k.ease != "linear" for k in s.camera_path):
            lose("key_ease", s.id, "camera_path", s.start, s.end, LOSS_EASE_CAMERA)
        for tile in s.tiles:
            if any(k.ease != "linear" for k in tile.camera_path):
                lose("key_ease", f"{s.id}:{tile.box}", "camera_path", s.start, s.end, LOSS_EASE_CAMERA)
    for s in t.slots:  # a mask that cannot be drawn is a report row, once per mask
        for i, m in enumerate(s.masks):
            if collage[slot_at[s.id]]:
                lose("mask", f"{s.id}:{i}", m.shape, s.start, s.end, LOSS_MASK_COLLAGE)
            elif mask_effect(m, w, h) is None:
                lose("mask", f"{s.id}:{i}", m.shape, s.start, s.end, LOSS_BAD_MASK)
        for k in clip_param_values(s.clip_params, w, h)[1]:  # C8: a motion or time-remap setting the engine does not list
            lose("clip_param", f"{s.id}:{k}", k, s.start, s.end, LOSS_NO_EFFECT_PARAM)
        if collage[slot_at[s.id]] and s.clip_params:
            lose("clip_param", f"{s.id}:*", "collage", s.start, s.end, "clip settings on a collage slot: its boxes are the clips")
    # effects that can be placed: their window and params (the loop below reports the others)
    placed: dict[str, tuple[tuple[int, int], dict, list[str]]] = {}
    for e in t.effects:
        win = effect_window(t, e)
        if drawn("effect", e.type.value) and win:
            prm, lost = effect_params(e, w, h)
            for k in LUT_PARAMS:  # a LUT is a file the user names: embed its text in the project, refer to it as lib:<id>
                if k in lost and (lid := b.lut(e.params.get(k))):
                    prm[k], lost = P("Text", f"lib:{lid}"), [x for x in lost if x != k]
            placed[e.id] = (win, prm, lost)
    # V1: slot clips, one seeded colour per asset; a slot with speed changes or freezes is several clips
    fill_items: list[int] = []
    need: dict[int, float] = {}  # source frames each canvas must last, so none runs out before its clips do
    size: dict[int, tuple[int, int]] = {}  # source pixels of each canvas: a collage box covers itself from this
    for f in [fill] if isinstance(fill, Path) else fill or []:
        if info := probe(f):
            item = b.media_item(f.name, {"File": {"path": str(f.resolve())}}, info)
            size[item] = (info["video"]["width"], info["video"]["height"])
            fill_items.append(item)
    ids = assets(t)

    def canvas(name: str, asset: int) -> int:
        if fill_items:
            return fill_items[asset % len(fill_items)]
        item = b.matte(name, [*asset_colour(t.key, asset), 1.0], tk(n))
        need[item] = 0
        size[item] = (w, h)
        return item

    def place(item: int, sl: ir.Slot, base: float, use: set[str], name: str, media: str, geom: ir.Box | None, hi: int) -> tuple[list[dict], float]:
        """The clips of one slot or tile: one per constant-speed stretch. geom puts the canvas on a collage box."""
        on_clip = [(e, placed[e.id][0], placed[e.id][1]) for e in t.effects
                   if e.id in placed and e.type.value in CLIP_EFFECTS and placed[e.id][0][0] < sl.end and placed[e.id][0][1] > sl.start]
        pieces, end = slot_pieces(sl, base, use, tuple(x - sl.start for _, win, _ in on_clip for x in win))
        cl = []
        for pc in pieces:
            c = b.clip(item, f"{name} ({media})", sl.start + pc["a"], sl.start + pc["b"])
            for idx, pname, val in clip_param_values(sl.clip_params, w, h)[0]:  # C8: before the camera, so a camera path still wins
                c["effects"][idx]["params"][pname] = val
            c["speed"], c["source_in"] = pc["speed"], tk(pc["src"])
            if geom is None and getattr(sl, "fit", "native") == "fit":
                c["scale_to_frame"] = True  # FilmCraft letterbox-fits a source of another size into the frame; at the frame's size it changes nothing
            if pc["speed"] < 1.0 and getattr(sl, "slow_motion", "sampling") in SLOW_MOTION:
                c["time_interpolation"] = SLOW_MOTION[sl.slow_motion]
            if sl.masks and geom is None:  # a collage box is not masked (reported below)
                finish(c, "normal", sl.masks, w, h)
            if pc["reverse"]:
                c["reverse"] = True
            if pc["hold"] is not None:
                c["frame_hold"] = tk(pc["hold"])
            for e, win, params in on_clip:
                if win[0] <= sl.start + pc["a"] and sl.start + pc["b"] <= win[1]:
                    fx_c = {"effect": e.type.value, "enabled": True, "params": params}
                    if made := [m for m in (mask_effect(m, w, h) for m in e.masks) if m]:
                        fx_c["masks"] = made
                    c["effects"].append(fx_c)
            if geom:  # the canvas covers its box: even scale, the overhang cropped, the window centred on the box
                sw, sh = size[item]
                prm = c["effects"][0]["params"]
                prm["anchor"] = P("Vec2", {"x": sw / 2, "y": sh / 2})  # in source pixels: the scale turns about the source centre
                if "camera" in use:  # the window zooms, pans and shakes: scale, position and the crop edges are keyed
                    keys = box_keys(t, sl, sw, sh, geom, w, h, sl.start + pc["a"], sl.start + pc["b"])
                    prm["scale"], prm["position"] = keyed("Float", keys["scale"]), keyed("Vec2", keys["position"])
                    moving = {e: keys[e] for e in CROP_EDGES if len({v for _, v in keys[e]}) > 1}
                    crop = crop_effect(*(keys[e][0][1] for e in CROP_EDGES), keyed=moving)
                    still = not moving and all(keys[e][0][1] <= 1e-6 for e in CROP_EDGES)
                else:
                    v = box_view(sw, sh, geom, w, h)
                    prm["position"], prm["scale"] = P("Vec2", {"x": v["x"], "y": v["y"]}), P("Float", round(v["scale"], 4))
                    crop, still = crop_effect(*v["crop"]), all(x <= 1e-6 for x in v["crop"])
                if not still:
                    c["effects"].insert(INTRINSIC, crop)  # before the clip effects: crop runs first
            elif "camera" in use:
                for name_, keys in camera_keys(t, sl, w, h, sl.start + pc["a"], sl.start + pc["b"]).items():
                    c["effects"][0]["params"][name_] = {"value": keys[0]["value"], "keyframes": keys}
            if geom is None and getattr(sl, "fit", "native") != "fit" and size.get(item, (w, h)) != (w, h):  # a shot of another size than the frame:
                sw, sh = size[item]  # turn and place it about its own centre, or it is drawn off to a corner
                c["effects"][0]["params"]["anchor"] = P("Vec2", {"x": sw / 2, "y": sh / 2})
            source_time_keys(c)
            cl.append(c)
        if item in need:
            need[item] = max(need[item], end + hi + 1)
        return cl, end

    def use_of(sl: ir.Slot, id_: str, skip: tuple[str, ...] = ()) -> set[str]:
        """The motion fields of a slot or tile that will be drawn; the others go in the report."""
        use: set[str] = set()
        for field, fid in slot_fields(sl):
            if field in skip:
                continue
            problem = slot_problem(sl, field)
            if not drawn(field, fid):
                lose(field, id_, fid, sl.start, sl.end, why(field, fid) if field != "camera_label" else LOSS_LABEL_ONLY)
            elif problem:
                lose(field, id_, fid, sl.start, sl.end, problem)
            else:
                use.add(field)
        return use

    slot_clips: list[list[dict]] = []  # a collage slot has none on V1
    tile_clips: dict[tuple[int, int], list[dict]] = {}
    carried: dict[int, tuple[int, float, int]] = {}  # box -> (canvas, source cursor, slot) a continuing tile picks up
    for i, s in enumerate(t.slots):
        if any(f == "tiles" for f, _ in slot_fields(s)) and not collage[i]:
            lose("tiles", s.id, "layout_boxes", s.start, s.end, tiles_problem(s) or why("tiles", "layout_boxes"))
        if not collage[i]:
            use = use_of(s, s.id)
            item = canvas(f"{s.id} placeholder", ids[i][0])
            cl, _ = place(item, s, handle[i], use, s.id, s.media.value, None, tail[i])
            if i in host:  # a transition with a collage: this shot sits on that collage's top box track
                slot_clips.append([])
                tile_clips[i, host[i]] = cl
            else:
                slot_clips.append(cl)
            continue
        slot_clips.append([])
        for f, fid in slot_fields(s):  # motion belongs on the tiles of a collage
            if f != "tiles":
                lose(f, s.id, fid, s.start, s.end, LOSS_SLOT_LEVEL)
        for tile in tiles_of(s):
            j, ts = tile.box, tile_slot(s, tile)
            use = use_of(ts, ts.id)
            if "camera" in use and any(k.rotation for k in ts.camera_path):
                lose("camera_rotation", ts.id, "rotation", s.start, s.end, LOSS_TILE_ROTATION)
            if tile.continues and j in carried and carried[j][2] == i - 1:
                item, base = carried[j][0], carried[j][1]  # the same clip plays on, no cut in this box
            else:
                item, base = canvas(f"{s.id} box {j}", ids[i][j]), handle[i]
            cl, end = place(item, ts, base, use, f"{s.id} box {j}", s.media.value, s.layout_boxes[j], tail[i])
            if item in need:
                need[item] = max(need[item], end + tail[i] + 1)
            if s.layout.value == "blur_fill" and not slot_clips[i]:  # the first box's shot again, filling and blurred, on V1 below it
                blur = s.layout.raw.get("blur") if isinstance(s.layout.raw, dict) else None
                radius = float(blur) if isinstance(blur, (int, float)) and not isinstance(blur, bool) and blur > 0 else BLUR_FILL
                slot_clips[i], _ = place(item, ts, base, use - {"camera"}, f"{s.id} blur", s.media.value, FULL, tail[i])
                for c in slot_clips[i]:
                    c["effects"].append({"effect": "gaussian_blur", "enabled": True, "params": {"blurriness": P("Float", radius)}})
            carried[j] = (item, end, i)
            tile_clips[i, j] = cl
    b.track("Slots", [c for cl in slot_clips for c in cl])
    box_track: dict[int, dict] = {}
    for j in sorted({j for _, j in tile_clips}):  # one track per box, higher boxes cover lower ones
        b.track(f"Box {j}", [c for (_, jj), cl in tile_clips.items() if jj == j for c in cl])
        box_track[j] = b.video_tracks[-1]
    for item, nd in need.items():
        b.items[str(item)]["kind"]["Media"]["info"]["duration"] = tk(max(n, math.ceil(nd)))
    # solid layers
    for L in t.layers:
        name = L.kind.raw.get("name", "") if isinstance(L.kind.raw, dict) else ""
        raw = L.kind.raw if isinstance(L.kind.raw, dict) else {}
        how = layer_kind(L)
        if how:
            k = L.keys[1] if len(L.keys) == 3 else L.keys[0]
        if how == "matte":  # a full-frame solid: colour matte at the layer's opacity
            m = b.matte(f"{L.id} {name}", rgba(L.bg), tk(n))
            c = b.clip(m, L.id, L.start, L.end)
            c["effects"][1]["params"]["opacity"] = P("Float", round(k.opacity * 100, 2))
            for m in finish(c, L.blend, L.masks, w, h):
                lose("mask", f"{L.id}:{L.masks.index(m)}", m.shape, L.start, L.end, LOSS_BAD_MASK)
            b.track(f"Layer {L.id}", [c], enabled=not slots_only)
        elif how == "rect":  # a smaller shape: a rectangle on its measured bounding box (rotation kept out)
            g = b.graphic()
            shape = {"effect": "graphic_shape", "enabled": True, "params": {
                "name": {"value": {"Text": f"{L.id} {name}"}}, "shape": P("Choice", 0),
                "size": P("Vec2", {"x": k.box.w * w, "y": k.box.h * h}), "fill": P("Bool", bool(L.bg)), "fill_color": P("Color", rgba(L.bg)),
                "stroke": P("Bool", bool(raw.get("stroke"))), "stroke_color": P("Color", rgba(raw.get("stroke"))),
                "stroke_width": P("Float", float(raw.get("stroke_px") or 0)), "stroke_type": P("Choice", 2),
                "position": P("Vec2", {"x": (k.box.x + k.box.w / 2) * w, "y": (k.box.y + k.box.h / 2) * h}),
                "opacity": P("Float", round(k.opacity * 100, 2)), "rotation": P("Float", k.rotation)}}
            lc = b.clip(g, f"{L.id} {name}", L.start, L.end, [shape])
            for m in finish(lc, L.blend, L.masks, w, h):
                lose("mask", f"{L.id}:{L.masks.index(m)}", m.shape, L.start, L.end, LOSS_BAD_MASK)
            b.track(f"Layer {L.id}", [lc], enabled=not slots_only)
        else:
            b.marker(L.start, L.end, f"layer {L.id}", json.dumps(L.kind.raw, default=str))
            lose("layer", L.id, L.kind.value, L.start, L.end, LOSS_NO_WRITER)
    # filters baked at export: the slots with the filter applied, directly above them and under every FilmCraft effect
    baked: set[str] = set()
    for e in t.effects:
        ty, win = e.type.value, effect_window(t, e)
        clip = (filters or {}).get(e.id) if ty in ec.FILTERS and win and ec_drawn("effect", ty) else None
        if not clip:
            continue
        info = probe(clip) or b.video_info(clip.name, "Movie", tk(win[1] - win[0]), w, h)
        m = b.media_item(clip.name, {"File": {"path": str(clip.resolve())}}, info)
        c = b.clip(m, f"{e.id} {ty}", win[0], win[1])
        c["effects"][1]["params"].update(opacity=P("Float", round(min(1.0, max(0.0, e.strength)) * 100, 2)))  # strength 0 shows the unfiltered slots
        b.track(f"Fx {e.id}", [c], enabled=not slots_only)
        baked.add(e.id)
        if win != (e.start, e.end):
            lose("effect_window", e.id, ty, win[0], win[1], LOSS_EFFECT_CLAMPED)
        for k in ec.valid(ty, e.params, w, h)[1]:  # a setting the filter has is written by app/export.py; the rest is lost
            lose("effect_param", f"{e.id}:{k}", k, win[0], win[1], LOSS_NO_EFFECT_PARAM)
    # effects: an adjustment layer clip over the effect's frames, below the texts so the words stay clean
    adj = None
    for e in t.effects:
        ty = e.type.value
        win = effect_window(t, e)
        if e.id in baked:
            continue
        if ty in ec.GENERATORS and win:
            clip = ec.generator_clip(ty, win[1] - win[0], w, h, effectcraft, e.params) if ec_on and ec_drawn("effect", ty) else None
            if clip:
                info = probe(clip) or b.video_info(clip.name, "Movie", tk(win[1] - win[0]), w, h)
                m = b.media_item(clip.name, {"File": {"path": str(clip.resolve())}}, info)
                c = b.clip(m, f"{e.id} {ty}", win[0], win[1])
                c["effects"][1]["params"].update(blend=P("Choice", ec.SCREEN), opacity=P("Float", round(min(1.0, max(0.0, e.strength)) * 100, 2)))
                b.track(f"Fx {e.id}", [c], enabled=not slots_only)
                for k in ec.valid(ty, e.params, w, h)[1]:
                    lose("effect_param", f"{e.id}:{k}", k, win[0], win[1], LOSS_NO_EFFECT_PARAM)
                continue
        if not drawn("effect", ty) or win is None:
            b.marker(e.start, e.end, f"fx {ty}: {(e.type.raw or {}).get('name', '')}", json.dumps(e.type.raw, default=str))
            reason = LOSS_EFFECT_WINDOW if not win else why("effect", ty)
            if win and ty.startswith("ec."):
                reason = (LOSS_FILTER if ty in ec.FILTERS and filters is None else LOSS_NO_EC if not ec_on else LOSS_EC_FAILED if ec_drawn("effect", ty) else LOSS_NOT_RENDERING)
            lose("effect", e.id, ty, e.start, e.end, reason)
            continue
        if win != (e.start, e.end):
            lose("effect_window", e.id, ty, win[0], win[1], LOSS_EFFECT_CLAMPED)
        _, params, dropped = placed[e.id]
        for k in dropped:
            lose("effect_param", f"{e.id}:{k}", k, win[0], win[1], LOSS_PARAM_FLAT if flat_param(ty, k) else LOSS_NO_EFFECT_PARAM)
        if ty in CLIP_EFFECTS:
            continue  # already on the slot clips
        adj = adj or b.adjustment(tk(n))
        fx = {"effect": ty, "enabled": True, "params": params}
        made = [(m, mask_effect(m, w, h)) for m in e.masks]
        if any(x for _, x in made):
            fx["masks"] = [x for _, x in made if x]
        for m, x in made:
            if x is None:
                lose("mask", f"{e.id}:{e.masks.index(m)}", m.shape, win[0], win[1], LOSS_BAD_MASK)
        b.track(f"Fx {e.id}", [b.clip(adj, f"{e.id} {ty}", win[0], win[1], [fx])], enabled=not slots_only)
    # floating shots, under the texts: the clip covers the overlay's box and its keys move, size and fade it
    floating = media_overlays(t)
    first = 1 + max((a for row in ids for a in row), default=-1)
    for n_o, o in enumerate(floating):
        raw = o.kind.raw if isinstance(o.kind.raw, dict) else {}  # a model's picture carries none
        if raw.get("colour"):
            item = b.matte(f"{o.id} colour", rgba(raw["colour"]), tk(n))
            size[item] = (w, h)
        else:
            item = canvas(f"{o.id} placeholder", o.fill if o.fill >= 0 else first + n_o)
            if item in need:
                need[item] = n
        sw, sh = size[item]
        c = b.clip(item, f"{o.id} media", o.start, o.end)
        ks = sorted(o.keys, key=lambda k: k.frame)
        views = [(max(0, k.frame - o.start), box_view(sw, sh, ir.Box(x=k.box.x, y=k.box.y, w=max(k.box.w, 1e-3), h=max(k.box.h, 1e-3)), w, h), k.opacity)
                 for k in ks]
        motion, op = c["effects"][0]["params"], c["effects"][1]["params"]
        motion["anchor"] = P("Vec2", {"x": sw / 2, "y": sh / 2})
        motion["scale"] = keyed("Float", [(f, round(v["scale"], 4)) for f, v, _ in views])
        motion["position"] = keyed("Vec2", [(f, {"x": v["x"], "y": v["y"]}) for f, v, _ in views])
        op["opacity"] = keyed("Float", [(f, round(a * 100, 2)) for f, _, a in views])
        left, top, right, bottom = max(views, key=lambda v: v[1]["scale"])[1]["crop"]  # the largest pose: a circle may start at nothing
        if any(x > 1e-6 for x in (left, top, right, bottom)):
            c["effects"].append(crop_effect(left, top, right, bottom))
        if raw.get("grade") == "black_white":
            c["effects"].append({"effect": "black_white", "enabled": True, "params": {}})
        if o.blend != "normal":
            op["blend"] = P("Choice", BLEND_INDEX[o.blend])
        made = []
        for i, m in enumerate(o.masks):
            if mask_polygon(m, None, w, h):
                made.append(layer_mask(m, views, o.start, sw, sh, w, h))
            else:
                lose("mask", f"{o.id}:{i}", m.shape, o.start, o.end, LOSS_BAD_MASK)
        if made:
            c["effects"][1]["masks"] = made
        b.track(f"Overlay {o.id}", [c], enabled=not slots_only)
    # texts, one track each (FilmCraft track items may not overlap)
    for x in t.texts:
        if not x.keys:  # no box path: nothing to place the text on
            b.marker(x.start, x.end, f"{x.id} no box", x.text.value)
            lose("text", x.id, x.text.value, x.start, x.end, "no box keys")
            continue
        if x.style.font not in KNOWN_FONTS:
            lose("text_font", x.id, x.style.font, x.start, x.end, LOSS_FONT)
        sides = [(side, a_.value) for side, a_ in (("in", x.anim_in), ("out", x.anim_out)) if a_.value != "none"]
        keyed_fades = all((sd, v) in KEYED_FADES for sd, v in sides)  # text_effect keys these itself
        clip, why_not = None, ""
        if (sides and not keyed_fades) or x.behavior != "none":
            bad = [(sd, v) for sd, v in sides if v not in ec.presets() or ec.presets()[v]["direction"] != sd]
            if not ec_on:
                why_not = LOSS_NO_EC
            elif len(x.keys) > 1:
                why_not = LOSS_PRESET_PATH
            elif bad:
                why_not = LOSS_PRESET_SIDE
            elif not all(ec_drawn("text_preset", v) for _, v in sides) or (x.behavior != "none" and not ec_drawn("text_behavior", x.behavior)):
                why_not = LOSS_NOT_RENDERING
            else:
                text, paragraph = text_layout(x, w, h)
                clip = ec.text_clip(x, w, h, not paragraph, text, effectcraft)
                why_not = "" if clip else LOSS_EC_FAILED
        if clip:
            info = probe(clip) or b.video_info(clip.name, "Movie", tk(x.end - x.start), w, h)
            info["video"]["has_alpha"] = True
            m = b.media_item(clip.name, {"File": {"path": str(clip.resolve())}}, info)
            b.track(f"Text {x.id}", [b.clip(m, x.text.value[:40], x.start, x.end)], enabled=not slots_only)
            if style_params(x.style, h) or x.params:  # the preset's EffectCraft text takes fill, font, size and align only
                lose("text_style", x.id, "preset", x.start, x.end, LOSS_STYLE_PRESET)
            for side, v in sides:
                given = x.anim_in_frames if side == "in" else x.anim_out_frames
                if given != ec.shown_frames(v, x.end - x.start):
                    lose("text_preset_timing", f"{x.id}:{side}", v, x.start, x.end, LOSS_PRESET_TIMING)
        else:
            g = b.graphic()
            b.track(f"Text {x.id}", [b.clip(g, x.text.value[:40], x.start, x.end, [text_effect(x, w, h)])], enabled=not slots_only)
            for k in layer_params("graphic_text", x.params, w, h)[1]:  # C8
                lose("text_param", f"{x.id}:{k}", k, x.start, x.end, LOSS_NO_EFFECT_PARAM)
            for side, v in sides:
                if (side, v) not in KEYED_FADES:  # a fade is keyed natively whatever the other side is
                    lose("text_preset", f"{x.id}:{side}", v, x.start, x.end, why_not or why("text_preset", v))
        b.marker(x.start, x.end, f"{x.id} in:{x.anim_in.value} out:{x.anim_out.value}", f"{x.text.value} | font {x.style.font}")
    for o in t.overlays:
        if o in floating:
            continue
        k = o.kind.value
        if k == "picture":  # not in `floating`, so it has no keys or no frames
            lose("overlay", o.id, k, o.start, o.end, LOSS_NO_OVERLAY_KEYS)
            continue
        if k in ("sticker", "emoji") and o.keys and o.end > o.start:  # C8: drawn from a bundled picture, not a shape
            path = stickers().get(o.asset)
            oc = sticker_clip(b, o, path, w, h) if path else None
            if oc:
                for m in finish(oc, o.blend, o.masks, w, h):
                    lose("mask", f"{o.id}:{o.masks.index(m)}", m.shape, o.start, o.end, LOSS_BAD_MASK)
                b.track(f"Overlay {o.id}", [oc], enabled=not slots_only)
                continue
            b.marker(o.start, o.end, f"overlay {o.id}", json.dumps(o.kind.raw, default=str))
            lose("overlay", o.id, k, o.start, o.end, LOSS_NO_ASSET if not o.asset else LOSS_BAD_ASSET)
            continue
        if drawn("overlay", k) and o.keys and o.end > o.start:
            g = b.graphic()
            oc = b.clip(g, f"{o.id} {k}", o.start, o.end, [overlay_shape(o, w, h)])
            for m in finish(oc, o.blend, o.masks, w, h):
                lose("mask", f"{o.id}:{o.masks.index(m)}", m.shape, o.start, o.end, LOSS_BAD_MASK)
            b.track(f"Overlay {o.id}", [oc], enabled=not slots_only)
            for pk in layer_params("graphic_shape", o.params, w, h)[1]:  # C8
                lose("overlay_param", f"{o.id}:{pk}", pk, o.start, o.end, LOSS_NO_EFFECT_PARAM)
            continue
        b.marker(o.start, o.end, f"overlay {o.id}", json.dumps(o.kind.raw, default=str))
        lose("overlay", o.id, k, o.start, o.end, LOSS_NO_OVERLAY_KEYS if drawn("overlay", k) else why("overlay", k))
    for tr in t.transitions:
        ty = tr.type.value
        if ty == "cut":
            continue
        w_ = window(t, tr)
        if ty in DIPS and w_ and drawn("transition", ty) and (collage[slot_at[tr.after_slot]] or collage[slot_at[tr.after_slot] + 1]):
            a, z = w_  # a track transition would dip one box's track only, so the whole frame fades to the colour and back
            matte = b.clip(b.matte(f"{tr.after_slot} {ty}", rgba(DIPS[ty]), tk(n)), f"{tr.after_slot} {ty}", a, z)
            peak = min(max(t.slots[slot_at[tr.after_slot]].end - a, 1), z - a - 1)
            matte["effects"][1]["params"]["opacity"] = keyed("Float", [(0, 0.0), (peak, 100.0), (z - a - 1, 0.0)])
            b.track(f"Dip {tr.after_slot}", [matte], enabled=not slots_only)
            continue
        mixed = w_ is not None and collage[slot_at[tr.after_slot]] != collage[slot_at[tr.after_slot] + 1] and tr.after_slot not in lifted
        if not drawn("transition", ty) or w_ is None or mixed:
            b.marker(tr.start, tr.end, f"transition {ty}", json.dumps(tr.params))
            lose("transition", tr.after_slot, ty, tr.start, tr.end, LOSS_MIXED if mixed else (why("transition", ty) if w_ else LOSS_NO_ROOM))
            continue
        start, end = w_
        if (start, end) != (tr.start, tr.end):
            lose("transition_window", tr.after_slot, ty, start, end, LOSS_CLAMPED)
        effect, dropped = transition_effect(tr)
        for k in dropped:
            lose("transition_param", f"{tr.after_slot}:{k}", k, start, end, LOSS_NO_PARAM)
        i = slot_at[tr.after_slot]
        pairs = []  # (track, outgoing clip, incoming clip)
        if collage[i] or collage[i + 1]:
            carry = {x.box: x.continues for x in tiles_of(t.slots[i + 1])} if collage[i + 1] and collage[i] else {}
            pairs = [(box_track[j], tile_clips[i, j][-1], tile_clips[i + 1, j][0]) for j in box_track
                     if (i, j) in tile_clips and (i + 1, j) in tile_clips and not carry.get(j)]  # no cut where a box continues
            if slot_clips[i] and slot_clips[i + 1]:  # the blurred backgrounds of two blur_fill slots
                pairs.append((b.video_tracks[0], slot_clips[i][-1], slot_clips[i + 1][0]))
            if tr.after_slot in lifted:  # the boxes below the top one show through, so they run across the cut with the transition
                single = i if not collage[i] else i + 1
                for j in box_track:
                    if j == host[single]:
                        continue
                    if collage[i + 1] and (i + 1, j) in tile_clips:
                        grow(tile_clips[i + 1, j][0], t.slots[i].end - start, 0)  # the boxes appear as the shot leaves
                    elif collage[i] and (i, j) in tile_clips:
                        grow(tile_clips[i, j][-1], 0, end - t.slots[i].end)  # the boxes stay as the shot arrives
        else:
            pairs = [(b.video_tracks[0], slot_clips[i][-1], slot_clips[i + 1][0])]
        for track, out_clip, in_clip in pairs:
            track["transitions"].append({"id": b.id(), "effect": effect, "start": tk(start), "duration": tk(end) - tk(start),
                                         "from": out_clip["id"], "to": in_clip["id"], "align": "CenterAtCut", "reverse": False})
    for s in t.slots:  # a cutout is a Roto Brush clip over the texts (words sit behind the subject); app/export.py makes it from the user's shot
        if not s.cutout:
            continue
        clip = (filters or {}).get(f"cutout:{s.id}")
        if clip and not slots_only:
            info = probe(clip) or b.video_info(clip.name, "Movie", tk(s.end - s.start), w, h)
            m = b.media_item(clip.name, {"File": {"path": str(clip.resolve())}}, info)
            b.track(f"Cutout {s.id}", [b.clip(m, f"{s.id} cutout", s.start, s.end)])
        elif not slots_only:
            lose("cutout", s.id, s.cutout.subject.value, s.start, s.end, LOSS_CUTOUT_NO_CLIP if filters is None else LOSS_CUTOUT_FAILED)
    for tr in t.captions:  # burned in at export (app/export.py adds burnCaptions); a slots-only render carries none, so a baked shot has no caption
        if slots_only:
            break
        for what in b.caption_track(tr, n):
            lose("caption", tr.id, what, 0, n, LOSS_CAPTION)
    for u in t.unsupported:
        b.marker(0, 0, "unsupported", u)
        lose("unsupported", "", u, 0, 0, "the reader could not represent it")
    # the original, off: turn the track on to compare
    if preview and preview.exists():
        info = probe(preview)
        if info:
            m = b.media_item(preview.name, {"File": {"path": str(preview.resolve())}}, info)
            c = b.clip(m, "original", 0, min(n, int(info["duration"] * FPS / TICKS)))
            c["scale_to_frame"] = True  # previews are smaller re-encodes (608x1080)
            for k in ("anchor", "position"):  # null = auto: the source centre / frame centre (anchor is in source pixels)
                c["effects"][0]["params"][k] = P("Vec2", {"x": None, "y": None})
            b.track("Original (off)", [c], enabled=False)
    return b.project(n), report


def rendered_label(t: ir.Template, report: list[dict]) -> ir.Template:
    """What the pixels show: the template minus every part the report lists. An undrawn transition becomes a hard
    cut at its slot boundary, an undrawn effect, overlay, layer or text is removed, an undrawn text animation is
    `none`, undrawn slot fields go back to their defaults. Slot and text frames never move."""
    lost = {(r["kind"], r["id"]) for r in report}
    out = t.model_copy(deep=True)
    end_of = {s.id: s.end for s in out.slots}
    for src, tr in zip(t.transitions, out.transitions):
        if ("transition", tr.after_slot) in lost and tr.after_slot in end_of:
            tr.type = ir.F[ir.TransitionType](value="cut")
            tr.start = tr.end = end_of[tr.after_slot]
            tr.params = {}
            continue
        if ("transition_window", tr.after_slot) in lost and (w := window(t, src)):
            tr.start, tr.end = w
        tr.params = {k: v for k, v in tr.params.items() if ("transition_param", f"{tr.after_slot}:{k}") not in lost}
    out.effects = [e for e in out.effects if ("effect", e.id) not in lost]
    for src, e in zip([x for x in t.effects if ("effect", x.id) not in lost], out.effects):
        if ("effect_window", e.id) in lost and (win := effect_window(t, src)):
            e.start, e.end = win
        e.params = {k: v for k, v in e.params.items() if ("effect_param", f"{e.id}:{k}") not in lost}
    out.overlays = [o for o in out.overlays if ("overlay", o.id) not in lost]
    out.layers = [L for L in out.layers if ("layer", L.id) not in lost]
    for holder in (*out.slots, *out.overlays, *out.layers):  # a mask the report lists was not drawn: the picture has no such cut
        holder.masks = [m for i, m in enumerate(holder.masks) if ("mask", f"{holder.id}:{i}") not in lost]
    out.texts = [x for x in out.texts if ("text", x.id) not in lost]
    for x in out.texts:
        if ("text_style", x.id) in lost:
            x.style = x.style.model_copy(update=STYLE_RESET)
        x.params = {k: v for k, v in x.params.items() if ("text_param", f"{x.id}:{k}") not in lost}
        if ("text_font", x.id) in lost:  # FilmCraft falls back to Inter when it cannot find a family
            x.style = x.style.model_copy(update={"font": "Inter"})
        for side in ("in", "out"):
            if ("text_preset", f"{x.id}:{side}") in lost:
                setattr(x, f"anim_{side}", ir.F[ir.TextAnim](value="none"))
                setattr(x, f"anim_{side}_frames", 0)
            elif ("text_preset_timing", f"{x.id}:{side}") in lost:
                setattr(x, f"anim_{side}_frames", ec.shown_frames(getattr(x, f"anim_{side}").value, x.end - x.start))
    for o in out.overlays:
        o.params = {k: v for k, v in o.params.items() if ("overlay_param", f"{o.id}:{k}") not in lost}
    for s in out.slots:
        s.clip_params = {k: v for k, v in s.clip_params.items() if ("clip_param", f"{s.id}:{k}") not in lost and ("clip_param", f"{s.id}:*") not in lost}
        if ("tiles", s.id) in lost:
            s.layout, s.layout_boxes, s.tiles = ir.F[ir.Layout](value="single"), [], []
        if ("speed", s.id) in lost:
            s.speed, s.speed_ramp = [(0.0, 1.0)], False
        if ("reverse", s.id) in lost:
            s.reverse = False
        if ("freeze", s.id) in lost:
            s.freeze = []
        if ("camera", s.id) in lost:
            s.camera, s.camera_path, s.shake, s.shake_windows = ir.F[ir.CameraMove](value="static"), [], None, []
        if ("camera_label", s.id) in lost:
            s.camera = ir.F[ir.CameraMove](value="static")
        if ("key_ease", s.id) in lost:  # drawn linearly: the label's keys say so
            s.camera_path = [k.model_copy(update={"ease": "linear"}) for k in s.camera_path]
        for tile in s.tiles:
            key = f"{s.id}:{tile.box}"
            if ("key_ease", key) in lost:
                tile.camera_path = [k.model_copy(update={"ease": "linear"}) for k in tile.camera_path]
            if ("speed", key) in lost:
                tile.speed = [(0.0, 1.0)]
            if ("reverse", key) in lost:
                tile.reverse = False
            if ("freeze", key) in lost:
                tile.freeze = []
            if ("camera", key) in lost:
                tile.camera, tile.camera_path, tile.shake_windows = "static", [], []
            if ("camera_rotation", key) in lost:
                tile.camera_path = [k.model_copy(update={"rotation": 0.0}) for k in tile.camera_path]
            if ("camera_label", key) in lost:
                tile.camera = "static"
    return out


def probe(p: Path) -> dict | None:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                           capture_output=True, text=True, timeout=60)
        j = json.loads(r.stdout)
        v = next(s for s in j["streams"] if s["codec_type"] == "video")
        num, den = (int(x) for x in v["r_frame_rate"].split("/"))
        dur = int(float(j["format"]["duration"]) * TICKS)
    except (subprocess.SubprocessError, json.JSONDecodeError, StopIteration, KeyError, ValueError):
        return None
    return {"name": p.name, "kind": "Movie", "duration": dur,
            "video": {"width": v["width"], "height": v["height"], "frame_rate": {"num": num, "den": den or 1}, "par": [1, 1],
                      "codec": v.get("codec_name", ""), "pixel_format": "YUV 4:2:0 8-bit",
                      "color": {"matrix": "Bt709", "transfer": "Bt709", "primaries": "Bt709", "range": "Limited"}, "has_alpha": False, "bitrate": None},
            "audio": None, "container": "MPEG-4", "start_timecode": None, "file_size": p.stat().st_size}
