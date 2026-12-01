"""Measure which vocabulary ids a headless `filmcraft-cli export` really draws, through the converter.

    .venv\\Scripts\\python -m tools.render_check [-j 3] [transition|param|effect|motion|grade|compose|generators|ec|all]

Each case is a tiny template (270x480, 60 frames) turned into a project by app/convert.py, exported, decoded with
FFmpeg and compared with the same template without the field. Writes the `via: converter` rows of docs/capability.json, one per
id (tools/capfile.py has the row shape; tools/engine_check.py writes the `via: raw` rows and this tool never touches them):
    {field, id, writes, renders, note}
renders is true only when the pixels changed where the field says; null means not measured."""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import get_args

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert as fb  # noqa: E402
from app import ec  # noqa: E402
from app import export  # noqa: E402
from tools import capfile  # noqa: E402
from app import ir  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CAPABILITY = ROOT / "docs" / "capability.json"
W, H, N = 270, 480, 60  # small and short: a case renders in seconds
CUT, HALF = 30, 9  # the cut frame and half of the transition window (window = 21..39)
EFFECT = (10, 40)  # frames an effect covers in its cases
GEN_LIGHT = 5.0  # mean 0..255 over a generated look on black: below it the look draws nothing
CHANGED = 2.0  # mean abs pixel diff (0..255) above which a frame counts as drawn differently; h264 noise is below 1
THIN = 0.5  # the same for thin or soft changes (an outline, a fade that has not quite ended); frames outside still differ by 0.0
SAME = 1.0  # outside the window a case must stay within this of the hard-cut baseline
TIMEOUT = 300  # seconds per export


def cli() -> Path:
    found = export.filmcraft_cli()
    if found is None:
        raise FileNotFoundError("tools-bin/filmcraft/*/filmcraft-cli.exe")
    return found


def template(*, transition: ir.Transition | None = None) -> ir.Template:
    return ir.Template(v=1, key="check", n_frames=N, narrative={"source": {"width": W, "height": H}},
                       slots=[ir.Slot(id="s01", start=0, end=CUT), ir.Slot(id="s02", start=CUT, end=N)],
                       transitions=[transition] if transition else [])


def project(t: ir.Template, fill: Path | None = None) -> dict:
    """The converter's project: seeded colours a third of the wheel apart, or `fill` (a moving test clip) under every slot."""
    return fb.to_project(t, fill=fill)[0]


def sequence(p: dict) -> dict:
    return next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]


def slots_track(p: dict) -> dict:
    return sequence(p)["video_tracks"][0]


def transition(id_: str, params: dict | None = None) -> ir.Transition:
    return ir.Transition(after_slot="s01", type=id_, start=CUT - HALF, end=CUT + HALF, params=params or {})


def render(p: dict, work: Path, settings: dict | None = None) -> np.ndarray:
    """Export the project and decode it to an (n, h, w, 3) uint8 array. `settings` are export settings (burnCaptions)."""
    work.mkdir(parents=True, exist_ok=True)
    proj, out = work / "p.fcproj", work / "out.mp4"
    proj.write_text(json.dumps(p, separators=(",", ":")), encoding="utf-8")
    r = subprocess.run([str(cli()), "--project", str(proj), "export", str(out), "--no-audio", *(["--settings", json.dumps(settings)] if settings else [])],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    if r.returncode or not out.exists():
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:300] if (r.stderr or r.stdout).strip() else "export failed")
    return decode(out)


def render_export(t: ir.Template, fill: Path, work: Path) -> np.ndarray:
    """The template through app/export.py (slots-only window, EffectCraft, GPU encode), decoded: the baseline for an ec.* filter."""
    out = work / "out.mp4"
    export.export(t, out, fill=fill, effectcraft=work / "ec", work=work)
    return decode(out)


def decode(video: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, timeout=TIMEOUT).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


def diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    n = min(len(a), len(b))
    return np.abs(a[:n].astype(np.int16) - b[:n].astype(np.int16)).mean(axis=(1, 2, 3))


def fill_clip(work: Path) -> Path:
    """Four seconds of FFmpeg testsrc2: it has texture and moves, so blur, speed and zoom change pixels."""
    f = work / "fill.mp4"
    if not f.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=30", "-t", "4",
                        "-pix_fmt", "yuv420p", str(f)], check=True, timeout=TIMEOUT)
    return f


def judge(d: np.ndarray, lo: int, hi: int, outside: bool, changed: float = CHANGED) -> tuple[bool, str]:
    inside = float(d[lo:hi].max()) if len(d) >= hi else 0.0
    out = float(np.delete(d, range(lo, hi)).max()) if outside and len(d) > hi else 0.0
    ok = inside > changed and out < SAME
    return ok, f"inside max {inside:.1f}, outside max {out:.1f}"


def case_transition(id_: str, work: Path, base: np.ndarray) -> dict:
    row = {"field": "transition", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(template(transition=transition(id_))), work)  # the converter writes the transition
    except Exception as e:  # one bad id must not stop the batch
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), CUT - HALF, CUT + HALF, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


PARAM_PAIRS = {"direction": ("From North", "From East"), "orientation": ("Horizontal", "Vertical"),
               "corner": ("Top Left", "Bottom Right"), "color": ("#FF0000", "#0000FF")}


def param_cases() -> list[tuple[str, str]]:
    """(transition id, param) for every transition parameter the converter maps."""
    pairs = [(i, k) for k, (_, owners) in fb.TRANSITION_CHOICES.items() for i in fb.TRANSITIONS if i in owners]
    return pairs + [(i, "color") for i in fb.TRANSITIONS if i in fb.TRANSITION_COLOUR]


def case_param(id_: str, param: str, work: Path) -> dict:
    """Two values of one parameter must give two different transitions inside the window and the same shots outside."""
    row = {"field": "transition_param", "id": f"{id_}.{param}", "writes": False, "renders": None, "note": ""}
    try:
        a, b = (render(project(template(transition=transition(id_, {param: v}))), work / str(n)) for n, v in enumerate(PARAM_PAIRS[param]))
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(a, b), CUT - HALF, CUT + HALF, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


# Effects that draw nothing at their defaults, with a setting that does (the probe of tools/engine_check.py on 2026-11-24), written
# as a template would write it. Only the measure uses them: a real template says what it wants.
SHOWN: dict[str, dict] = {
    "transform": {"scale_height": 10000.0}, "luma_key": {"threshold": 100.0}, "reduce_interlace_flicker": {"softness": 10.0},
    "alpha_adjust": {"opacity": 0.0}, "grow": {"from": 1000.0}, "stroke": {"position": "Center"},
    "sharpen": {"amount": 4000.0}, "unsharp_mask": {"amount": 500.0}, "gamma_correction": {"gamma": 28.0}, "levels": {"in_black": 255.0},
    "proc_amp": {"brightness": 100.0}, "basic_3d": {"swivel": 90.0}, "asc_cdl": {"r_slope": 10.0}, "channel_mix": {"rr": 200.0},
    "rounded_crop": {"left": 100.0}, "color_key": {"color": "#FF0000"},
}
# The two keys on a green field: the corner must stop being green. Settings as a template writes them.
KEY_SHOWN = {"ultra_key": {"key_color": "#00FF00"}, "color_key": {"color": "#00FF00", "tolerance": 60.0}}


