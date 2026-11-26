"""Sweep every EffectCraft setting no render has shown drawing, on real footage, on top of the setting that makes its effect draw (C9, P3).

    .venv\\Scripts\\python -m tools.real_sweep [-j 3] [--only effect,effect] [--out report.json] [--write]

For each effect in the vocabulary, every setting without a `via: sweep` row that drew is tried alone at several values (`real_recipes.values`:
numbers a decade up and down, 0, 1, 100, -50; every option of a choice; a flipped bool; two colours; a point moved to four places). The base
is the effect on the fixture and with the probe that made it draw (the converter row's `probe`, or the measured defaults in `ec.FILTER_PARAMS`).
A setting that shows nothing alone is tried again with every switch of the effect flipped on, since many settings only act once another is on.
Simulations, time effects and generators run 60 frames, the rest 30, and a change anywhere in them counts. A setting draws when the picture
differs from the base by more than render_check.THIN (a weak change, below render_check.CHANGED, is said so in the row's note).

One row per setting: field effect_param, id "<effect>.<setting path>", via sweep, probe "<path>=<value>" that showed it. Nothing is written
without --write. The footage stays local."""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert, ec, ir  # noqa: E402
from tools import capfile  # noqa: E402
from tools import real_check as rcheck  # noqa: E402
from tools import real_recipes as rr  # noqa: E402
from tools import render_check as rc  # noqa: E402

LONG_KINDS = ("ec.sim.", "ec.time.", "ec.generate.")  # shown over more frames


def frames_for(effect: str) -> int:
    return 60 if effect.startswith(LONG_KINDS) else 30


def effect_base(effect: str, rows: dict) -> tuple[str, list[tuple[str, object]]]:
    """(fixture, settings) that make the effect draw: from the converter row's note and probe, else the measured defaults."""
    row = rows.get(effect, {})
    fixture = next((f for f in ("small", "alpha", "two") if f"fixture {f}" in row.get("note", "")), "clip")
    probe = json.loads(row["probe"]) if row.get("probe", "").startswith("{") else {}
    return fixture, list(ec.FILTER_PARAMS.get(effect, {}).items()) + list(probe.items())


def sweep_effect(effect: str, todo: list[str], rows: dict, clip: Path, clip2: Path, work: Path, build=None, route: str = "") -> list[dict]:
    """`build(base_sets + sets)` makes the EffectCraft ops of one try; the default is a real_recipes fixture. `--export` passes ec.filter_ops
    (the converter's own project: the shot as the effect's layer, or a mask on the clip) and says so in `route`."""
    fx, base_sets = effect_base(effect, rows)
    cat = ec.catalogue().get(effect, {})
    n = frames_for(effect)
    fx = route or f"fixture {fx}"
    make = (lambda sets: build(base_sets + sets, n)) if build else (lambda sets: rr.fixture_ops(fx.split()[-1], clip, clip2, effect, base_sets + sets, n))

    def peak(sets) -> float | None:
        ops = make(sets)
        mov = work / ec._name(ops, n)
        if not ec._run(ops, mov):
            return None
        try:
            return float(rc.diff(rc.decode_rgba(mov), base).max())
        except Exception:
            return None
    ops0 = make([])
    mov0 = work / ec._name(ops0, n)
    if not ec._run(ops0, mov0):
        return []
    base = rc.decode_rgba(mov0)
    switches = [(p, v) for p, s in cat.items() if s["type"] == "bool" for v in rr.values(s)]
    out = []
    for path in todo:
        s = cat[path]
        best = (0.0, "")
        for stage in ("alone", "with switches"):
            for v in rr.values(s):
                sets = [(path, v)] if stage == "alone" else [x for x in switches if x[0] != path] + [(path, v)]
                if stage == "with switches" and not switches:
                    break
                p = peak(sets)
                if p is not None and p > best[0]:
                    best = (p, f"{path}={v}" + ("" if stage == "alone" else " (switches on)"))
                if best[0] > rc.THIN:
                    break
            if best[0] > rc.THIN:
                break
        ok = best[0] > rc.THIN
        out.append({"field": "effect_param", "id": f"{effect}.{path}", "engine": "ec", "scope": "in", "writes": True, "renders": ok, "probe": best[1] if ok else "",
                    "note": (f"real footage (data/data), {fx}: peak frame change {best[0]:.1f}" + (" (weak)" if ok and best[0] <= rc.CHANGED else "") + f" with {best[1]}"
                             if ok else f"real footage (data/data), {fx}: no change at any value alone or with every switch on, best peak {best[0]:.1f}")})
    return out


