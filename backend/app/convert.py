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
A part is drawn only when the converter has a writer for it (WRITERS) and docs/capability.json has not measured it as
not rendering. Every other part stays a sequence marker, so nothing is hidden, and a row in the report. Written as the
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
CAPABILITY = Path(__file__).resolve().parents[2] / "docs" / "capability.json"
ALIGN = {"left": 0, "center": 1, "right": 2}  # filmcraft_project::graphic::ALIGN_OPTS
SAT, VAL = 0.65, 0.9  # asset colours: saturated enough to be far from a neighbour, not so bright they hide a white text
GOLDEN = 0.6180339887498949  # hue step between assets: neighbours are 0.38 of the wheel apart, no repeat for a long run
TRANSITIONS = [i for i in get_args(ir.TransitionType) if i not in ("cut", "other")]
# (field, id) pairs the converter writes natively. Text fades are keyed in text_effect; the rest grow phase by phase.
EFFECTS = [i for i in get_args(ir.EffectType) if i != "other" and not i.startswith("ec.")]
WRITERS: set[tuple[str, str]] = ({("text_preset", "fadeIn"), ("text_preset", "fadeOut")} | {("transition", i) for i in TRANSITIONS}
                                 | {("effect", i) for i in EFFECTS} | {(f, f) for f in ("speed", "reverse", "freeze", "camera")} | {("tiles", "layout_boxes")}
                                 | {("overlay", k) for k in ("shape", "frame", "progress_bar")})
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
LOSS_BAD_SPEED = "speed factors must be positive and positions 0..1"
LOSS_BAD_FREEZE = "freeze range outside the slot"
LOSS_LABEL_ONLY = "a camera label with no path or shake to draw"
LOSS_TILE_CAMERA = "camera inside a collage box needs a crop: not drawn yet"
LOSS_SLOT_LEVEL = "motion set on a collage slot, not on its tiles"
LOSS_MIXED = "a transition between a single shot and a collage is not drawn"
LOSS_BLUR_FILL = "the blurred background of blur_fill is not drawn"
LOSS_BOXES_SINGLE = "boxes on a single layout"
LOSS_NO_BOXES = "a collage layout with no boxes"
KEYED_FADES = {("in", "fadeIn"), ("out", "fadeOut")}  # the text animations text_effect draws itself
LOSS_NO_EC = "needs EffectCraft, which is not available here"
LOSS_EC_FAILED = "EffectCraft could not render it"
LOSS_PRESET_PATH = "a text animation preset on text that also moves along a path"
LOSS_PRESET_SIDE = "the preset is not an in (or out) animation"
LOSS_PRESET_TIMING = "the preset runs for its own length, not the template's frame count"
LOSS_NO_OVERLAY_KEYS = "an overlay with no box keys"
LOSS_FILTER = "a filter: it needs the shot under it, which an overlay clip cannot read"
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
CLIP_EFFECTS = {"posterize_time", "spin"}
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
    """docs/capability.json by (field, id); empty when the table is missing (then nothing counts as measured)."""
    try:
        rows = json.loads(CAPABILITY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {(r["field"], r["id"]): r for r in rows}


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
    pieces, cur = [], float(base)
    xs = sorted(marks)
    for a, b in zip(xs, xs[1:]):
        if any(fa <= a < fb for fa, fb in frozen):
            pieces.append({"a": a, "b": b, "speed": 1.0, "src": cur, "reverse": False, "hold": cur})
        else:
            f = [f for fa, f in at if fa <= a][-1]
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


def effect_params(e: ir.Effect, w: int, h: int) -> tuple[dict, list[str]]:
    """FilmCraft params of an effect: strength moves the primary parameters between their two ends, "amount" replaces the
    strength-1 end of the first one, "color" sets the colour parameter. Anything else the template gives is dropped."""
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
        else:
            dropped.append(k)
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

    def marker(self, frame: int, end: int, name: str, comment: str) -> None:
        self.markers.append({"id": 800000 + len(self.markers), "start": tk(frame), "duration": max(0, tk(end) - tk(frame)),
                             "name": name[:60], "comment": comment[:2000], "kind": "Comment", "color": "Green"})

    def project(self, dur: int) -> dict:
        seq = self.id()
        self.items[str(seq)] = {"id": seq, "name": self.name, "label": "Forest", "kind": {"Sequence": {
            "settings": {"width": self.w, "height": self.h, "frame_rate": {"num": FPS, "den": 1}, "par": [1, 1], "sample_rate": 48000,
                         "drop_frame": False, "preset": f"{self.w}x{self.h} {FPS}p", "audio_master": "Stereo", "preview_codec": "ProRes 422",
                         "max_bit_depth": False, "max_render_quality": False, "working_space": "Rec. 709"},
            "video_tracks": self.video_tracks, "audio_tracks": [], "markers": sorted(self.markers, key=lambda m: m["start"]),
            "mark_in": None, "mark_out": None, "work_area": None, "start_timecode": 0}}}
        return {"name": self.name, "settings": {"renderer": "FilmCraft GPU Acceleration (wgpu)", "video_display": "Timecode",
                                                "audio_display_samples": True, "default_still_duration": 1270080000000,
                                                "default_transition_duration_frames": 24, "default_audio_transition_duration": TICKS},
                "root": {"id": 0, "name": self.name, "children": [{"Bin": {"id": 1, "name": "Placeholders and media", "children": self.bin_children}},
                                                                  {"Item": seq}]},
                "items": self.items, "next_id": self.id() + 1, "version": 1}


def text_layout(t: ir.TextEvent, w: int, h: int) -> tuple[str, bool]:
    """The text with plain line breaks, and whether it wraps inside a box (box text) rather than sitting on a point."""
    rest = t.keys[0].box
    size = max(1.0, t.style.size * h)
    text = t.text.value.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))
    return text, max(1, round(rest.h * h / (size * 1.2))) > text.count(chr(10)) + 1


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

    def keyed(name: str, kind_: str, frames_values: list[tuple[int, object]]) -> None:
        params[name]["keyframes"] = [{"time": tk(f), "value": {kind_: v}, "interp": "Linear"} for f, v in frames_values]
    d = o.end - o.start
    if len(ks) > 1:
        rel = [(k.frame - o.start, k) for k in ks]
        keyed("size", "Vec2", [(f, size(k)) for f, k in rel])
        keyed("position", "Vec2", [(f, pos(k)) for f, k in rel])
        keyed("opacity", "Float", [(f, round(k.opacity * 100, 2)) for f, k in rel])
        keyed("rotation", "Float", [(f, k.rotation) for f, k in rel])
    elif kind == "progress_bar" and d > 0:
        full, left = size(k0)["x"], k0.box.x * w
        keyed("size", "Vec2", [(0, {"x": 0.0, "y": size(k0)["y"]}), (d, size(k0))])
        keyed("position", "Vec2", [(0, {"x": left, "y": pos(k0)["y"]}), (d, pos(k0))])
    return {"effect": "graphic_shape", "enabled": True, "params": params}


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
              "position": P("Vec2", origin(rest))}
    path = t.keys[1:] if len(t.keys) > 1 else []
    if path:  # keyframe times are relative to the clip start (source_in 0, speed 1)
        params["position"]["keyframes"] = [{"time": tk(k.frame - t.start), "value": {"Vec2": origin(k.box)},
                                            "interp": "Linear"} for k in path if t.start <= k.frame <= t.end]
        params["opacity"] = {"value": {"Float": 100.0}, "keyframes": [{"time": tk(k.frame - t.start), "value": {"Float": round(k.opacity * 100, 2)}, "interp": "Linear"}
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


def to_project(t: ir.Template, *, slots_only: bool = False, preview: Path | None = None,
               fill: Path | None = None, effectcraft: Path | None = None) -> tuple[dict, list[dict]]:
    """The .fcproj dict and the loss report. slots_only switches every track but the slots off (a clean render of the
    slots alone). fill is one moving clip used under every slot instead of the colour canvases (training data: speed and
    camera are invisible on a flat colour); it is an input only, FilmCraft still draws the output. effectcraft is a folder
    for the clips EffectCraft renders (text animation presets, generated looks); without it those parts are report rows.
    A report row is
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
    # a slot whose shot comes in through a transition needs frames before its cut, and its outgoing shot frames after its end
    handle, tail = [0] * len(t.slots), [0] * len(t.slots)
    for tr in t.transitions:
        win = window(t, tr)
        if tr.type.value != "cut" and win and drawn("transition", tr.type.value) and tr.after_slot in slot_at:
            i = slot_at[tr.after_slot]
            if collage[i] == collage[i + 1]:
                handle[i + 1] = max(handle[i + 1], t.slots[i].end - win[0])
                tail[i] = max(tail[i], win[1] - t.slots[i].end)
    # effects that can be placed: their window and params (the loop below reports the others)
    placed: dict[str, tuple[tuple[int, int], dict, list[str]]] = {}
    for e in t.effects:
        win = effect_window(t, e)
        if drawn("effect", e.type.value) and win:
            placed[e.id] = (win, *effect_params(e, w, h))
    # V1: slot clips, one seeded colour per asset; a slot with speed changes or freezes is several clips
    fill_item = None
    if fill and (info := probe(fill)):
        fill_item = b.media_item(fill.name, {"File": {"path": str(fill.resolve())}}, info)
    need: dict[int, float] = {}  # source frames each canvas must last, so none runs out before its clips do
    ids = assets(t)

    def canvas(name: str, asset: int) -> int:
        if fill_item:
            return fill_item
        item = b.matte(name, [*asset_colour(t.key, asset), 1.0], tk(n))
        need[item] = 0
        return item

    def place(item: int, sl: ir.Slot, base: float, use: set[str], name: str, media: str, geom: ir.Box | None, hi: int) -> tuple[list[dict], float]:
        """The clips of one slot or tile: one per constant-speed stretch. geom puts the canvas on a collage box."""
        on_clip = [(e, placed[e.id][0], placed[e.id][1]) for e in t.effects
                   if e.id in placed and e.type.value in CLIP_EFFECTS and placed[e.id][0][0] < sl.end and placed[e.id][0][1] > sl.start]
        pieces, end = slot_pieces(sl, base, use, tuple(x - sl.start for _, win, _ in on_clip for x in win))
        cl = []
        for pc in pieces:
            c = b.clip(item, f"{name} ({media})", sl.start + pc["a"], sl.start + pc["b"])
            c["speed"], c["source_in"] = pc["speed"], tk(pc["src"])
            if pc["reverse"]:
                c["reverse"] = True
            if pc["hold"] is not None:
                c["frame_hold"] = tk(pc["hold"])
            for e, win, params in on_clip:
                if win[0] <= sl.start + pc["a"] and sl.start + pc["b"] <= win[1]:
                    c["effects"].append({"effect": e.type.value, "enabled": True, "params": params})
            if geom:  # the canvas squeezed onto its box: position at the box centre, width and height from the box
                prm = c["effects"][0]["params"]
                prm["position"] = P("Vec2", {"x": (geom.x + geom.w / 2) * w, "y": (geom.y + geom.h / 2) * h})
                prm["uniform_scale"], prm["scale"], prm["scale_width"] = P("Bool", False), P("Float", geom.h * 100), P("Float", geom.w * 100)
            elif "camera" in use:
                for name_, keys in camera_keys(t, sl, w, h, sl.start + pc["a"], sl.start + pc["b"]).items():
                    c["effects"][0]["params"][name_] = {"value": keys[0]["value"], "keyframes": keys}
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
            slot_clips.append(cl)
            continue
        slot_clips.append([])
        if s.layout.value == "blur_fill":
            lose("layout", s.id, "blur_fill", s.start, s.end, LOSS_BLUR_FILL)
        for f, fid in slot_fields(s):  # motion belongs on the tiles of a collage
            if f != "tiles":
                lose(f, s.id, fid, s.start, s.end, LOSS_SLOT_LEVEL)
        for tile in tiles_of(s):
            j, ts = tile.box, tile_slot(s, tile)
            for f, fid in slot_fields(ts):
                if f in ("camera", "camera_label"):
                    lose(f, ts.id, fid, s.start, s.end, LOSS_TILE_CAMERA)
            use = use_of(ts, ts.id, skip=("camera", "camera_label"))
            if tile.continues and j in carried and carried[j][2] == i - 1:
                item, base = carried[j][0], carried[j][1]  # the same clip plays on, no cut in this box
            else:
                item, base = canvas(f"{s.id} box {j}", ids[i][j]), handle[i]
            cl, end = place(item, ts, base, use, f"{s.id} box {j}", s.media.value, s.layout_boxes[j], tail[i])
            if item in need:
                need[item] = max(need[item], end + tail[i] + 1)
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
            b.track(f"Layer {L.id}", [b.clip(g, f"{L.id} {name}", L.start, L.end, [shape])], enabled=not slots_only)
        else:
            b.marker(L.start, L.end, f"layer {L.id}", json.dumps(L.kind.raw, default=str))
            lose("layer", L.id, L.kind.value, L.start, L.end, LOSS_NO_WRITER)
    # effects: an adjustment layer clip over the effect's frames, below the texts so the words stay clean
    adj = None
    for e in t.effects:
        ty = e.type.value
        win = effect_window(t, e)
        if ty in ec.GENERATORS and win:
            clip = ec.generator_clip(ty, win[1] - win[0], w, h, effectcraft) if ec_on and ec_drawn("effect", ty) else None
            if clip:
                info = probe(clip) or b.video_info(clip.name, "Movie", tk(win[1] - win[0]), w, h)
                m = b.media_item(clip.name, {"File": {"path": str(clip.resolve())}}, info)
                c = b.clip(m, f"{e.id} {ty}", win[0], win[1])
                c["effects"][1]["params"].update(blend=P("Choice", ec.SCREEN), opacity=P("Float", round(min(1.0, max(0.0, e.strength)) * 100, 2)))
                b.track(f"Fx {e.id}", [c], enabled=not slots_only)
                for k in e.params:  # the look has no parameters to set
                    lose("effect_param", f"{e.id}:{k}", k, win[0], win[1], LOSS_NO_EFFECT_PARAM)
                continue
        if not drawn("effect", ty) or win is None:
            b.marker(e.start, e.end, f"fx {ty}: {(e.type.raw or {}).get('name', '')}", json.dumps(e.type.raw, default=str))
            reason = LOSS_EFFECT_WINDOW if not win else why("effect", ty)
            if win and ty.startswith("ec."):
                reason = (LOSS_FILTER if ty not in ec.GENERATORS else LOSS_NO_EC if not ec_on else LOSS_EC_FAILED if ec_drawn("effect", ty) else LOSS_NOT_RENDERING)
            lose("effect", e.id, ty, e.start, e.end, reason)
            continue
        if win != (e.start, e.end):
            lose("effect_window", e.id, ty, win[0], win[1], LOSS_EFFECT_CLAMPED)
        _, params, dropped = placed[e.id]
        for k in dropped:
            lose("effect_param", f"{e.id}:{k}", k, win[0], win[1], LOSS_NO_EFFECT_PARAM)
        if ty in CLIP_EFFECTS:
            continue  # already on the slot clips
        adj = adj or b.adjustment(tk(n))
        fx = {"effect": ty, "enabled": True, "params": params}
        b.track(f"Fx {e.id}", [b.clip(adj, f"{e.id} {ty}", win[0], win[1], [fx])], enabled=not slots_only)
    # texts, one track each (FilmCraft track items may not overlap)
    for x in t.texts:
        if not x.keys:  # no box path: nothing to place the text on
            b.marker(x.start, x.end, f"{x.id} no box", x.text.value)
            lose("text", x.id, x.text.value, x.start, x.end, "no box keys")
            continue
        sides = [(side, a_.value) for side, a_ in (("in", x.anim_in), ("out", x.anim_out)) if a_.value != "none"]
        keyed_fades = all((sd, v) in KEYED_FADES for sd, v in sides)  # text_effect keys these itself
        clip, why_not = None, ""
        if sides and not keyed_fades:
            bad = [(sd, v) for sd, v in sides if v not in ec.presets() or ec.presets()[v]["direction"] != sd]
            if not ec_on:
                why_not = LOSS_NO_EC
            elif len(x.keys) > 1:
                why_not = LOSS_PRESET_PATH
            elif bad:
                why_not = LOSS_PRESET_SIDE
            elif not all(ec_drawn("text_preset", v) for _, v in sides):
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
            for side, v in sides:
                given = x.anim_in_frames if side == "in" else x.anim_out_frames
                if given != ec.shown_frames(v, x.end - x.start):
                    lose("text_preset_timing", f"{x.id}:{side}", v, x.start, x.end, LOSS_PRESET_TIMING)
        else:
            g = b.graphic()
            b.track(f"Text {x.id}", [b.clip(g, x.text.value[:40], x.start, x.end, [text_effect(x, w, h)])], enabled=not slots_only)
            for side, v in sides:
                if (side, v) not in KEYED_FADES:  # a fade is keyed natively whatever the other side is
                    lose("text_preset", f"{x.id}:{side}", v, x.start, x.end, why_not or why("text_preset", v))
        b.marker(x.start, x.end, f"{x.id} in:{x.anim_in.value} out:{x.anim_out.value}", f"{x.text.value} | font {x.style.font}")
    for o in t.overlays:
        k = o.kind.value
        if drawn("overlay", k) and o.keys and o.end > o.start:
            g = b.graphic()
            b.track(f"Overlay {o.id}", [b.clip(g, f"{o.id} {k}", o.start, o.end, [overlay_shape(o, w, h)])], enabled=not slots_only)
            continue
        b.marker(o.start, o.end, f"overlay {o.id}", json.dumps(o.kind.raw, default=str))
        lose("overlay", o.id, k, o.start, o.end, LOSS_NO_OVERLAY_KEYS if drawn("overlay", k) else why("overlay", k))
    for tr in t.transitions:
        ty = tr.type.value
        if ty == "cut":
            continue
        w_ = window(t, tr)
        mixed = w_ is not None and collage[slot_at[tr.after_slot]] != collage[slot_at[tr.after_slot] + 1]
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
        if collage[i]:
            carry = {x.box: x.continues for x in tiles_of(t.slots[i + 1])}
            pairs = [(box_track[j], tile_clips[i, j][-1], tile_clips[i + 1, j][0]) for j in box_track
                     if (i, j) in tile_clips and (i + 1, j) in tile_clips and not carry.get(j)]  # no cut where a box continues
        else:
            pairs = [(b.video_tracks[0], slot_clips[i][-1], slot_clips[i + 1][0])]
        for track, out_clip, in_clip in pairs:
            track["transitions"].append({"id": b.id(), "effect": effect, "start": tk(start), "duration": tk(end) - tk(start),
                                         "from": out_clip["id"], "to": in_clip["id"], "align": "CenterAtCut", "reverse": False})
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
    out.texts = [x for x in out.texts if ("text", x.id) not in lost]
    for x in out.texts:
        for side in ("in", "out"):
            if ("text_preset", f"{x.id}:{side}") in lost:
                setattr(x, f"anim_{side}", ir.F[ir.TextAnim](value="none"))
                setattr(x, f"anim_{side}_frames", 0)
            elif ("text_preset_timing", f"{x.id}:{side}") in lost:
                setattr(x, f"anim_{side}_frames", ec.shown_frames(getattr(x, f"anim_{side}").value, x.end - x.start))
    for s in out.slots:
        if ("tiles", s.id) in lost:
            s.layout, s.layout_boxes, s.tiles = ir.F[ir.Layout](value="single"), [], []
        if ("speed", s.id) in lost:
            s.speed = [(0.0, 1.0)]
        if ("reverse", s.id) in lost:
            s.reverse = False
        if ("freeze", s.id) in lost:
            s.freeze = []
        if ("camera", s.id) in lost:
            s.camera, s.camera_path, s.shake, s.shake_windows = ir.F[ir.CameraMove](value="static"), [], None, []
        if ("camera_label", s.id) in lost:
            s.camera = ir.F[ir.CameraMove](value="static")
        if ("layout", s.id) in lost:
            s.layout = ir.F[ir.Layout](value="other")
        for tile in s.tiles:
            key = f"{s.id}:{tile.box}"
            if ("speed", key) in lost:
                tile.speed = [(0.0, 1.0)]
            if ("reverse", key) in lost:
                tile.reverse = False
            if ("freeze", key) in lost:
                tile.freeze = []
            if ("camera", key) in lost:
                tile.camera, tile.camera_path, tile.shake_windows = "static", [], []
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
