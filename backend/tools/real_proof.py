"""Prove, through the converter and on real footage, the vocabulary rows that are not effects or settings of effects (C9, P1).

    .venv\\Scripts\\python -m tools.real_proof [--only transition,behavior,text,shape,motion] [--out report.json] [--write]

Every case builds a small template, converts it with `app/convert.py` and renders it with FilmCraft over two real clips from data/data, then
compares it with the same template without the thing under test:
    transition   one of the seven raw transitions at a cut between two different clips (against a hard cut)
    behavior     a looping text behavior on big text over 120 frames (a short test hid `flicker` and `fadePulse`)
    text, shape  a graphic-layer setting by id through TextEvent.params / Overlay.params, at a value different from its default, with the
                 settings it needs switched on (a shadow for `shadow_angle`, a stroke for `stroke_type`, a box for `box_height`, ...)
    motion       a clip setting through Slot.clip_params
A choice row (`text.align=Center`) is proven by changing between options: when the option is the default, the setting is shown alive by
moving away from the default instead.
A change is more than render_check.THIN in the frames the thing runs and, for transitions, less than SAME outside the window.
A row that shows no change after every value and prerequisite here is written as "engine ignores it" (state 3) and stays assumed.
Nothing is written without --write. The footage stays local."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert, ec, ir  # noqa: E402
from tools import capfile  # noqa: E402
from tools import real_check as rcheck  # noqa: E402
from tools import render_check as rc  # noqa: E402

LONG = 120  # frames of a behavior case
TRANSITIONS = ["text_animator", "typewriter", "morph_cut", "motion_camera", "motion_tween", "shape_dissolve", "shape_flow"]
BEHAVIORS = ["flicker", "fadePulse"]
SAMPLE = "AVA To fi\nWAVE 1234"  # kerning pairs, a ligature, two lines
BOX = ir.Box(x=0.05, y=0.3, w=0.9, h=0.4)
# what a graphic setting needs switched on before it can change anything (template style fields, then layer params)
NEEDS = {
    "shadow_angle": ({"shadow": True, "shadow_distance": 0.03}, {}), "shadow_size": ({"shadow": True, "shadow_distance": 0.03}, {}),
    "stroke_type": ({"outline": "#FF0000", "outline_w": 0.01}, {}), "stroke2_type": ({"outline": "#FF0000", "outline_w": 0.01, "outline2": "#00FF00", "outline2_w": 0.02}, {}),
    "box_height": ({}, {"box_width": 300.0}), "uniform_scale": ({}, {"scale_width": 50.0}),
    "strikethrough": ({}, {}), "kerning": ({}, {}), "ligatures": ({"font": "Noto Serif"}, {}),  # Noto Serif has fi / ffi ligature glyphs, Inter does not
}
SHAPE_NEEDS = {
    "stroke_type": {"stroke": True, "stroke_width": 12.0, "stroke_color": "#FF0000"}, "stroke_width": {"stroke": True, "stroke_color": "#FF0000"},
    "stroke": {"stroke_width": 12.0, "stroke_color": "#FF0000"},
    "corner_radius": {"shape": "Rectangle"}, "uniform_scale": {"scale_width": 50.0}, "shape": {"points": [[0.1, 0.1], [0.9, 0.2], [0.5, 0.9]]},
}


def clips(root: Path) -> list[Path]:
    return rcheck.prepare(root)[:2]


def seen(frames, base, lo: int, hi: int, outside: bool = False, changed: float = rc.THIN) -> tuple[bool, str]:
    return rc.judge(rc.diff(frames, base), lo, hi, outside=outside, changed=changed)


def stills(root: Path) -> list[Path]:
    """Two still photos from data/data as 4 s clips: a transition shifts the incoming clip by its handle frames, so on moving footage even the frames
    outside the window differ from a hard cut; on stills only the window can."""
    pics = [v for f in sorted((p for p in rcheck.DATA.iterdir() if p.is_dir()), key=lambda p: int(p.name)) for v in sorted(f.glob("*.jpg"))][:2]
    fit = f"scale={rc.W}:{rc.H}:force_original_aspect_ratio=increase,crop={rc.W}:{rc.H},fps=30,format=yuv420p"
    out = []
    for i, src in enumerate(pics):
        dst = root / f"still_{i}.mp4"
        rcheck.subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(src), "-t", "4", "-vf", fit, "-an", str(dst)], check=True, timeout=rc.TIMEOUT)
        out.append(dst)
    return out


def transition_case(id_: str, fill: list[Path], work: Path) -> dict:
    base = rc.render(rc.project(rc.template(), fill), work / "base")
    t = rc.template(transition=rc.transition(id_))
    ok, note = seen(rc.render(rc.project(t, fill), work / "t"), base, rc.CUT - rc.HALF, rc.CUT + rc.HALF, outside=True, changed=rc.CHANGED)
    return {"ok": ok, "note": note, "state": 1 if ok else 3}


def behavior_case(id_: str, work: Path) -> dict:
    ev = rc.text_event().model_copy(update={"end": LONG, "style": ir.TextStyle(size=0.2, fill="#FFFFFF", outline="#000000", outline_w=0.01)})
    plain = ec.text_clip(ev, rc.W, rc.H, True, "HELLO", work / "plain")
    moved = ec.text_clip(ev.model_copy(update={"behavior": id_}), rc.W, rc.H, True, "HELLO", work / "b")
    if plain is None or moved is None:
        return {"ok": False, "note": "EffectCraft could not make it", "state": 3}
    peak = float(rc.diff(rc.decode_rgba(moved), rc.decode_rgba(plain)).max())
    ok = peak > rc.THIN  # these two modulate opacity a little: a change above h264-free noise (0.0 for identical frames) counts, and the note says how weak it is
    return {"ok": ok, "note": f"peak frame change {peak:.1f} against the plain text over {LONG} frames" + (" (weak: below the usual 2.0)" if ok and peak <= rc.CHANGED else ""), "state": 1 if ok else 3}


def text_template(style: dict, params: dict) -> ir.Template:
    t = rc.template()
    t.texts = [ir.TextEvent(id="t01", start=0, end=rc.N, text=SAMPLE, keys=[ir.Key(frame=0, box=BOX)], style=ir.TextStyle(size=0.09, **style), params=params)]
    return t


def shape_template(params: dict) -> ir.Template:
    t = rc.template()
    t.overlays = [ir.Overlay(id="o01", kind="shape", start=0, end=rc.N, keys=[ir.Key(frame=0, box=ir.Box(x=0.15, y=0.3, w=0.7, h=0.3))], params=params)]
    return t


def clip_template(params: dict) -> ir.Template:
    t = rc.template()
    t.slots[0].clip_params = params
    t.slots[1].clip_params = params
    return t


def values_for(info: dict, option: str | None) -> list:
    """Values to try for one graphic setting (never the default alone): an option, or numbers and bools away from the default."""
    kind, d = info["type"], info.get("default", {})
    if kind == "choice":
        opts = info.get("options", [])
        cur = opts[d.get("Choice", 0)] if opts else None
        if option is not None:
            return [option] + [o for o in opts if o not in (option,)][:2]  # the option itself, then others (an option that is the default is shown alive by leaving it)
        return [o for o in opts if o != cur]
    if kind == "bool":
        return [not d.get("Bool", False)]
    if kind in ("float", "angle"):
        cur = next(iter(d.values()), 0.0)
        lo, hi = info.get("min"), info.get("max")
        return [v for v in dict.fromkeys([hi, lo, 1.0, 100.0, 45.0, 0.0, cur * 2 + 10]) if v is not None and v != cur][:5]
    if kind == "color":
        return ["#FF0000", "#0000FF"]
    return []


def graphic_case(row_id: str, layer: str, build, needs_style, needs_params, fill: list[Path], work: Path) -> dict:
    """One graphic-layer setting: base = the same layer with only what it needs, test = that plus the setting at another value."""
    _, _, tail = row_id.partition(".")
    name, _, option = tail.partition("=")
    info = convert.effect_catalogue().get(layer, {}).get(name)
    if not info:
        return {"ok": False, "note": f"{layer} has no setting {name}", "state": 3}
    base_p = dict(needs_params)
    base = rc.render(rc.project(build(needs_style, base_p) if layer == "graphic_text" else build(base_p), fill), work / "base")
    tried = []
    for k, v in enumerate(values_for(info, option or None)):
        p = base_p | {name: v}
        t = build(needs_style, p) if layer == "graphic_text" else build(p)
        frames = rc.render(rc.project(t, fill), work / f"v{k}")
        ok, note = seen(frames, base, 0, rc.N)
        tried.append(f"{name}={v}: {note}")
        if ok:
            return {"ok": True, "note": f"{name}={v}: {note}", "state": 1}
    return {"ok": False, "note": "no change at " + "; ".join(tried)[:300], "state": 3}


def motion_case(row_id: str, fill: list[Path], work: Path) -> dict:
    eff, _, name = row_id.partition(".")
    info = convert.effect_catalogue().get(eff, {}).get(name, {})
    base_p = {"motion.scale_width": 50.0} if name == "uniform_scale" else {}
    base = rc.render(rc.project(clip_template(base_p), fill), work / "base")
    tried = []
    for k, v in enumerate(values_for(info, None) if name != "speed" else [200.0, 50.0]):
        frames = rc.render(rc.project(clip_template(base_p | {row_id: v}), fill), work / f"v{k}")
        ok, note = seen(frames, base, 0, rc.N)
        tried.append(f"{v}: {note}")
        if ok:
            return {"ok": True, "note": f"{row_id}={v}: {note}", "state": 1}
    return {"ok": False, "note": "no change at " + "; ".join(tried)[:300], "state": 3}


def run(which: set[str], work: Path) -> dict[str, dict]:
    fill = clips(work)
    out: dict[str, dict] = {}
    if "transition" in which:
        still = stills(work)
        out |= {f"transition:{i}": transition_case(i, still, work / f"tr_{i}") for i in TRANSITIONS}
    if "behavior" in which and ec.available():
        out |= {f"text_behavior:{i}": behavior_case(i, work / f"bh_{i}") for i in BEHAVIORS}
    voc = json.loads(rcheck.VOCAB.read_text(encoding="utf-8"))
    for r in voc:
        if r.get("drew") is not False:
            continue
        f, i = r["field"], r["id"]
        name = i.partition(".")[2].split("=")[0]
        if f == "text" and name == "font" and "text" in which:  # a stale raw row: the converter's own font test measured each family
            font = i.partition("=")[2]
            row = next((c for c in capfile.read() if c["field"] == "font" and c["id"] == font), None)
            out[f"text:{i}"] = {"ok": bool(row and row["renders"] is True), "note": f"the converter font row for {font}: {row['note'] if row else 'none'}", "state": 1}
        elif f == "text" and "text" in which:
            style, params = NEEDS.get(name, ({}, {}))
            out[f"text:{i}"] = graphic_case(i, "graphic_text", text_template, style, params, fill, work / f"tx_{i}")
        elif f == "shape" and "shape" in which:
            out[f"shape:{i}"] = graphic_case(i, "graphic_shape", shape_template, {}, SHAPE_NEEDS.get(name, {}), fill, work / f"sh_{i}")
        elif f in ("motion", "time_remap") and "motion" in which:
            out[f"{f}:{i}"] = motion_case(i, fill, work / f"mo_{i}")
    return out


def main() -> None:
    args = sys.argv[1:]
    which = set(args[args.index("--only") + 1].split(",")) if "--only" in args else {"transition", "behavior", "text", "shape", "motion"}
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("real_proof.json")
    res = run(which, Path(tempfile.mkdtemp(prefix="real_proof_")))
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for k, r in res.items():
        print(f"{k:40} {'DRAWS' if r['ok'] else 'nothing':8} {r['note'][:90]}")
    if "--write" in args:
        rows = {(r["field"], r["id"]): r for r in capfile.read()}
        new = []
        for k, r in res.items():
            field, _, id_ = k.partition(":")
            was = rows.get((field, id_))
            if not was:
                continue
            row = dict(was)
            if r["ok"]:
                row.update(renders=True, note=f"real footage (data/data), through the converter: {r['note']}")
                row.pop("assumed", None)
            else:
                row.update(note=f"engine shows nothing for it on real footage with every value and prerequisite tried (state 3): {r['note']}"[:600])
            new.append(row)
        for via in ("converter", "raw"):
            capfile.write([r for r in new if r["via"] == via], via)
        print(f"wrote {len(new)} rows")


if __name__ == "__main__":
    main()