def fc_targets() -> dict[str, list[str]]:
    """FilmCraft effect -> its settings the vocabulary marks drew false."""
    out: dict[str, list[str]] = {}
    for r in json.loads(rcheck.VOCAB.read_text(encoding="utf-8")):
        if r["engine"] == "fc" and r["field"] in ("param", "effect_param") and "spec" in r and r.get("drew") is False:
            out.setdefault(r["id"][: -len(r["spec"]["id"]) - 1], []).append(r["spec"]["id"])
    return out


def template_values(info: dict) -> list:
    """Values of one FilmCraft setting in the template's own form (what Effect.params takes): numbers at the range ends and middle, every option by
    name, a flipped bool, two colours, a point moved to four places, a wheel and a curve moved off their defaults."""
    kind, d = info["type"], info.get("default", {})
    if kind in ("float", "angle"):
        lo, hi = info.get("min"), info.get("max")
        cur = next(iter(d.values()), 0.0) if d else 0.0
        mid = (lo + hi) / 2 if lo is not None and hi is not None else None
        return [v for v in dict.fromkeys([hi, lo, mid, 1.0, 100.0, 50.0]) if v is not None and v != cur][:5]
    if kind == "choice":
        return [o for i, o in enumerate(info.get("options", [])[:8]) if i != d.get("Choice", 0)]
    if kind == "bool":
        return [not d.get("Bool", False)]
    if kind == "color":
        return ["#FF0000", "#0000FF"]
    if kind == "point":
        return [[0.2, 0.2], [0.8, 0.8], [0.5, 0.1], [0.9, 0.5]]
    if kind == "wheel":
        return [[0.5, 0.5], [-0.5, 0.3]]
    if kind == "curve":
        return [[[0, 0], [0.5, 0.8], [1, 1]], [[0, 0.3], [0.5, 0.2], [1, 0.9]]]
    return []


def fc_sweep(effect: str, todo: list[str], row: dict, clip: Path, work: Path, green: Path) -> list[dict]:
    """Each setting alone over the effect's own probe, through the converter (an Effect with params, the way a template asks for it) on a real clip, or on
    a green clip for the key effects; a change inside the window and none outside counts."""
    import ast
    from app import ir
    from tools import render_check as rcm
    cat = convert.effect_catalogue().get(effect, {})
    fill = green if effect in ("ultra_key", "color_key") else clip
    base_params: dict = dict(rcm.SHOWN.get(effect) or rcm.KEY_SHOWN.get(effect) or {})  # what makes the effect show at all (a key colour for a key effect)
    if row.get("probe") and "=" in row["probe"]:
        k, _, v = row["probe"].partition("=")
        try:
            base_params |= {k: ast.literal_eval(v)}
        except (ValueError, SyntaxError):
            base_params |= {k: v}

    def render(params: dict, name: str):
        t = rcm.effect_template(effect, params=params)
        return rc.render(rc.project(t, fill), work / name)
    base = render(base_params, "base")
    out = []
    for k, name in enumerate(todo):
        best, label = 0.0, ""
        for j, v in enumerate(template_values(cat[name])):
            try:
                d = rc.diff(render(base_params | {name: v}, f"s{k}_{j}"), base)
            except Exception:
                continue
            inside, outside = float(d[10:40].max()), float(max(d[:10].max(), d[40:].max()))
            if outside < rc.SAME and inside > best:
                best, label = inside, f"{name}={v}"
            if best > rc.THIN:
                break
        ok = best > rc.THIN
        out.append({"field": "effect_param", "id": f"{effect}.{name}", "engine": "fc", "scope": "in", "writes": True, "renders": ok, "probe": label if ok else "",
                    "note": (f"real footage (data/data), through the converter: inside max {best:.1f}" + (" (weak)" if best <= rc.CHANGED else "") + f" with {label}") if ok
                    else f"real footage (data/data), through the converter: no change at any value, best {best:.1f}"})
    return out