def effect_template(id_: str, strength: float = 1.0, params: dict | None = None) -> ir.Template:
    t = template()
    t.effects = [ir.Effect(id="e01", type=id_, start=EFFECT[0], end=EFFECT[1], strength=strength, params=SHOWN.get(id_, {}) if params is None else params)]
    return t


def case_effect(id_: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    """The converter's adjustment layer must change the picture inside the effect's frames and nowhere else."""
    row = {"field": "effect", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(effect_template(id_), fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), *EFFECT, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


def case_strength(id_: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    """Strength 0 must leave the picture as it was: the primary parameter sits at its neutral end."""
    row = {"field": "effect_strength", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(effect_template(id_, 0.0), fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    worst = float(diff(frames, base).max())
    return row | {"writes": True, "renders": worst < SAME, "note": f"strength 0 differs by up to {worst:.1f}"}


def motion_template(field: str) -> ir.Template:
    """Slot 1 with one motion field set. The path zooms 1 to 2 and turns; the shake is 2% of the width at 3 Hz."""
    t = template()
    s = t.slots[0]
    if field == "speed":
        s.speed = [(0.0, 2.0)]
    elif field == "reverse":
        s.reverse = True
    elif field == "freeze":
        s.freeze = [(5, 25)]
    elif field == "camera":
        s.camera_path = [ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1)), ir.Key(frame=CUT - 1, box=ir.Box(x=0.25, y=0.25, w=0.5, h=0.5))]
    elif field == "rotation":
        s.camera_path = [ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1)), ir.Key(frame=CUT - 1, box=ir.Box(x=0, y=0, w=1, h=1), rotation=20)]
    elif field == "shake":
        s.shake = {"amp": 0.02, "hz": 3}
    return t


MOTION = ["speed", "reverse", "freeze", "camera", "rotation", "shake"]


def small_fill_clip(work: Path) -> Path:
    """The moving test clip at half the frame size: a source of another size than the frame."""
    f = work / "fill_small.mp4"
    work.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={W // 2}x{H // 2}:rate=30", "-t", "4",
                        "-pix_fmt", "yuv420p", str(f)], check=True, timeout=TIMEOUT)
    return f


def case_fit(work: Path) -> dict:
    """A half-size source drawn with scale_to_frame must fill the frame; drawn natively it stays a quarter of it."""
    row = {"field": "fit", "id": "fit", "writes": False, "renders": None, "note": ""}
    small = small_fill_clip(work)
    t = template()
    try:
        native = render(project(t, small), work / "native")
        t.slots[0].fit = "fit"
        fitted = render(project(t, small), work / "fit")
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(fitted, native), 0, CUT, outside=False)
    return row | {"writes": True, "renders": ok, "note": note + "; against the same source drawn natively"}


