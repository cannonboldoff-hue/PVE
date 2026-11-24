"""Measure what FilmCraft and EffectCraft draw headless, beyond the model's vocabulary, into docs/capability.json as `via: raw` rows.

    .venv\\Scripts\\python -m tools.engine_check [-j 3] [fc|ec|structural|all]

Unlike render_check.py (the model's contract, written through the converter), this writes raw project dicts: it swaps the
id of an effect or transition that the converter already placed, so any id the engine lists can be tried. A row:
    {field, id, engine, scope, writes, renders, probe, note}
`probe` is the parameter and value that made an effect visible ("" when its defaults already draw). Ids out of scope get a
row with renders null and the reason in `scope`, so nothing is silently missing."""
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert as fb  # noqa: E402
from app import ec  # noqa: E402
from tools import capfile  # noqa: E402
from tools import engine_inventory as inv  # noqa: E402
from tools import render_check as rc  # noqa: E402

MAX_PROBES = 6  # renders spent per effect hunting for a visible setting; more costs minutes and finds little
CARRIER = "gaussian_blur"  # the vocabulary effect the converter places, whose id and params a case swaps
CARRIER_TRANSITION = "cross_dissolve"
COLOURS = ([1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0])  # two strong colours: one of them differs from any default


def find_all(node, key: str, value) -> list[dict]:
    """Every dict under `node` whose `key` is `value`: the project is a deep tree and the carrier sits somewhere in it."""
    found = []
    if isinstance(node, dict):
        if node.get(key) == value:
            found.append(node)
        for v in node.values():
            found += find_all(v, key, value)
    elif isinstance(node, list):
        for v in node:
            found += find_all(v, key, value)
    return found


def effect_project(id_: str, params: dict, fill: Path) -> dict:
    p = rc.project(rc.effect_template(CARRIER), fill)
    for fx in find_all(p, "effect", CARRIER):
        fx["effect"], fx["params"] = id_, params
    return p


def transition_project(id_: str, params: dict) -> dict:
    p = rc.project(rc.template(transition=rc.transition(CARRIER_TRANSITION)))
    for tr in find_all(p, "effect", CARRIER_TRANSITION):
        tr["effect"], tr["params"] = id_, params
    return p


def candidates(info: dict) -> list[tuple[str, dict]]:
    """Settings to try for one parameter: (label, FilmCraft param) pairs, the ends of its range or another choice."""
    pid, kind, d = info["id"], info["type"], info.get("default", {})
    if kind in ("float", "angle"):
        lo, hi = info.get("min"), info.get("max")
        cur = next(iter(d.values()), 0.0) if d else 0.0
        vals = [v for v in (hi, lo) if v is not None and v != cur]
        if not vals and kind == "angle":
            vals = [90.0]
        return [(f"{pid}={v:g}", {pid: rc.fb.P("Float", float(v))}) for v in vals]
    if kind == "choice":
        cur = d.get("Choice", 0)
        return [(f"{pid}={o}", {pid: rc.fb.P("Choice", i)}) for i, o in enumerate(info.get("options", [])[:6]) if i != cur][:2]
    if kind == "bool":
        return [(f"{pid}={not d.get('Bool', False)}", {pid: rc.fb.P("Bool", not d.get("Bool", False))})]
    if kind == "color":
        return [(f"{pid}={c}", {pid: rc.fb.P("Color", c)}) for c in COLOURS]
    return []  # point, wheel, curve and text need a meaningful value of their own: a structural case


def case_fc_effect(row: dict, work: Path, base, fill: Path) -> dict:
    """Defaults first; when they draw nothing, one parameter at a time to an extreme until the picture changes."""
    out = {"field": "effect", "id": row["id"], "engine": "fc", "scope": row["scope"], "writes": False, "renders": None,
           "probe": "", "note": ""}
    tries = [("", {})]
    for info in row["params"]:
        tries += candidates(info)[:2]
    tried = 0
    try:
        for label, params in tries[:MAX_PROBES + 1]:
            frames = rc.render(effect_project(row["id"], params, fill), work / str(tried))
            tried += 1
            ok, note = rc.judge(rc.diff(frames, base), *rc.EFFECT, outside=True)
            if ok:
                return out | {"writes": True, "renders": True, "probe": label, "note": note}
        # false means "not seen on an opaque full-frame adjustment layer": alpha-, clip- or point-driven effects need their own case
        return out | {"writes": True, "renders": False, "note": f"no change after {tried} settings; last {note}"}
    except Exception as e:  # an id the engine refuses must not stop the batch
        return out | {"note": f"{type(e).__name__}: {e}"}


def case_fc_transition(row: dict, work: Path, base) -> dict:
    out = {"field": "transition", "id": row["id"], "engine": "fc", "scope": row["scope"], "writes": False, "renders": None,
           "probe": "", "note": ""}
    try:
        frames = rc.render(transition_project(row["id"], {}), work)
    except Exception as e:
        return out | {"note": f"{type(e).__name__}: {e}"}
    ok, note = rc.judge(rc.diff(frames, base), rc.CUT - rc.HALF, rc.CUT + rc.HALF, outside=True)
    return out | {"writes": True, "renders": ok, "note": note}


def out_row(row: dict, field: str) -> dict:
    return {"field": field, "id": row["id"], "engine": row["engine"], "scope": row["scope"], "writes": False,
            "renders": None, "probe": "", "note": "out of scope"}