ALPHA_EFFECTS = ("ec.perspective.bevelalpha", "ec.stylize.roughenedges", "ec.noise.noisealpha", "ec.stylize.ccrepetile")  # P2: draw only on alpha edges or a smaller layer
MASK = ir.Mask(shape="ellipse", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))


@lru_cache(maxsize=None)
def picture_uid(clip: Path, n: int) -> int | None:
    return ec.picture_uid(clip, n, rc.W, rc.H)


def export_builders(effect: str, clip: Path) -> list[tuple[str, object]]:
    """(route, build) pairs through ec.filter_ops for an effect: the shot as its layer when it has a layer setting, a mask on the clip when
    it is one of ALPHA_EFFECTS. build(sets, frames) -> ops."""
    out = []
    if ec.layer_params().get(effect):
        def with_picture(sets, n, effect=effect):
            return ec.filter_ops(effect, clip, n, rc.W, rc.H, picture=picture_uid(clip, n), extra=sets)
        out.append(("through ec.filter_ops, the shot as the effect's layer", with_picture))
    if effect in ALPHA_EFFECTS:
        out.append(("through ec.filter_ops, an ellipse mask on the clip", lambda sets, n, effect=effect: ec.filter_ops(effect, clip, n, rc.W, rc.H, masks=[MASK], extra=sets)))
    return out


def promote_effects(effects: list[str], clip: Path, work: Path) -> list[dict]:
    """The converter rows of effects that draw at their defaults through an export route, which no render showed before: the effect draws once the
    converter gives it its layer or its alpha edge. The baseline is the same route with no filter (a masked clip is transparent outside the mask)."""
    rows = {r["id"]: r for r in capfile.read() if r["via"] == "converter" and r["field"] == "effect" and r["engine"] == "ec"}
    out = []
    for e in effects:
        row, n = rows.get(e), frames_for(e)
        if row is None or row["renders"] is True:
            continue
        for route, build in export_builders(e, clip):
            base_ops, ops = build([], n), build([], n)
            base_ops = [o for o in base_ops if o[0] not in ("effect.apply",) and not (o[0] == "prop.set" and "/#1/" in o[1]["path"])]
            mov, base_mov = work / e / ec._name(ops, n), work / e / ("b" + ec._name(base_ops, n))
            if not (ec._run(ops, mov) and ec._run(base_ops, base_mov)):
                continue
            peak = float(rc.diff(rc.decode_rgba(mov), rc.decode_rgba(base_mov)).max())
            if peak > rc.THIN:
                out.append(row | {"renders": True, "assumed": None, "probe": "", "note": f"real footage (data/data), {route}: draws at its defaults, peak frame change {peak:.1f}"})
                break
    return out


