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
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import get_args

from app import ir

TICKS = 254_016_000_000
FPS = ir.FPS
CAPABILITY = Path(__file__).resolve().parents[2] / "docs" / "capability.json"
ALIGN = {"left": 0, "center": 1, "right": 2}  # filmcraft_project::graphic::ALIGN_OPTS
SAT, VAL = 0.65, 0.9  # asset colours: saturated enough to be far from a neighbour, not so bright they hide a white text
GOLDEN = 0.6180339887498949  # hue step between assets: neighbours are 0.38 of the wheel apart, no repeat for a long run
TRANSITIONS = [i for i in get_args(ir.TransitionType) if i not in ("cut", "other")]
# (field, id) pairs the converter writes natively. Text fades are keyed in text_effect; the rest grow phase by phase.
WRITERS: set[tuple[str, str]] = {("text_preset", "fadeIn"), ("text_preset", "fadeOut")} | {("transition", i) for i in TRANSITIONS}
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
        for j in range(max(1, len(s.tiles))):
            if j < len(s.tiles) and s.tiles[j].continues and j < len(prev):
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
    if s.camera_path or s.shake or s.shake_windows or s.camera.value != "static":
        f.append(("camera", "camera"))
    return f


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


def to_project(t: ir.Template, *, slots_only: bool = False, preview: Path | None = None) -> tuple[dict, list[dict]]:
    """The .fcproj dict and the loss report. slots_only switches every track but the slots off (a clean render of the
    slots alone). A report row is {kind, id, value, start, end, reason}; id and kind are what rendered_label reads."""
    src = t.narrative.get("source", {})
    w, h = int(src.get("width") or 1080), int(src.get("height") or 1920)
    b = Builder(t.key, w, h)
    n = t.n_frames
    report: list[dict] = []

    def lose(kind: str, id_: str, value: str, start: int, end: int, reason: str) -> None:
        report.append({"kind": kind, "id": id_, "value": value, "start": start, "end": end, "reason": reason})

    # V1: slot placeholders, one seeded colour per asset
    clips = []
    ids = assets(t)
    for i, s in enumerate(t.slots):
        m = b.matte(f"{s.id} placeholder", [*asset_colour(t.key, ids[i][0]), 1.0], tk(n))
        clips.append(b.clip(m, f"{s.id} ({s.media.value})", s.start, s.end))
        for field, fid in slot_fields(s):
            if not drawn(field, fid):
                lose(field, s.id, fid, s.start, s.end, why(field, fid))
    b.track("Slots", clips)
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
                "opacity": P("Float", round(k.opacity * 100, 2))}}
            b.track(f"Layer {L.id}", [b.clip(g, f"{L.id} {name}", L.start, L.end, [shape])], enabled=not slots_only)
        else:
            b.marker(L.start, L.end, f"layer {L.id}", json.dumps(L.kind.raw, default=str))
            lose("layer", L.id, L.kind.value, L.start, L.end, LOSS_NO_WRITER)
    # texts, one track each (FilmCraft track items may not overlap)
    for x in t.texts:
        if not x.keys:  # no box path: nothing to place the text on
            b.marker(x.start, x.end, f"{x.id} no box", x.text.value)
            lose("text", x.id, x.text.value, x.start, x.end, "no box keys")
            continue
        g = b.graphic()
        b.track(f"Text {x.id}", [b.clip(g, x.text.value[:40], x.start, x.end, [text_effect(x, w, h)])], enabled=not slots_only)
        b.marker(x.start, x.end, f"{x.id} in:{x.anim_in.value} out:{x.anim_out.value}", f"{x.text.value} | font {x.style.font}")
        for side, a in (("in", x.anim_in), ("out", x.anim_out)):
            if a.value != "none" and not drawn("text_preset", a.value):
                lose("text_preset", f"{x.id}:{side}", a.value, x.start, x.end, why("text_preset", a.value))
    for e in t.effects:
        if not drawn("effect", e.type.value):
            b.marker(e.start, e.end, f"fx {e.type.value}: {(e.type.raw or {}).get('name', '')}", json.dumps(e.type.raw, default=str))
            lose("effect", e.id, e.type.value, e.start, e.end, why("effect", e.type.value))
    for o in t.overlays:
        if not drawn("overlay", o.kind.value):
            b.marker(o.start, o.end, f"overlay {o.id}", json.dumps(o.kind.raw, default=str))
            lose("overlay", o.id, o.kind.value, o.start, o.end, why("overlay", o.kind.value))
    slot_at = {s.id: i for i, s in enumerate(t.slots)}
    for tr in t.transitions:
        ty = tr.type.value
        if ty == "cut":
            continue
        w = window(t, tr)
        if not drawn("transition", ty) or w is None:
            b.marker(tr.start, tr.end, f"transition {ty}", json.dumps(tr.params))
            lose("transition", tr.after_slot, ty, tr.start, tr.end, why("transition", ty) if w else LOSS_NO_ROOM)
            continue
        start, end = w
        if (start, end) != (tr.start, tr.end):
            lose("transition_window", tr.after_slot, ty, start, end, LOSS_CLAMPED)
        effect, dropped = transition_effect(tr)
        for k in dropped:
            lose("transition_param", f"{tr.after_slot}:{k}", k, start, end, LOSS_NO_PARAM)
        i = slot_at[tr.after_slot]
        out_clip, in_clip = clips[i], clips[i + 1]
        in_clip["source_in"] = max(in_clip["source_in"], tk(t.slots[i].end - start))  # the incoming shot needs frames before its cut
        b.video_tracks[0]["transitions"].append({"id": b.id(), "effect": effect, "start": tk(start), "duration": tk(end) - tk(start),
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
    out.overlays = [o for o in out.overlays if ("overlay", o.id) not in lost]
    out.layers = [L for L in out.layers if ("layer", L.id) not in lost]
    out.texts = [x for x in out.texts if ("text", x.id) not in lost]
    for x in out.texts:
        for side in ("in", "out"):
            if ("text_preset", f"{x.id}:{side}") in lost:
                setattr(x, f"anim_{side}", ir.F[ir.TextAnim](value="none"))
                setattr(x, f"anim_{side}_frames", 0)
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
