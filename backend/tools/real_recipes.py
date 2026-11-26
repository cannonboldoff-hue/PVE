"""Find out, on real footage, how each EffectCraft effect the vocabulary marks `drew: false` can be made to draw (C9, P2).

    .venv\\Scripts\\python -m tools.real_recipes [-j 3] [--only id,id] [--out report.json] [--write]

The first test and `tools/real_check.py` tried one opaque clip. Here every effect is tried on FIXTURES, in this order, and the first one that
shows a change decides the row's state:

    clip    one opaque real clip, 60 frames (what the converter gives a filter: it bakes the shot and filters that)
    small   the same layer scaled to 50 %, so effects that work outside the layer (tiling, expansion) have room
    alpha   the layer cut by an ellipse mask, so effects that work on alpha edges have an edge
    two     a second real clip as a layer below, so effects that take another layer (a texture, a noise sample, a matte) can use it

On each fixture the tries are: defaults, every point moved inward, every switch flipped, each setting alone at several values (choices:
every option, so a layer-source choice picks the second layer), then the switches together with each number. A change is a frame that
differs from the same fixture without the effect by more than render_check.CHANGED, anywhere in the 60 frames (a simulation or a time
effect needs the later frames).

Why the fixture matters for the converter: `app/ec.filter_clip` filters ONE baked clip of the shot. An effect that draws only on `small`,
`alpha` or `two` draws in the engine but not through the converter as it is today: it is state 2 ("needs an input the template does
not give"), reported, not hidden. An effect that draws on `clip` is state 1 and its probe is the setting that showed it.
Nothing is written without --write; the footage stays local."""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec  # noqa: E402
from tools import capfile  # noqa: E402
from tools import real_check as rcheck  # noqa: E402
from tools import render_check as rc  # noqa: E402

FRAMES = 60  # two seconds: simulations and time effects show after the first second
MAX_TRIES = 60  # renders per effect and fixture: more costs minutes and finds little
RED, BLUE = [1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]
FIXTURES = ("clip", "small", "alpha", "two")


def fixture_ops(name: str, clip: Path, clip2: Path, effect: str, sets: list[tuple[str, object]], frames: int | None = None) -> list[tuple[str, dict]]:
    """An EffectCraft project: the fixture's layer or layers, the effect on layer 1 with `sets`, flattened over black."""
    ops: list[tuple[str, dict]] = [("comp.new", {"name": "Main", "width": rc.W, "height": rc.H, "frameRate": ec.FPS, "duration": (frames or FRAMES) / ec.FPS})]
    if name == "two":
        ops.append(("file.import", {"paths": [str(clip2.resolve())], "addToComp": True}))  # imported first: it ends below
    ops.append(("file.import", {"paths": [str(clip.resolve())], "addToComp": True}))
    if name == "alpha":
        ops.append(("layer.addMask", {"shape": "ellipse"}))
    if effect:
        ops.append(("effect.apply", {"effect": effect}))
    if name == "small":
        ops.append(("prop.set", {"layer": 1, "path": "transform/scale", "value": [50.0, 50.0, 100.0]}))
    ops += [("prop.set", {"layer": 1, "path": f"effects/#1/{p}", "value": v}) for p, v in sets]
    return ops + [("layer.newSolid", {"color": "#000000"}), ("layer.arrange", {"to": "back"})]


def render_peak(ops, work: Path, base) -> float | None:
    mov = work / ec._name(ops, FRAMES)
    if not ec._run(ops, mov):
        return None
    try:
        d = rc.diff(rc.decode_rgba(mov), base)
    except Exception:
        return None
    return float(d.max()) if len(d) else 0.0


def values(s: dict, current=None) -> list:
    """Values to try for one setting: numbers a decade up and down, 0, 1, 100, -50; every option; both bools; colours; points inward and at corners.
    `current` is the value the base already holds for it (a probe, a measured default): a value equal to it can show nothing against that base (the
    picture is the same), so it is never returned, and the default comes back when the base moved off it (C11: the sweep's blind spot)."""
    d, kind = s.get("default"), s["type"]
    cur = d if current is None else current
    back = [d] if current is not None and d != cur and d is not None else []  # putting the setting back to its default is a change too
    if kind == "float" and isinstance(d, (int, float)) and not isinstance(d, bool):
        vals = back + [50.0 if d == 0 else float(d) * 4 if abs(d) >= 1 else 1.0, 1.0, 100.0, -50.0, 0.0, float(d) * 10, float(d) / 10]
        return [v for v in dict.fromkeys(vals) if v != cur][:6]
    if kind == "choice" and isinstance(d, int):
        return [i for i in range(min(len(s.get("options", [])), 8)) if i != cur]
    if kind == "bool" and isinstance(d, bool):
        return [not cur] if isinstance(cur, bool) else [not d]
    if kind == "color":
        return [BLUE if cur == RED else RED]
    if kind == "point2":
        return [p for p in ([0.3 * rc.W, 0.3 * rc.H], [0.7 * rc.W, 0.7 * rc.H], [0.5 * rc.W, 0.9 * rc.H], [0.1 * rc.W, 0.1 * rc.H]) if p != cur]
    return []