def targets() -> dict[str, list[str]]:
    """effect -> the settings (catalogue paths) with no drawing sweep row, for each EffectCraft effect the vocabulary holds."""
    cap = capfile.read()
    drew = {(r["id"]) for r in cap if r["via"] == "sweep" and r["engine"] == "ec" and r["renders"] is True}
    drew |= {i.split("=")[0] for i in drew}
    effects = sorted({r["id"] for r in json.loads(rcheck.VOCAB.read_text(encoding="utf-8")) if r["engine"] == "ec" and r["field"] == "effect"})
    out = {}
    for e in effects:
        todo = [p for p, s in ec.catalogue().get(e, {}).items() if f"{e}.{p}" not in drew and rr.values(s)]
        if todo:
            out[e] = todo
    return out


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("real_sweep.json")
    rows = {r["id"]: r for r in capfile.read() if r["via"] == "converter" and r["field"] == "effect" and r["engine"] == "ec"}
    todo = {} if "--fc-only" in args or "--promote-only" in args else {e: p for e, p in targets().items() if not only or e in only}
    if "--promote-only" in args:  # the effect rows alone, for the effects the vocabulary still marks drew false
        flat = [r["id"] for r in json.loads(rcheck.VOCAB.read_text(encoding="utf-8")) if r["engine"] == "ec" and r["field"] == "effect" and r.get("drew") is False]
        root = Path(tempfile.mkdtemp(prefix="real_promote_"))
        promoted = promote_effects([e for e in flat if (ec.layer_params().get(e) or e in ALPHA_EFFECTS) and (not only or e in only)], rcheck.prepare(root)[0], root / "promote")
        print("effects now seen drawing through the export route:", [r["id"] for r in promoted])
        if "--write" in args and promoted:
            capfile.write(promoted, "converter")
        return
    if "--export" in args:  # only the effects the converter now feeds differently, and only settings with no drawing sweep row yet
        todo = {e: p for e, p in todo.items() if ec.layer_params().get(e) or e in ALPHA_EFFECTS}
    root = Path(tempfile.mkdtemp(prefix="real_sweep_"))
    clips = rcheck.prepare(root)
    print(f"{len(todo)} effects, {sum(len(p) for p in todo.values())} settings", flush=True)
    results: dict[str, list[dict]] = {}

    def one(e: str) -> None:
        if "--export" in args:  # each route in turn; a setting that drew on an earlier route is not tried on the next
            routes, results[e], left = export_builders(e, clips[0]), [], todo[e]
            for i, (route, build) in enumerate(routes):
                got = sweep_effect(e, left, rows, clips[0], clips[1], root / f"w_{e}_{i}", build, route)
                drew = {r["id"] for r in got if r["renders"]}
                results[e] += got if i == len(routes) - 1 else [r for r in got if r["renders"]]  # the last route also reports the settings nothing showed
                left = [x for x in left if f"{e}.{x}" not in drew]
                if not left:
                    break
        else:
            results[e] = sweep_effect(e, todo[e], rows, clips[0], clips[1], root / f"w_{e}")
        out.write_text(json.dumps(results), encoding="utf-8")  # kept as it goes: a long run can be stopped and read
        print(f"{e}: {sum(r['renders'] for r in results[e])} of {len(results[e])} settings draw", flush=True)
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(one, todo))
    if "--export" in args:
        promoted = promote_effects(sorted(todo), clips[0], root / "promote")
        print("effects now seen drawing through the export route:", [r["id"] for r in promoted])
        if "--write" in args and promoted:
            capfile.write(promoted, "converter")
    if "--fc" in args:  # the FilmCraft settings, after the EffectCraft ones (they run on the same GPU)
        fc_rows = {r["id"]: r for r in capfile.read() if r["via"] == "converter" and r["field"] == "effect" and r["engine"] == "fc"}
        from tools import engine_structural as st  # it imports render_check
        green = st.green_clip(root / "green")
        fc = {e: p for e, p in fc_targets().items() if not only or e in only}
        print(f"{len(fc)} FilmCraft effects, {sum(len(p) for p in fc.values())} settings", flush=True)

        def one_fc(e: str) -> None:
            results["fc:" + e] = fc_sweep(e, fc[e], fc_rows.get(e) or next((r for r in capfile.read() if r["id"] == e and r["field"] == "effect"), {}), clips[0], root / f"fw_{e}", green)
            out.write_text(json.dumps(results), encoding="utf-8")
            print(f"{e}: {sum(r['renders'] for r in results['fc:' + e])} of {len(results['fc:' + e])} settings draw", flush=True)
        with ThreadPoolExecutor(jobs) as ex:
            list(ex.map(one_fc, fc))
        promoted = []  # an effect that no render showed, with a setting that draws, draws: it needed that setting (a point, a layer choice)
        for e in fc:
            hit = next((r for r in results["fc:" + e] if r["renders"]), None)
            row = fc_rows.get(e)
            if hit and row and row["renders"] is not True:
                promoted.append(row | {"renders": True, "assumed": None, "probe": hit["probe"], "note": f"real footage (data/data): draws once {hit['probe']} is set, {hit['note']}"})
        if "--write" in args and promoted:
            capfile.write(promoted, "converter")
            print("effects now seen drawing:", [r["id"] for r in promoted])
    if "--write" in args:
        capfile.write([r for rs in results.values() for r in rs], "sweep")
        print("wrote", sum(len(v) for v in results.values()), "sweep rows")


if __name__ == "__main__":
    main()