def measure_fc(root: Path, jobs: int, only: list[str] | None = None) -> list[dict]:
    rows = [r for r in inv.filmcraft() if r["kind"] in ("Video", "VideoTransition") and (not only or r["id"] in only)]
    fill = rc.fill_clip(root)
    out: list[dict] = []
    todo_fx = [r for r in rows if r["kind"] == "Video" and r["scope"] == "in"]
    todo_tr = [r for r in rows if r["kind"] == "VideoTransition" and r["scope"] == "in"]
    out += [out_row(r, "effect" if r["kind"] == "Video" else "transition") for r in rows if r["scope"] != "in"]
    with ThreadPoolExecutor(jobs) as ex:
        if todo_fx:
            base = rc.render(rc.project(rc.template(), fill), root / "base_e")
            out += list(ex.map(lambda r: case_fc_effect(r, root / f"e_{r['id']}", base, fill), todo_fx))
        if todo_tr:
            base = rc.render(rc.project(rc.template()), root / "base_t")
            out += list(ex.map(lambda r: case_fc_transition(r, root / f"t_{r['id']}", base), todo_tr))
    return out


EC_FRAMES = 30  # a second of the moving test clip is enough to see a filter or a generator change it


def ec_ops(fill: Path, effect: str | None) -> list[tuple[str, dict]]:
    """An EffectCraft project: the moving test clip as a layer, the effect on it at its defaults, flattened over black."""
    ops = [("comp.new", {"name": "Main", "width": rc.W, "height": rc.H, "frameRate": rc.ir.FPS, "duration": EC_FRAMES / rc.ir.FPS}),
           ("file.import", {"paths": [str(fill.resolve())], "addToComp": True})]
    if effect:
        ops.append(("effect.apply", {"effect": effect}))
    return ops + [("layer.newSolid", {"color": "#000000"}), ("layer.arrange", {"to": "back"})]


def case_ec_effect(row: dict, work: Path, base, fill: Path) -> dict:
    """The effect at its defaults must change the clip somewhere in its second. Settings are not probed (the catalogue has no
    ranges): false means "defaults draw nothing", which is how motion tile and film burn behaved before FILTER_PARAMS."""
    out = {"field": "effect", "id": row["id"], "engine": "ec", "scope": row["scope"], "writes": False, "renders": None,
           "probe": "", "note": ""}
    ops = ec_ops(fill, row["id"])
    mov = work / ec._name(ops, EC_FRAMES)
    if not ec._run(ops, mov):
        return out | {"note": "EffectCraft could not apply or render it"}
    try:
        d = rc.diff(rc.decode_rgba(mov), base)
    except Exception as e:
        return out | {"writes": True, "note": f"{type(e).__name__}: {e}"}
    peak = float(d.max()) if len(d) else 0.0
    return out | {"writes": True, "renders": peak > rc.CHANGED, "note": f"defaults: peak frame change {peak:.1f}"}


def measure_ec(root: Path, jobs: int, only: list[str] | None = None) -> list[dict]:
    rows = [r for r in inv.effectcraft() if not only or r["id"] in only]
    out = [out_row(r, "effect") for r in rows if r["scope"] != "in"]
    todo = [r for r in rows if r["scope"] == "in"]
    if not ec.available() or not todo:
        return out + [out_row(r, "effect") | {"note": "EffectCraft not available"} for r in todo]
    fill = rc.fill_clip(root)
    base_ops = ec_ops(fill, None)
    base_mov = root / "ec_base" / ec._name(base_ops, EC_FRAMES)
    if not ec._run(base_ops, base_mov):
        raise RuntimeError("EffectCraft could not render the baseline clip")
    base = rc.decode_rgba(base_mov)
    with ThreadPoolExecutor(jobs) as ex:
        out += list(ex.map(lambda r: case_ec_effect(r, root / f"ec_{r['id']}", base, fill), todo))
    return out


def run(which: str, jobs: int, only: list[str] | None = None) -> list[dict]:
    """Measure with the converter's table switched off, as render_check does, so nothing depends on an earlier run."""
    saved, fb.capability = fb.capability, lambda: {}
    root = Path(tempfile.mkdtemp(prefix="engine_check_"))
    try:
        rows: list[dict] = []
        if which in ("fc", "all"):
            rows += measure_fc(root, jobs, only)
        if which in ("ec", "all"):
            rows += measure_ec(root, jobs, only)
        if which in ("structural", "all"):
            from tools import engine_structural  # imports this module, so it is loaded late
            rows += engine_structural.measure(root, jobs)
        return rows
    finally:
        fb.capability = saved


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    which = next((a for a in args if a in ("fc", "ec", "structural", "all")), "all")
    only = args[args.index("--only") + 1].split(",") if "--only" in args else None
    rows = run(which, jobs, only)
    capfile.write(rows, "raw")  # a row whose key the converter table holds is dropped there: the converter row wins
    for fld in sorted({r["field"] for r in rows}):
        sub = [r for r in rows if r["field"] == fld]
        print(f"{fld}: {sum(r['renders'] is True for r in sub)} render, {sum(r['renders'] is False for r in sub)} do not, "
              f"{sum(r['renders'] is None for r in sub)} not measured, of {len(sub)}")


if __name__ == "__main__":
    main()