def case_slow_motion(kind: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    """Half-speed footage filled in by blending or optical flow must differ from plain frame repeats."""
    row = {"field": "slow_motion", "id": kind, "writes": False, "renders": None, "note": ""}
    t = template()
    t.slots[0].speed, t.slots[0].slow_motion = [(0.0, 0.5)], kind
    try:
        frames = render(project(t, fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), 0, CUT, outside=False, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note + "; against frame repeats"}


def case_motion(field: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    row = {"field": field, "id": field, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(motion_template(field), fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), 0, CUT, outside=False)
    return row | {"writes": True, "renders": ok, "note": note}


COLOUR_TOL = 25  # per channel, 0..255: the canvas colour after the encode and the colour conversion


def collage_template() -> ir.Template:
    """Both slots a split over a full-height left box and a half-height right box (boxes as shares of the frame)."""
    t = template()
    for s in t.slots:
        s.layout = ir.F[ir.Layout](value="split_v")
        s.layout_boxes = [ir.Box(x=0, y=0, w=0.5, h=1), ir.Box(x=0.5, y=0.25, w=0.5, h=0.5)]
    return t


def collage_failures(frames: np.ndarray, t: ir.Template) -> list[str]:
    """What is wrong with a rendered collage: each box must show its asset's colour on its rectangle, edges included, and
    the frame outside the boxes must be black. Points are shares of the frame; edges are tested 2% inside and outside."""
    bad = []
    black = np.zeros(3)
    for slot, frame in ((0, 10), (1, 40)):
        c0, c1 = (np.array(fb.asset_colour(t.key, a)) * 255 for a in fb.assets(t)[slot])
        want = [((0.25, 0.5), c0), ((0.2, 0.05), c0), ((0.48, 0.5), c0), ((0.75, 0.5), c1), ((0.95, 0.3), c1), ((0.52, 0.5), c1),
                ((0.75, 0.27), c1), ((0.75, 0.73), c1), ((0.75, 0.23), black), ((0.75, 0.77), black), ((0.75, 0.05), black), ((0.98, 0.95), black)]
        for (x, y), c in want:
            got = frames[frame, int(y * H), int(x * W)].astype(float)
            if np.abs(got - c).max() > COLOUR_TOL:
                bad.append(f"slot {slot + 1} at ({x}, {y}): got {got.astype(int).tolist()}, want {c.astype(int).tolist()}")
    return bad


def case_tiles(work: Path) -> dict:
    row = {"field": "tiles", "id": "layout_boxes", "writes": False, "renders": None, "note": ""}
    t = collage_template()
    try:
        bad = collage_failures(render(project(t), work), t)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    return row | {"writes": True, "renders": not bad, "note": "; ".join(bad[:3]) or "every box shows its colour on its rectangle"}


CROP_CASES = ["static", "keyed", "order", "lower_track", "transition_alpha"]
PIXEL_TOL = 4  # px: where a keyed crop edge may sit off its expected column after the encode


def crop_fx(left: float = 0.0, keys: list[tuple[int, float]] | None = None) -> dict:
    """FilmCraft's `crop` effect on the left edge (percent of the source), optionally keyed as (frame, percent). Written by
    hand: these cases measure FilmCraft's crop itself, which the converter's cover crop (C1h) builds on."""
    p = {"left": fb.P("Float", left), "top": fb.P("Float", 0.0), "right": fb.P("Float", 0.0), "bottom": fb.P("Float", 0.0),
         "zoom": fb.P("Bool", False), "feather": fb.P("Float", 0.0)}
    if keys:
        p["left"] = {"value": {"Float": keys[0][1]}, "keyframes": [{"time": fb.tk(f), "value": {"Float": v}, "interp": "Linear"} for f, v in keys]}
    return {"effect": "crop", "enabled": True, "params": p}


def crop_both(pct: float) -> dict:
    fx = crop_fx(pct)
    fx["params"]["right"] = fb.P("Float", pct)
    return fx


def crop_project(fill: Path, effects: list[dict] | None = None, scale: float | None = None) -> dict:
    """One clip of `fill` over the whole reel, with the given effects after its motion, optionally scaled about the centre."""
    b = fb.Builder("crop", W, H)
    c = b.clip(b.media_item(fill.name, {"File": {"path": str(fill.resolve())}}, fb.probe(fill)), "shot", 0, N, effects)
    if scale:
        c["effects"][0]["params"]["scale"] = fb.P("Float", scale)
    b.track("V1", [c])
    return b.project(N)


def case_crop(kind: str, work: Path, fill: Path) -> dict:
    """What the cover crop of C1h relies on: FilmCraft crops the source before motion places it, a keyed crop moves frame by
    frame, the cropped-away area is transparent, and a transition on one track lets the tracks below show through there."""
    row = {"field": "crop", "id": kind, "writes": True, "renders": None, "note": ""}
    try:
        base = render(crop_project(fill), work / "base")
        masked = base.copy()
        masked[:, :, : W // 4] = masked[:, :, 3 * W // 4:] = 0
        if kind == "static":
            worst = float(diff(render(crop_project(fill, [crop_both(25.0)]), work / "a"), masked).max())
            return row | {"renders": worst < CHANGED, "note": f"differs from the picture with its outer quarters blacked by up to {worst:.2f}"}
        if kind == "order":  # crop first, then scale about the centre: the picture is the scaled source inside the cropped window
            scaled = render(crop_project(fill, scale=50.0), work / "s")
            window = scaled.copy()
            window[:, :, : round(W * 0.375)] = window[:, :, round(W * 0.625):] = 0
            worst = float(diff(render(crop_project(fill, [crop_both(25.0)], scale=50.0), work / "o"), window).max())
            return row | {"renders": worst < CHANGED, "note": f"differs from the scaled picture inside the window by up to {worst:.2f}"}
        if kind == "keyed":  # left edge 0% to 50% across the reel: the first lit column follows it
            keyed = render(crop_project(fill, [crop_fx(keys=[(0, 0.0), (N - 1, 50.0)])]), work / "k")
            cols = [int(np.argmax(keyed[f].max(axis=(0, 2)) > 12)) for f in (0, N // 2, N - 1)]
            want = [0, round(W * 0.5 * (N // 2) / (N - 1)), round(W * 0.5)]
            return row | {"renders": all(abs(c - w) <= PIXEL_TOL for c, w in zip(cols, want)), "note": f"first lit column at frames 0, {N // 2}, {N - 1}: {cols}, want about {want}"}
        b = fb.Builder("crop", W, H)  # the tracks-below cases: a green matte on V1
        green = b.matte("green", [0.0, 1.0, 0.0, 1.0], fb.tk(N))
        b.track("V1", [b.clip(green, "green", 0, N)])
        if kind == "lower_track":
            b.track("V2", [b.clip(b.media_item(fill.name, {"File": {"path": str(fill.resolve())}}, fb.probe(fill)), "shot", 0, N, [crop_fx(50.0)])])
            px = render(b.project(N), work / "l")[10, H // 2, 20]
            return row | {"renders": bool(px[1] > 255 - COLOUR_TOL and px[0] < COLOUR_TOL and px[2] < COLOUR_TOL), "note": f"cropped-away pixel shows the track below: {px.tolist()}"}
        red, blue = b.matte("red", [1.0, 0.0, 0.0, 1.0], fb.tk(N)), b.matte("blue", [0.0, 0.0, 1.0, 1.0], fb.tk(N))
        out, into = b.clip(red, "A", 0, CUT), b.clip(blue, "B", CUT, N, [crop_fx(50.0)])
        into["source_in"] = fb.tk(HALF)  # frames before the cut for the blend
        b.track("V2", [out, into])
        b.video_tracks[-1]["transitions"].append({"id": b.id(), "effect": {"effect": "cross_dissolve", "enabled": True, "params": {}},
                                                   "start": fb.tk(CUT - HALF), "duration": fb.tk(CUT + HALF) - fb.tk(CUT - HALF),
                                                   "from": out["id"], "to": into["id"], "align": "CenterAtCut", "reverse": False})
        frame = render(b.project(N), work / "t")[CUT + HALF - 1]  # last frame of the window
        left, right = frame[H // 2, 20], frame[H // 2, W - 20]
        return row | {"renders": bool(left[1] > 200 and right[2] > 200), "note": f"near the window's end the cropped half shows the track below {left.tolist()}, the other half the incoming clip {right.tolist()}"}
    except Exception as e:  # one bad case must not stop the batch
        return row | {"writes": False, "note": f"{type(e).__name__}: {e}"}


def case_layer_rotation(work: Path) -> dict:
    """A rectangle layer with a rotation key must look different from the same rectangle upright."""
    row = {"field": "layer", "id": "rotation", "writes": False, "renders": None, "note": ""}

    def layer(rot: float) -> np.ndarray:
        t = template()
        t.layers = [ir.Layer(id="l01", kind="shape_mask", start=0, end=N, bg="#FFFFFF",
                             keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.1), rotation=rot)])]
        return render(project(t), work / str(rot))
    try:
        a, b = layer(0.0), layer(45.0)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(a, b), 0, N, outside=False)
    return row | {"writes": True, "renders": ok, "note": note}


def decode_rgba(mov: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mov), "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True, timeout=TIMEOUT).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 4)


def text_event(anim_in: str = "none", anim_out: str = "none") -> ir.TextEvent:
    return ir.TextEvent(id="t01", start=0, end=N, text="HELLO", keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.2))],
                        style=ir.TextStyle(size=0.1), anim_in=anim_in, anim_out=anim_out)


def case_text_preset(id_: str, work: Path, plain: np.ndarray) -> dict:
    """An EffectCraft text animation must change the text inside its own frames and leave it as the plain text elsewhere."""
    row = {"field": "text_preset", "id": id_, "writes": False, "renders": None, "note": ""}
    inward = ec.presets()[id_]["direction"] == "in"
    ev = text_event(id_, "none") if inward else text_event("none", id_)
    clip = ec.text_clip(ev, W, H, True, "HELLO", work)
    if clip is None:
        return row | {"note": "EffectCraft could not render it"}
    n = ec.shown_frames(id_, N)
    ok, note = judge(diff(decode_rgba(clip), plain), *((0, n) if inward else (N - n, N)), outside=True, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note}


def case_ec_generator(id_: str, work: Path) -> dict:
    row = {"field": "effect", "id": id_, "writes": False, "renders": None, "note": ""}
    clip = ec.generator_clip(id_, 30, W, H, work)
    if clip is None:
        return row | {"note": "EffectCraft could not render it"}
    light = float(decode_rgba(clip)[..., :3].mean(axis=(1, 2, 3)).max())
    return row | {"writes": True, "renders": light > GEN_LIGHT, "note": f"mean light {light:.1f} on black"}


def case_ec_filter(id_: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    """An ec.* filter, drawn by app/export.py on the moving test clip, must change the shot inside its frames and nowhere
    else, and at strength 0 must leave the shot as it was."""
    row = {"field": "effect", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        runs = {}
        for name, strength in (("on", 1.0), ("zero", 0.0)):
            out = work / name / "out.mp4"
            report = export.export(effect_template(id_, strength), out, fill=fill, effectcraft=work / "ec", work=work / name)
            if any(r["id"] == "e01" for r in report):
                return row | {"note": next(r["reason"] for r in report if r["id"] == "e01")}
            runs[name] = decode(out)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(runs["on"], base), *EFFECT, outside=True)
    worst = float(diff(runs["zero"], base).max())
    return row | {"writes": True, "renders": ok and worst < SAME, "note": f"{note}; strength 0 differs by up to {worst:.1f}"}


CUTOUT_IOU = 0.8  # mean matte overlap with the truth after the first frames; the first run measured 0.94 to 0.96 on a moving square, 0.58 on the stroke frame itself
CUTOUT_SKIP = 5  # frames the tracker needs to settle on the subject


def case_cutout(work: Path) -> dict:
    """Roto Brush strokes from a first-frame box must follow a moving red square: mean matte IoU against the truth, from frame CUTOUT_SKIP on."""
    row = {"field": "cutout", "id": "roto", "writes": False, "renders": None, "note": ""}
    work.mkdir(parents=True, exist_ok=True)
    src, n, side = work / "square.mp4", 30, 100
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate=30", "-f", "lavfi", "-i", f"color=c=red:s={side}x{side}:r=30",
                        "-filter_complex", "[0][1]overlay=x='60+3*n':y=190", "-t", "1", "-pix_fmt", "yuv420p", str(src)], check=True, timeout=TIMEOUT)
        clip = ec.roto_clip(src, ir.Box(x=60 / W, y=190 / H, w=side / W, h=side / H), n, W, H, work / "ec")
        if clip is None:
            return row | {"note": "EffectCraft could not make the matte"}
        alpha = decode_rgba(clip)[..., 3] > 127
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ious = []
    for f in range(CUTOUT_SKIP, min(n, len(alpha))):
        truth = np.zeros((H, W), bool)
        truth[190:190 + side, 60 + 3 * f:60 + 3 * f + side] = True
        ious.append((alpha[f] & truth).sum() / max(1, (alpha[f] | truth).sum()))
    mean = float(np.mean(ious)) if ious else 0.0
    return row | {"writes": True, "renders": mean >= CUTOUT_IOU, "note": f"mean matte IoU {mean:.2f} over frames {CUTOUT_SKIP} to {n - 1} (needs {CUTOUT_IOU})"}


def case_text_behavior(id_: str, work: Path, plain: np.ndarray) -> dict:
    """A looping behavior must change the text against the same text without it, in some frame of the event."""
    row = {"field": "text_behavior", "id": id_, "writes": False, "renders": None, "note": ""}
    ev = text_event().model_copy(update={"behavior": id_})
    try:
        clip = ec.text_clip(ev, W, H, True, "HELLO", work)
        if clip is None:
            return row | {"note": "EffectCraft could not make it"}
        peak = float(diff(decode_rgba(clip), plain).max())
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    return row | {"writes": True, "renders": peak > CHANGED, "note": f"peak frame change {peak:.1f} against the plain text"}


def case_overlay(kind: str, work: Path, base: np.ndarray) -> dict:
    """A shape, frame or progress bar must show inside its frames only."""
    row = {"field": "overlay", "id": kind, "writes": False, "renders": None, "note": ""}
    t = template()
    t.overlays = [ir.Overlay(id="o01", kind=kind, start=EFFECT[0], end=EFFECT[1], keys=[ir.Key(frame=EFFECT[0], box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.1))])]
    try:
        frames = render(project(t), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), *EFFECT, outside=True, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note}


