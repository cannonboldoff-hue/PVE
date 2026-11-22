"""Measure which vocabulary ids a headless `filmcraft-cli export` really draws, through the converter.

    .venv\\Scripts\\python -m tools.render_check [-j 3] [transition|param|effect|motion|ec|all]

Each case is a tiny template (270x480, 60 frames) turned into a project by app/convert.py, exported, decoded with
FFmpeg and compared with the same template without the field. Writes docs/capability.json, one row per id:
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
    found = sorted((ROOT / "tools-bin" / "filmcraft").glob("*/filmcraft-cli.exe"))
    if not found:
        raise FileNotFoundError("tools-bin/filmcraft/*/filmcraft-cli.exe")
    return found[-1]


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


def render(p: dict, work: Path) -> np.ndarray:
    """Export the project and decode it to an (n, h, w, 3) uint8 array."""
    work.mkdir(parents=True, exist_ok=True)
    proj, out = work / "p.fcproj", work / "out.mp4"
    proj.write_text(json.dumps(p, separators=(",", ":")), encoding="utf-8")
    r = subprocess.run([str(cli()), "--project", str(proj), "export", str(out), "--no-audio"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    if r.returncode or not out.exists():
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:300] if (r.stderr or r.stdout).strip() else "export failed")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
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


def effect_template(id_: str, strength: float = 1.0) -> ir.Template:
    t = template()
    t.effects = [ir.Effect(id="e01", type=id_, start=EFFECT[0], end=EFFECT[1], strength=strength)]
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
            rows.append(case_layer_rotation(root / "lr"))
            rows.append(case_tiles(root / "tiles"))
    if which in ("ec", "all"):
        rows += measure_ec(root, jobs)
    return rows


NO_OVERLAY = ("sticker", "emoji", "logo")  # no licensed picture to draw them with
FILTERS = [i for i in real(ir.EffectType) if i.startswith("ec.") and i not in ec.GENERATORS]


def measure_ec(root: Path, jobs: int) -> list[dict]:
    """Text presets, generated looks and overlays. Overlays need no EffectCraft; the rest is not measured without it."""
    rows = []
    with ThreadPoolExecutor(jobs) as ex:
        base = render(project(template()), root / "base_o")
        rows += list(ex.map(lambda k: case_overlay(k, root / f"o_{k}", base), [k for k in real(ir.OverlayKind) if k not in NO_OVERLAY]))
        rows += not_measured("overlay", NO_OVERLAY, "no licensed source for the picture")
        names = [i for i in real(ir.TextAnim) if i != "none"]
        if ec.available():
            plain = decode_rgba(ec.text_clip(text_event(), W, H, True, "HELLO", root / "ec"))
            rows += list(ex.map(lambda i: case_text_preset(i, root / "ec", plain), names))
            rows += list(ex.map(lambda i: case_ec_generator(i, root / "ec"), ec.GENERATORS))
        else:
            rows += not_measured("text_preset", names, "EffectCraft not available")
            rows += not_measured("effect", ec.GENERATORS, "EffectCraft not available")
    rows += not_measured("effect", FILTERS, "a filter: needs the shot under it")
    return rows


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    which = next((a for a in args if a in ("transition", "param", "effect", "motion", "ec", "all")), "all")
    rows = run(which, jobs)
    old = json.loads(CAPABILITY.read_text(encoding="utf-8")) if CAPABILITY.exists() and which != "all" else []
    mine = {"transition": {"transition"}, "param": {"transition_param"}, "effect": {"effect", "effect_strength"},
            "motion": set(MOTION) | {"layer", "tiles"}, "ec": {"text_preset", "overlay", "effect"}}.get(which, set())
    ours = lambda r: r["field"] in mine and (which not in ("effect", "ec") or r["field"] != "effect" or r["id"].startswith("ec.") == (which == "ec"))  # noqa: E731
    keep = [r for r in old if not ours(r)]
    CAPABILITY.write_text(json.dumps(keep + rows, indent=1) + "\n", encoding="utf-8")
    for fld in sorted({r["field"] for r in rows}):
        sub = [r for r in rows if r["field"] == fld]
        print(f"{fld}: {sum(r["renders"] is True for r in sub)} render, {sum(r["renders"] is False for r in sub)} do not, "
              f"{sum(r["renders"] is None for r in sub)} not measured, of {len(sub)}")


if __name__ == "__main__":
    main()
