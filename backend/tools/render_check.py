"""Phase 0 measure: which vocabulary ids does a headless `filmcraft-cli export` really draw?

    .venv\\Scripts\\python -m tools.render_check [-j 3] [transition|param|effect|motion|all]

Each case is a tiny project (270x480, 60 frames) written with the bridge, then a field is added the way FilmCraft's
own format holds it (track.rs / effect.rs). The case is exported, decoded with FFmpeg and compared with the same
project without the field. Writes docs/capability.json, one row per id:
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
from app import ir  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CAPABILITY = ROOT / "docs" / "capability.json"
W, H, N = 270, 480, 60  # small and short: a case renders in seconds
CUT, HALF = 30, 9  # the cut frame and half of the transition window (window = 21..39)
CHANGED = 2.0  # mean abs pixel diff (0..255) above which a frame counts as drawn differently; h264 noise is below 1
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
    """The converter's project (seeded colours, a third of the wheel apart), or with each slot's matte swapped for `fill`
    (a moving test clip). The check writes the field under test into it by hand until the converter does."""
    p, _ = fb.to_project(t)
    if fill:
        info = fb.probe(fill)
        new = p["next_id"]
        p["next_id"] = new + 1
        p["items"][str(new)] = {"id": new, "name": fill.name, "label": "Iris", "kind": {"Media": {
            "media": {"File": {"path": str(fill.resolve())}}, "info": info,
            "interpret": {"frame_rate": None, "par": None, "ignore_alpha": False, "invert_alpha": False},
            "mark_in": None, "mark_out": None, "markers": [], "offline": False, "proxy": None}}}
        p["root"]["children"][0]["Bin"]["children"].append({"Item": new})
        for c in slots_track(p)["items"]:
            c["item"] = new
    return p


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


def judge(d: np.ndarray, lo: int, hi: int, outside: bool) -> tuple[bool, str]:
    inside = float(d[lo:hi].max()) if len(d) >= hi else 0.0
    out = float(np.delete(d, range(lo, hi)).max()) if outside and len(d) > hi else 0.0
    ok = inside > CHANGED and out < SAME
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


# Effects whose defaults do nothing (blur 0, contrast 0 ...): the case sets one visible value, as a template's params would.
STRONG = {
    "gaussian_blur": {"blurriness": fb.P("Float", 40.0)},
    "directional_blur": {"length": fb.P("Float", 20.0)},
    "channel_blur": {"red": fb.P("Float", 60.0)},
    "brightness_contrast": {"brightness": fb.P("Float", 50.0)},
    "lens_distortion": {"curvature": fb.P("Float", 80.0)},
    "spherize": {"radius": fb.P("Float", 120.0), "center": fb.P("Vec2", {"x": W / 2, "y": H / 2})},
    "posterize": {"levels": fb.P("Float", 3.0)},
    "noise": {"amount": fb.P("Float", 60.0)},
    "rotate_3d": {"rot_y": fb.P("Float", 45.0)},
}


def case_effect(id_: str, work: Path, base: np.ndarray, fill: Path) -> dict:
    row = {"field": "effect", "id": id_, "writes": False, "renders": None, "note": ""}
    try:
        p = project(template(), fill)
        slots_track(p)["items"][0]["effects"].append({"effect": id_, "enabled": True, "params": STRONG.get(id_, {})})
        frames = render(p, work)
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), 0, CUT, outside=False)
    return row | {"writes": True, "renders": ok, "note": note}


MOTION = {  # field -> how to set it on slot 1's clip
    "speed": lambda c: c.update(speed=2.0),
    "reverse": lambda c: c.update(reverse=True),
    "freeze": lambda c: c.update(frame_hold=fb.tk(15)),
    "camera": lambda c: c["effects"][0]["params"].update(scale={"value": {"Float": 100.0}, "keyframes": [
        {"time": 0, "value": {"Float": 100.0}, "interp": "Linear"},
        {"time": fb.tk(CUT), "value": {"Float": 160.0}, "interp": "Linear"}]}),
}


def case_motion(field: str, work: Path, fill: Path) -> dict:
    row = {"field": field, "id": field, "writes": False, "renders": None, "note": ""}
    try:
        base_p = project(template(), fill)
        slots_track(base_p)["items"][0]["source_in"] = fb.tk(30)  # room to play backwards and to speed up
        p = json.loads(json.dumps(base_p))
        MOTION[field](slots_track(p)["items"][0])
        frames, base = render(p, work / "v"), render(base_p, work / "b")
    except Exception as e:
        return row | {"note": f"{type(e).__name__}: {e}"}
    ok, note = judge(diff(frames, base), 0, CUT, outside=False)
    return row | {"writes": True, "renders": ok, "note": note}


def not_measured(field: str, ids) -> list[dict]:
    return [{"field": field, "id": i, "writes": False, "renders": None, "note": "not measured"} for i in ids]


def real(vocab) -> list[str]:
    return [i for i in get_args(vocab) if i not in ("cut", "other")]


def run(which: str, jobs: int) -> list[dict]:
    root = Path(tempfile.mkdtemp(prefix="render_check_"))
    fill = fill_clip(root)
    rows: list[dict] = []
    with ThreadPoolExecutor(jobs) as ex:
        if which in ("transition", "all"):
            base = render(project(template()), root / "base_t")
            rows += list(ex.map(lambda i: case_transition(i, root / f"t_{i}", base), real(ir.TransitionType)))
        if which in ("param", "all"):
            rows += list(ex.map(lambda c: case_param(*c, root / f"p_{c[0]}_{c[1]}"), param_cases()))
        if which in ("effect", "all"):
            base = render(project(template(), fill), root / "base_e")
            fc = [i for i in real(ir.EffectType) if not i.startswith("ec.")]
            rows += list(ex.map(lambda i: case_effect(i, root / f"e_{i}", base, fill), fc))
            rows += not_measured("effect", [i for i in real(ir.EffectType) if i.startswith("ec.")])
        if which in ("motion", "all"):
            rows += list(ex.map(lambda f: case_motion(f, root / f"m_{f}", fill), MOTION))
    if which == "all":
        rows += not_measured("text_preset", [i for i in real(ir.TextAnim) if i != "none"])
        rows += not_measured("overlay", real(ir.OverlayKind))
        rows += not_measured("tiles", ["layout_boxes"])
    return rows


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    which = next((a for a in args if a in ("transition", "param", "effect", "motion", "all")), "all")
    rows = run(which, jobs)
    old = json.loads(CAPABILITY.read_text(encoding="utf-8")) if CAPABILITY.exists() and which != "all" else []
    mine = {"transition": {"transition"}, "param": {"transition_param"}, "effect": {"effect"}, "motion": set(MOTION)}.get(which, set())
    keep = [r for r in old if r["field"] not in mine]
    CAPABILITY.write_text(json.dumps(keep + rows, indent=1) + "\n", encoding="utf-8")
    for fld in sorted({r["field"] for r in rows}):
        sub = [r for r in rows if r["field"] == fld]
        print(f"{fld}: {sum(r["renders"] is True for r in sub)} render, {sum(r["renders"] is False for r in sub)} do not, "
              f"{sum(r["renders"] is None for r in sub)} not measured, of {len(sub)}")


if __name__ == "__main__":
    main()