def not_measured(field: str, ids, note: str = "not measured") -> list[dict]:
    return [{"field": field, "id": i, "writes": False, "renders": None, "note": note} for i in ids]


def real(vocab) -> list[str]:
    return [i for i in get_args(vocab) if i not in ("cut", "other")]


def run(which: str, jobs: int) -> list[dict]:
    """Measure with the converter's table switched off, so a case never depends on what an earlier run found."""
    saved, fb.capability = fb.capability, lambda: {}
    try:
        return measure(which, jobs)
    finally:
        fb.capability = saved


def measure(which: str, jobs: int) -> list[dict]:
    root = Path(tempfile.mkdtemp(prefix="render_check_"))
    fill = fill_clip(root)
    rows: list[dict] = []
    with ThreadPoolExecutor(jobs) as ex:
        if which in ("transition", "all"):
            base = render(project(template()), root / "base_t")
            rows += list(ex.map(lambda i: case_transition(i, root / f"t_{i}", base), real(ir.TransitionType)))
        if which in ("param", "all"):
            rows += list(ex.map(lambda c: case_param(*c, root / f"p_{c[0]}_{c[1]}"), param_cases()))
        if which in ("effect", "motion", "all"):
            base = render(project(template(), fill), root / "base_e")
        if which in ("effect", "all"):
            fc = [i for i in real(ir.EffectType) if not i.startswith("ec.")]
            rows += list(ex.map(lambda i: case_effect(i, root / f"e_{i}", base, fill), fc))
            rows += list(ex.map(lambda i: case_strength(i, root / f"z_{i}", base, fill), list(fb.EFFECT_PRIMARY)))
        if which in ("motion", "all"):
            rows += list(ex.map(lambda f: case_motion(f, root / f"m_{f}", base, fill), MOTION))
            t_s = template()
            t_s.slots[0].speed = [(0.0, 0.5)]
            sampling = render(project(t_s, fill), root / "slow_base")
            rows += list(ex.map(lambda k: case_slow_motion(k, root / f"sm_{k}", sampling, fill), list(fb.SLOW_MOTION)))
            rows.append(case_fit(root / "fit"))
            rows.append(case_layer_rotation(root / "lr"))
            rows.append(case_tiles(root / "tiles"))
            rows += list(ex.map(lambda k: case_crop(k, root / f"c_{k}", fill), CROP_CASES))
    if which in ("grade", "all"):
        rows += measure_grade(root, jobs)
    if which in ("settings", "all"):
        rows += measure_settings(root, jobs, ONLY or None)
    if which == "more":  # only the rows that now draw come back: the others keep their row
        rows += measure_more(root, jobs, [r for r in capfile.read() if r["via"] == "sweep" and r["engine"] == "fc"])
    if which in ("compose", "all"):
        rows += measure_compose(root, jobs)
    if which == "generators":  # only the generated looks: `ec` also re-measures the text presets and the filters
        (root / "ec").mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(jobs) as ex:
            rows += list(ex.map(lambda i: case_ec_generator(i, root / "ec"), ec.GENERATORS))
    if which in ("ec", "all"):
        rows += measure_ec(root, jobs)
    return rows