def tries(effect: str) -> list[tuple[str, list[tuple[str, object]]]]:
    cat = ec.catalogue().get(effect, {})
    out: list[tuple[str, list[tuple[str, object]]]] = [("defaults", [])]
    switches = [(p, v) for p, s in cat.items() if s["type"] == "bool" for v in values(s)]
    points = [(p, values(s)[0]) for p, s in cat.items() if s["type"] == "point2"]
    if points:
        out.append(("all points inward", points))
    if switches:
        out.append(("all switches flipped", switches))
    singles = [(p, v) for p, s in cat.items() for v in values(s)]
    out += [(f"{p}={v}", [(p, v)]) for p, v in singles]
    if switches:
        out += [(f"switches + {p}={v}", switches + [(p, v)]) for p, v in singles if (p, v) not in switches]
    return out


def prove_effect(effect: str, clip: Path, clip2: Path, work: Path, bases: dict) -> dict:
    """The first fixture and try that changes the picture, or the best peak seen."""
    best = {"peak": 0.0, "fixture": "", "probe": "", "renders": 0}
    for fx in FIXTURES:
        n = 0
        for label, sets in tries(effect)[:MAX_TRIES]:
            peak = render_peak(fixture_ops(fx, clip, clip2, effect, sets), work / fx, bases[fx])
            n += 1
            if peak is not None and peak > best["peak"]:
                best = {"peak": round(peak, 2), "fixture": fx, "probe": json.dumps({p: v for p, v in sets}) if sets else "", "label": label}
            if best["peak"] > rc.CHANGED:
                return best | {"draws": True, "renders": n}
        best["renders"] = best.get("renders", 0) + n if isinstance(best.get("renders"), int) else n
    return best | {"draws": False}


def flat_effects() -> list[str]:
    rows = json.loads(rcheck.VOCAB.read_text(encoding="utf-8"))
    return sorted(r["id"] for r in rows if r["engine"] == "ec" and r["field"] == "effect" and r.get("drew") is False)


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("real_recipes.json")
    root = Path(tempfile.mkdtemp(prefix="real_recipes_"))
    clips = rcheck.prepare(root)
    clip, clip2 = clips[0], clips[1]
    bases = {}
    for fx in FIXTURES:
        ops = fixture_ops(fx, clip, clip2, "", [])
        mov = root / f"base_{fx}" / ec._name(ops, FRAMES)
        if not ec._run(ops, mov):
            raise SystemExit(f"EffectCraft could not render the {fx} fixture")
        bases[fx] = rc.decode_rgba(mov)
    todo = [e for e in flat_effects() if not only or e in only]
    with ThreadPoolExecutor(jobs) as ex:
        res = dict(zip(todo, ex.map(lambda e: prove_effect(e, clip, clip2, root / f"w_{e}", bases), todo)))
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for e, r in res.items():
        print(f"{e:34} {'DRAWS' if r['draws'] else 'nothing':8} fixture {r['fixture'] or '-':6} peak {r['peak']:6.1f}  {r.get('label', '')[:50]}")
    if "--write" in args:
        rows = {(r["engine"], r["field"], r["id"]): r for r in capfile.read() if r["via"] == "converter"}
        new = []
        for e, r in res.items():
            if not r["draws"]:
                continue
            row = dict(rows[("ec", "effect", e)])
            where = {"clip": "on one opaque real clip (what the converter gives a filter)",
                     "small": "only when the layer is smaller than the frame (the converter does not give that)",
                     "alpha": "only on a layer with alpha edges (the converter does not give that)",
                     "two": "only with a second layer (the converter does not give that)"}[r["fixture"]]
            row.update(renders=True, probe=r["probe"], note=f"real footage (data/data): draws {where}, peak frame change {r['peak']:.1f} ({r['label']}); fixture {r['fixture']}")
            row.pop("assumed", None)
            new.append(row)
        capfile.write(new, "converter")
        print(f"wrote {len(new)} rows")


if __name__ == "__main__":
    main()