BLEND_MODES = [m for m in get_args(ir.BlendMode) if m != "normal"]
ELLIPSE = ir.Mask(shape="ellipse", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))
MASK_VARIANTS: dict[str, tuple[ir.Mask, str]] = {  # id -> (the mask, what it is compared with: "none" = no mask, "add" = the plain ellipse)
    "shape=ellipse": (ELLIPSE, "none"),
    "shape=rect": (ir.Mask(shape="rect", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6)), "none"),
    "shape=polygon": (ir.Mask(shape="polygon", points=[(0.2, 0.2), (0.8, 0.2), (0.5, 0.8)]), "none"),
    **{f"mode={m}": (ELLIPSE.model_copy(update={"mode": m}), "none") for m in get_args(ir.MaskMode)},
    "inverted": (ELLIPSE.model_copy(update={"inverted": True}), "add"), "feather": (ELLIPSE.model_copy(update={"feather": 0.2}), "add"),
    "expansion": (ELLIPSE.model_copy(update={"expansion": -0.1}), "add"), "opacity": (ELLIPSE.model_copy(update={"opacity": 0.5}), "add"),
}


BLEND_OPACITY = 0.6  # Dissolve (random dither) does nothing at full opacity, so the blend cases run at 60 %


def layer_template(*, blend: str = "normal", masks: list[ir.Mask] | None = None, opacity: float = 1.0) -> ir.Template:
    """A full-frame orange layer over the slots for the effect's frames: something above to blend or mask, and the shot below."""
    t = template()
    t.layers = [ir.Layer(id="l01", kind="shape_mask", start=EFFECT[0], end=EFFECT[1], bg="#FF8000", blend=blend, masks=masks or [],
                         keys=[ir.Key(frame=EFFECT[0], box=ir.Box(x=0, y=0, w=1, h=1), opacity=opacity)])]
    return t


def slot_mask_template(mask: ir.Mask | None) -> ir.Template:
    t = template()
    t.slots[0].masks = [mask] if mask else []
    return t


def case_blend(mode: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    """A blend mode must change the layer's picture against Normal inside the layer's frames and nowhere else."""
    row = {"field": "blend", "id": mode, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(layer_template(blend=mode, opacity=BLEND_OPACITY), fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), *EFFECT, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


def case_mask(id_: str, work: Path, refs: dict[str, np.ndarray], fill: Path) -> dict:
    """A mask on the first slot must change that shot against `ref` (no mask, or the plain ellipse) and leave the rest alone;
    mode none must leave the shot alone."""
    row = {"field": "mask", "id": id_, "writes": False, "renders": None, "note": ""}
    mask, ref = MASK_VARIANTS[id_]
    try:
        frames = render(project(slot_mask_template(mask), fill), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, refs[ref]), 0, CUT, outside=True)
    if id_ == "mode=none":
        return row | {"writes": True, "renders": not ok and float(diff(frames, refs["none"])[:CUT].max()) < SAME, "note": note + "; must equal the unmasked shot"}
    return row | {"writes": True, "renders": ok, "note": note}


def case_layer_mask(work: Path, fill: Path) -> dict:
    row = {"field": "mask", "id": "on_layer", "writes": False, "renders": None, "note": ""}
    try:
        plain = render(project(layer_template(), fill), work / "plain")
        frames = render(project(layer_template(masks=[ELLIPSE]), fill), work / "masked")
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, plain), *EFFECT, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


def case_effect_mask(work: Path, base: np.ndarray, fill: Path) -> dict:
    """A blur with a mask must differ from no effect (inside the shape) and from the blur with no mask (outside it)."""
    row = {"field": "mask", "id": "on_effect", "writes": False, "renders": None, "note": ""}
    try:
        full = render(project(effect_template("gaussian_blur", params={"blurriness": 40.0}), fill), work / "full")
        t = effect_template("gaussian_blur", params={"blurriness": 40.0})
        t.effects[0].masks = [ELLIPSE]
        frames = render(project(t, fill), work / "masked")
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok1, n1 = judge(diff(frames, base), *EFFECT, outside=True, changed=THIN)
    ok2, n2 = judge(diff(frames, full), *EFFECT, outside=True, changed=THIN)
    return row | {"writes": True, "renders": ok1 and ok2, "note": f"against no effect: {n1}; against the unmasked blur: {n2}"}


STYLE_TEXT = "Hello wOrld\nsecond line"  # two lines of mixed case, so caps, leading and underline have something to change
TEXT_STYLE_VARIANTS: dict[str, tuple[dict, str]] = {  # id -> (style fields, what it is compared with: "plain", "gradient" or "shadow" style)
    "outline": ({"outline": "#FF0000", "outline_w": 0.012}, "plain"), "box": ({"box": "#0000FF"}, "plain"),
    "gradient": ({"gradient": ["#FF0000", "#0000FF"]}, "plain"), "gradient_angle": ({"gradient": ["#FF0000", "#0000FF"], "gradient_angle": 90.0}, "gradient"),
    "shadow": ({"shadow": True}, "plain"), "shadow_color": ({"shadow": True, "shadow_color": "#FF0000"}, "shadow"),
    # shadow_distance 0.1 is 48 px at the test size, against FilmCraft's own 10
    "shadow_distance": ({"shadow": True, "shadow_distance": 0.1}, "shadow"), "shadow_blur": ({"shadow": True, "shadow_blur": 0.002}, "shadow"),
    "caps_all": ({"caps": "all"}, "plain"), "caps_small": ({"caps": "small"}, "plain"), "tracking": ({"tracking": 200.0}, "plain"),
    "leading": ({"leading": 0.05}, "plain"), "underline": ({"underline": True}, "plain"),
    # C5d: against the plain outline, the plain box and the plain shadow they extend
    "outline2": ({"outline": "#FF0000", "outline_w": 0.012, "outline2": "#00FF00", "outline2_w": 0.024}, "outline"),
    "box_opacity": ({"box": "#0000FF", "box_opacity": 0.4}, "box"), "box_size": ({"box": "#0000FF", "box_size": 0.03}, "box"),
    "box_radius": ({"box": "#0000FF", "box_size": 0.05, "box_radius": 0.3}, "boxpad"), "shadow_opacity": ({"shadow": True, "shadow_opacity": 0.3}, "shadow"),
    "baseline_shift": ({"baseline_shift": 0.03}, "plain"), "italic": ({"italic": True}, "plain"), "vertical": ({"vertical": True}, "plain"),
    "bold": ({"bold": True}, "plain"),  # C8
}
STYLE_REFS = {"plain": {}, "gradient": {"gradient": ["#FF0000", "#0000FF"]}, "shadow": {"shadow": True}, "outline": {"outline": "#FF0000", "outline_w": 0.012},
              "box": {"box": "#0000FF"}, "boxpad": {"box": "#0000FF", "box_size": 0.05}}


def styled_text_template(**style) -> ir.Template:
    t = template()
    t.texts = [ir.TextEvent(id="t01", start=0, end=N, text=STYLE_TEXT, keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.3, w=0.8, h=0.35))],
                            style=ir.TextStyle(size=0.07, **style))]
    return t


def tint_cube(path: Path) -> Path:
    """A 2x2x2 3D LUT that keeps red and cuts green and blue to 30 %: any picture turns red."""
    pts = [(r, g * 0.3, b * 0.3) for b in (0, 1) for g in (0, 1) for r in (0, 1)]  # .cube order: red varies fastest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(chr(10).join(["LUT_3D_SIZE 2", *(f"{r} {g} {b}" for r, g, b in pts)]), encoding="utf-8")
    return path


def case_lut(work: Path, base: np.ndarray, fill: Path) -> dict:
    """A Color Grading effect with a LUT file must change the picture inside its frames and nowhere else."""
    row = {"field": "lut", "id": "cube", "writes": False, "renders": None, "note": ""}
    try:
        t = effect_template("lumetri", params={"input_lut": str(tint_cube(work / "tint.cube"))})
        frames = render(project(t, fill), work / "r")
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), *EFFECT, outside=True)
    return row | {"writes": True, "renders": ok, "note": note}


def case_font(name: str, work: Path, inter: np.ndarray) -> dict:
    """A text in this font must differ from the same text in Inter, which FilmCraft falls back to when it cannot find a family."""
    row = {"field": "font", "id": name, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(styled_text_template(font=name)), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, inter), 0, N, outside=False, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note + "; against Inter"}


def case_text_style(id_: str, work: Path, refs: dict[str, np.ndarray]) -> dict:
    """A text style part must change the text against the same text without it, in the text's frames, and nowhere else is not
    asked (the text runs the whole reel)."""
    row = {"field": "text_style", "id": id_, "writes": False, "renders": None, "note": ""}
    style, ref = TEXT_STYLE_VARIANTS[id_]
    try:
        frames = render(project(styled_text_template(**style)), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, refs[ref]), 0, N, outside=False, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note}


GRAD = ["#FF0000", "#0000FF"]
SHAPE_STYLE_VARIANTS: dict[str, tuple[dict, str]] = {  # id -> (shape style fields, what it is compared with: "plain", "polygon", "gradient" or "shadow")
    "form=ellipse": ({"form": "ellipse"}, "plain"), "form=polygon": ({"form": "polygon", "sides": 6}, "plain"), "sides": ({"form": "polygon", "sides": 3}, "polygon"),
    "fill": ({"fill": "#FF0000"}, "plain"), "gradient": ({"gradient": GRAD}, "plain"), "gradient_angle": ({"gradient": GRAD, "gradient_angle": 90.0}, "gradient"),
    "stroke": ({"stroke": "#FF0000", "stroke_w": 0.01}, "plain"), "shadow": ({"shadow": True}, "plain"),
    "shadow_color": ({"shadow": True, "shadow_color": "#FF0000"}, "shadow"), "shadow_distance": ({"shadow": True, "shadow_distance": 0.05}, "shadow"),
}
SHAPE_REFS = {"plain": {}, "polygon": {"form": "polygon", "sides": 6}, "gradient": {"gradient": GRAD}, "shadow": {"shadow": True}}


def shape_style_template(**style) -> ir.Template:
    t = template()
    t.overlays = [ir.Overlay(id="o01", kind="shape", start=0, end=N, keys=[ir.Key(frame=0, box=ir.Box(x=0.2, y=0.3, w=0.6, h=0.3))],
                             style=ir.ShapeStyle(**style) if style else None)]
    return t


def case_shape_style(id_: str, work: Path, refs: dict[str, np.ndarray]) -> dict:
    """A shape style part must change the shape against the same shape without it."""
    row = {"field": "shape_style", "id": id_, "writes": False, "renders": None, "note": ""}
    style, ref = SHAPE_STYLE_VARIANTS[id_]
    try:
        frames = render(project(shape_style_template(**style)), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, refs[ref]), 0, N, outside=False, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note}


CAPTION_VARIANTS: dict[str, tuple[dict, str | None]] = {  # id -> (caption style fields, what it is compared with: None = no caption, "plain" = the plain caption)
    "caption_track": ({}, None), "caption_box": ({"box": "#0000FF"}, "plain"), "caption_outline": ({"outline": "#FF0000", "outline_w": 0.004}, "plain"),
    "caption_anchor": ({"anchor": "top"}, "plain"), "caption_align": ({"align": "left"}, "plain"),
}


def caption_template(**style) -> ir.Template:
    t = template()
    t.captions = [ir.CaptionTrack(id="c01", captions=[ir.Caption(start=EFFECT[0], end=EFFECT[1], text="HELLO WORLD")], style=ir.CaptionStyle(**style))]
    return t


def case_caption(id_: str, work: Path, refs: dict[str, np.ndarray]) -> dict:
    """A caption (burned in at export) must change the frames of its window against what it is compared with, and no others."""
    row = {"field": "caption", "id": id_, "writes": False, "renders": None, "note": ""}
    style, ref = CAPTION_VARIANTS[id_]
    try:
        frames = render(project(caption_template(**style)), work, {"burnCaptions": True})
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, refs[ref or "none"]), *EFFECT, outside=True, changed=THIN)
    return row | {"writes": True, "renders": ok, "note": note}


EASE_KINDS = list(get_args(ir.Interp))
EASE_WINDOW = (13, 37)  # frames inside the move where the kinds differ; the first and last keys coincide


def ease_template(ease: str | None) -> ir.Template:
    """A bar that slides right and back over frames 10 to 40 on three keys, the first two leaving with `ease`; None is a still bar."""
    t = template()
    box = lambda x: ir.Box(x=x, y=0.4, w=0.3, h=0.1)  # noqa: E731
    keys = [ir.Key(frame=10, box=box(0.05))] if ease is None else [ir.Key(frame=10, box=box(0.05), ease=ease), ir.Key(frame=25, box=box(0.65), ease=ease),
                                                                    ir.Key(frame=40, box=box(0.05))]
    t.overlays = [ir.Overlay(id="o01", kind="shape", start=10, end=40, keys=keys)]
    return t


def case_ease(kind: str, work: Path, refs: dict[str, np.ndarray]) -> dict:
    """A kind must move the bar differently from Linear mid-move; Linear must move it at all (against the still bar)."""
    row = {"field": "key_ease", "id": kind, "writes": False, "renders": None, "note": ""}
    try:
        frames = render(project(ease_template(kind)), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, refs["still"] if kind == "linear" else refs["linear"]), *EASE_WINDOW, outside=False, changed=THIN)  # a small bar: thin changes
    return row | {"writes": True, "renders": ok, "note": note + ("; against the still bar" if kind == "linear" else "; against linear")}


def case_key(id_: str, work: Path, green: Path, plain: np.ndarray) -> dict:
    """A key written by a template must turn the green corner of a green field into something else inside its frames, and leave it
    green outside them. (The slots are the lowest track, so the keyed area shows black.)"""
    row = {"field": "key", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        keyed = render(project(effect_template(id_, params=KEY_SHOWN[id_]), green), work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    px = lambda a, f: float(a[f, 4, 4, 1])  # noqa: E731  green channel of the corner pixel
    inside, outside = px(keyed, 25), px(keyed, 5)
    return row | {"writes": True, "renders": px(plain, 25) > 200 and inside < 100 and outside > 200,
                  "note": f"corner green {inside:.0f} inside (unkeyed {px(plain, 25):.0f}), {outside:.0f} outside"}


def measure_compose(root: Path, jobs: int) -> list[dict]:
    fill = fill_clip(root)
    rows: list[dict] = []
    from tools import engine_structural as st  # it imports this module
    green = st.green_clip(root / "green")
    plain_green = render(project(template(), green), root / "green_plain")
    rows += [case_key(i, root / f"key_{i}", green, plain_green) for i in KEY_SHOWN]
    with ThreadPoolExecutor(jobs) as ex:
        refs_e = {"still": render(project(ease_template(None)), root / "ease_still"), "linear": render(project(ease_template("linear")), root / "ease_linear")}
        rows += list(ex.map(lambda k: case_ease(k, root / f"ease_{k}", refs_e), EASE_KINDS))
        refs_t = {k: render(project(styled_text_template(**s)), root / f"tstyle_{k}") for k, s in STYLE_REFS.items()}
        rows += list(ex.map(lambda i: case_text_style(i, root / f"ts_{i}", refs_t), TEXT_STYLE_VARIANTS))
        rows.append(case_lut(root / "lut", render(project(template(), fill), root / "lut_base"), fill))
        inter = render(project(styled_text_template(font="Inter")), root / "font_inter")
        rows += list(ex.map(lambda f: case_font(f, root / f"font_{f}", inter), fb.FONT_CASES))
        refs_c = {"none": render(project(template()), root / "cap_none"), "plain": render(project(caption_template()), root / "cap_plain", {"burnCaptions": True})}
        rows += list(ex.map(lambda i: case_caption(i, root / f"cap_{i}", refs_c), CAPTION_VARIANTS))
        refs_s = {k: render(project(shape_style_template(**s)), root / f"sstyle_{k}") for k, s in SHAPE_REFS.items()}
        rows += list(ex.map(lambda i: case_shape_style(i, root / f"ss_{i}", refs_s), SHAPE_STYLE_VARIANTS))
        base = render(project(layer_template(opacity=BLEND_OPACITY), fill), root / "blend_base")
        rows += list(ex.map(lambda m: case_blend(m, root / f"blend_{m}", base, fill), BLEND_MODES))
        refs = {"none": render(project(slot_mask_template(None), fill), root / "mask_none"),
                "add": render(project(slot_mask_template(ELLIPSE), fill), root / "mask_add")}
        rows += list(ex.map(lambda i: case_mask(i, root / f"mask_{i}", refs, fill), MASK_VARIANTS))
    rows.append(case_layer_mask(root / "mask_layer", fill))
    rows.append(case_effect_mask(root / "mask_effect", render(project(template(), fill), root / "mask_effect_base"), fill))
    return rows


GRADE_SKIP = {"basic_on", "creative_on", "curves_on", "wheels_on", "hsl_on", "vignette_on"}  # the switches: each setting turns its own on first
GRADE_KINDS = {"float", "angle", "bool", "choice", "color", "curve", "wheel", "point"}  # C5d: curves, wheels and points have a template form
# Settings measured to change nothing on the test clip (2026-11-24): the HDR ones need an HDR sequence, two HSL ones are too subtle.
# They stay in the table as renders false; the per-id render test does not insist they draw.
GRADE_FLAT = {"lumetri.hdr_white", "lumetri.hdr_specular", "lumetri.curves_hdr_range", "lumetri.hsl_hue", "lumetri.hsl_denoise"}


def _plain(p: dict, kind: str = ""):
    """A FilmCraft parameter value (the P(...) form the sweeps in tools/engine_structural.py build) as a template writes it."""
    v = next(iter(p["value"].values()))
    if kind == "point":
        return [v["x"] / W, v["y"] / H]
    if kind == "wheel":
        return [v["x"], v["y"]]
    if kind == "curve":
        return v
    return "#%02X%02X%02X" % tuple(round(c * 255) for c in v[:3]) if isinstance(v, list) else v


def setting_tasks(effect: str = "lumetri") -> list[tuple[str, dict, list[tuple[str, dict]]]]:
    """(row id, settings on first, [(label, template params)]) for each setting of `effect` a template can write. Built from the
    checked-in parameter catalogue, so the ids are known without FilmCraft; the settings tried are those of the raw sweep. Color
    Grading has its switches and its skip list; every other effect starts from its defaults."""
    from tools import engine_structural as st  # it imports this module
    infos = [i for i in fb.effect_catalogue()[effect].values() if i["type"] in GRADE_KINDS]
    kinds = {i["id"]: i["type"] for i in infos}
    lumetri = effect == "lumetri"
    return [(id_, {k: _plain(v) for k, v in on.items()}, [(lab, {k: _plain(v, kinds.get(k, "")) for k, v in p.items()}) for lab, p in cands])
            for id_, on, cands in st.tasks_for(effect, infos, st.lumetri_toggles if lumetri else (lambda pid: {}), GRADE_SKIP if lumetri else frozenset())]


def grade_tasks():
    return setting_tasks("lumetri")


def more_tasks(effect: str, missed: set[str]) -> list[tuple[str, dict, list[tuple[str, dict]]]]:
    """Other values for the FilmCraft settings of `effect` whose first value drew nothing (`missed`: row ids): the ends of the range, its
    middle, zero, one; other colours; the frame's corners. A bool or a choice already had every value, so it gets none."""
    out = []
    for info in fb.effect_catalogue()[effect].values():
        id_ = f"{effect}.{info['id']}"
        if id_ not in missed:
            continue
        lo, hi, d = info.get("min"), info.get("max"), next(iter(info["default"].values()), None) if isinstance(info.get("default"), dict) else None
        kind = info["type"]
        if kind in ("float", "angle"):
            vals = [v for v in (hi, lo, None if lo is None or hi is None else (lo + hi) / 2, 0.0, 1.0, 100.0) if v is not None and v != d]
            cands = [(f"{info['id']}={v:g}", {info["id"]: v}) for v in dict.fromkeys(vals)][:MORE_VALUES]
        elif kind == "color":
            cands = [(f"{info['id']}={c}", {info["id"]: c}) for c in ("#00FF00", "#FFFFFF", "#000000", "#FF0000", "#0000FF")][:MORE_VALUES]
        elif kind == "point":
            cands = [(f"{info['id']}={p}", {info["id"]: list(p)}) for p in ((0.1, 0.1), (0.9, 0.9), (0.5, 0.1), (0.1, 0.9))][:MORE_VALUES]
        else:
            continue
        out.append((id_, {}, cands))
    return out


MORE_VALUES = 5  # extra values tried per setting; the first value is already in the row


def measure_more(root: Path, jobs: int, rows: list[dict]) -> list[dict]:
    """The `via: sweep` FilmCraft rows that drew nothing, tried again with more values; a row that now draws replaces the old one."""
    from tools import engine_structural as st
    fill = fill_clip(root)
    missed = {r["id"] for r in rows if r["renders"] is False and r["engine"] == "fc"}
    done = []
    for eff in sorted({i.split(".")[0] for i in missed}):
        tasks = more_tasks(eff, missed)
        if tasks:
            done += st.sweep("effect_param", tasks, lambda on, eff=eff: project(effect_template(eff, params=on), fill), EFFECT,
                             root / f"more_{eff}", jobs, changed=THIN)
    return [r for r in done if r["renders"]]


def setting_effects() -> list[str]:
    """The FilmCraft effects whose settings the sweep measures (Color Grading has its own switches, handled in setting_tasks)."""
    return [e for e in real(ir.EffectType) if not e.startswith("ec.") and e in fb.effect_catalogue() and e != "lumetri"]


def measure_grade(root: Path, jobs: int) -> list[dict]:
    """Each Color Grading setting, written by a template through the converter, against the grade with only its switch on."""
    return measure_settings(root, jobs, ["lumetri"])


def measure_settings(root: Path, jobs: int, effects: list[str] | None = None) -> list[dict]:
    """Each setting of each FilmCraft effect, written by a template through the converter, against the same effect at its defaults
    (Color Grading: with only its switch on). One sweep per effect, so a stopped run loses one effect's rows, not all of them."""
    from tools import engine_structural as st
    fill = fill_clip(root)
    todo = effects or setting_effects()
    rows = []
    for eff in todo:
        tasks = setting_tasks(eff)
        if tasks:
            rows += st.sweep("effect_param", tasks, lambda on, eff=eff: project(effect_template(eff, params=on), fill), EFFECT,
                             root / f"set_{eff}", jobs, changed=THIN)
    return rows


NO_OVERLAY = ("sticker", "emoji", "logo")  # no licensed picture to draw them with


def measure_ec(root: Path, jobs: int) -> list[dict]:
    """Text presets, generated looks and overlays. Overlays need no EffectCraft; the rest is not measured without it."""
    rows = []
    with ThreadPoolExecutor(jobs) as ex:
        base = render(project(template()), root / "base_o")
        rows += list(ex.map(lambda k: case_overlay(k, root / f"o_{k}", base), [k for k in real(ir.OverlayKind) if k not in (*NO_OVERLAY, "picture")]))
        rows += not_measured("overlay", NO_OVERLAY, "no licensed source for the picture")
        names = [i for i in real(ir.TextAnim) if i != "none"]
        if ec.available():
            plain = decode_rgba(ec.text_clip(text_event(), W, H, True, "HELLO", root / "ec"))
            rows += list(ex.map(lambda i: case_text_preset(i, root / "ec", plain), names))
            rows += list(ex.map(lambda i: case_ec_generator(i, root / "ec"), ec.GENERATORS))
            rows.append(case_cutout(root / "cutout"))
            rows += list(ex.map(lambda i: case_text_behavior(i, root / "ec", plain), [b for b in get_args(ir.TextBehavior) if b != "none"]))
            (root / "fill_ec").mkdir(parents=True, exist_ok=True)
            fill = fill_clip(root / "fill_ec")
            base_fill = render_export(template(), fill, root / "base_ec")  # the same path as the cases: render() encodes differently (GPU vs default, 2.4 apart)
            rows += list(ex.map(lambda i: case_ec_filter(i, root / f"f_{i}", base_fill, fill), ec.FILTERS))
        else:
            rows += not_measured("text_preset", names, "EffectCraft not available")
            rows += not_measured("effect", ec.GENERATORS + ec.FILTERS, "EffectCraft not available")
    return rows


ONLY: set[str] = set()  # --only effect,effect: measure just these effects' settings


def measure_ec_filters(ids: list[str], root: Path, jobs: int) -> list[dict]:
    """The converter rows of just these EffectCraft filters (case_ec_filter on the moving test clip, the same base as measure_ec): C11 brings in 58 at once."""
    (root / "fill_ec").mkdir(parents=True, exist_ok=True)
    fill = fill_clip(root / "fill_ec")
    base_fill = render_export(template(), fill, root / "base_ec")
    with ThreadPoolExecutor(jobs) as ex:
        return list(ex.map(lambda i: case_ec_filter(i, root / f"f_{i}", base_fill, fill), ids))


def main() -> None:
    args = sys.argv[1:]
    if "--only" in args:
        ONLY.update(args[args.index("--only") + 1].split(","))
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    if "--ec-filters" in args:  # C11: only these filters' converter rows; a row that draws replaces the raw row with its key
        ids = args[args.index("--ec-filters") + 1].split(",")
        rows = measure_ec_filters(ids, Path(tempfile.mkdtemp(prefix="rc_ecf_")), jobs)
        capfile.write(rows, "converter", drop=lambda r: r["field"] == "effect" and r["id"] in ids)
        print(f"{sum(r['renders'] is True for r in rows)} draw, {sum(r['renders'] is False for r in rows)} do not, of {len(rows)}")
        for r in rows:
            print(f"  {r['id']}: {r['renders']} | {r['note'][:110]}")
        return
    which = next((a for a in args if a in ("transition", "param", "effect", "motion", "grade", "settings", "more", "compose", "generators", "ec", "all")), "all")
    rows = run(which, jobs)
    mine = {"transition": {"transition"}, "param": {"transition_param"}, "effect": {"effect", "effect_strength"}, "grade": {"effect_param"}, "settings": {"effect_param"},
            "compose": {"blend", "mask", "text_style", "shape_style", "key_ease", "key", "caption", "font", "lut"},
            "motion": set(MOTION) | {"layer", "tiles", "crop", "slow_motion", "fit"}, "ec": {"text_preset", "overlay", "effect", "cutout", "text_behavior"}}.get(which, set())
    ours = lambda r: r["field"] in mine and (which not in ("effect", "ec") or r["field"] != "effect" or r["id"].startswith("ec.") == (which == "ec"))  # noqa: E731
    if which in ("grade", "settings"):  # the two share the field: Color Grading is "lumetri.*", the other effects' settings the rest
        ours = lambda r: r["field"] == "effect_param" and r["engine"] == "fc" and r["id"].startswith("lumetri.") == (which == "grade") and (not ONLY or r["id"].split(".")[0] in ONLY)  # noqa: E731
    if which == "generators":
        ours = lambda r: r["field"] == "effect" and r["id"] in ec.GENERATORS  # noqa: E731
    sweep = [r for r in rows if r["field"] == "effect_param" and not r["id"].startswith("lumetri.")]  # one setting of any other effect: via "sweep"
    rows = [r for r in rows if r not in sweep]
    if which == "more":
        capfile.write(sweep, "sweep")  # a row that draws now replaces the one that did not (same key)
    if which in ("settings", "all"):
        capfile.write(sweep, "sweep", drop=lambda r: r["field"] == "effect_param" and r["engine"] == "fc" and (not ONLY or r["id"].split(".")[0] in ONLY))
    if which not in ("settings", "more"):
        capfile.write(rows, "converter", drop=(lambda r: True) if which == "all" else ours)  # the raw rows (tools/engine_check.py) are never dropped here
    for fld in sorted({r["field"] for r in rows + sweep}):
        sub = [r for r in rows + sweep if r["field"] == fld]
        print(f"{fld}: {sum(r["renders"] is True for r in sub)} render, {sum(r["renders"] is False for r in sub)} do not, "
              f"{sum(r["renders"] is None for r in sub)} not measured, of {len(sub)}")


if __name__ == "__main__":
    main()
