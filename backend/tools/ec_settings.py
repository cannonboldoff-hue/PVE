"""Measure each EffectCraft setting of each filter and generated look that draws: move ONE setting, render, compare with the same effect
at its measured defaults. Writes `field: effect_param`, `engine: ec`, `via: sweep` rows of docs/capability.json, `<effect>.<setting>`
(a choice gives one row per other option: `<effect>.<setting>=<option>`).

    .venv\\Scripts\\python -m tools.ec_settings [-j 3] [--only ec.stylize.scatter,...] [--write]

A row is true when the moving test clip (a filter) or the black frame (a generated look) changes by more than rc.CHANGED anywhere in
its second. EffectCraft lists no range, so one far value is tried per setting (the rule of tools/ec_probe.py); a false row says "not
seen with this value", not "cannot draw". The rows are written one effect at a time, so a stopped run keeps what it measured."""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec  # noqa: E402
from tools import capfile  # noqa: E402
from tools import engine_check as chk  # noqa: E402
from tools import render_check as rc  # noqa: E402

MAX_OPTIONS = 30  # a choice with more options than this is not enumerated (the rule of tools/engine_structural.py)
MOVED = (0.25, 0.75)  # a point2 moved to here, as shares of the frame: far from the default centre on both axes
RED, BLUE = [1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]


def candidates(settings: dict[str, dict]) -> list[tuple[str, str, object]]:
    """(row id suffix, setting path, prop.set value) for each way to move one setting: a number far from its default, a flipped bool,
    every other option of a choice, a colour that is not the default, a point moved."""
    out = []
    for path, s in settings.items():
        kind, d = s["type"], s.get("default")
        if kind == "float" and isinstance(d, (int, float)) and not isinstance(d, bool):
            out.append((path, path, 50.0 if d == 0 else (float(d) * 4 if abs(d) >= 1 else 1.0)))
        elif kind == "bool" and isinstance(d, bool):
            out.append((path, path, not d))
        elif kind == "choice" and isinstance(d, int) and 1 < len(s.get("options", [])) <= MAX_OPTIONS:
            out += [(f"{path}={o}", path, i) for i, o in enumerate(s["options"]) if i != d]
        elif kind == "color":
            out.append((path, path, BLUE if d == RED else RED))
        elif kind == "point2":
            out.append((path, path, [MOVED[0] * rc.W, MOVED[1] * rc.H]))
    return out


MORE_VALUES = 5  # extra values tried per setting that drew nothing with its first one
GREEN, WHITE, BLACK = [0.0, 1.0, 0.0, 1.0], [1.0, 1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 1.0]
CORNERS = ([0.1 * rc.W, 0.1 * rc.H], [0.9 * rc.W, 0.9 * rc.H], [0.5 * rc.W, 0.1 * rc.H], [0.1 * rc.W, 0.9 * rc.H])


def more_values(s: dict, first) -> list:
    """Other values for a setting whose first value drew nothing: a number a decade up and down, zero, one and a hundred (EffectCraft lists
    no range, so these are guesses); other colours; the frame's corners. A bool or a choice already had every value."""
    kind, d = s["type"], s.get("default")
    if kind == "float" and isinstance(d, (int, float)) and not isinstance(d, bool):
        vals = [d * 10.0, d / 10.0, 0.0, 1.0, 100.0, 1000.0, -50.0]
        return [v for v in dict.fromkeys(vals) if v != d and v != first][:MORE_VALUES]
    if kind == "color":
        return [c for c in (GREEN, WHITE, BLACK, RED, BLUE) if c != d and c != first][:MORE_VALUES]
    if kind == "point2":
        return [c for c in CORNERS if c != first][:MORE_VALUES]
    return []


def measure_more(effect: str, missed: list[dict], work: Path, fill: Path) -> list[dict]:
    """The rows of `effect` that drew nothing, tried with more values; only the rows that now draw come back."""
    ops = base_ops(effect, fill)
    mov = work / ec._name(ops, chk.EC_FRAMES)
    if not ec._run(ops, mov):
        return []
    base = rc.decode_rgba(mov)
    cat, out = ec.catalogue().get(effect, {}), []
    for r in missed:
        path = r["id"][len(effect) + 1:]
        if "=" in path or path not in cat:
            continue
        first = r["probe"].split("=", 1)[1] if "=" in r["probe"] else None
        for value in more_values(cat[path], json.loads(first.lower() if first in ("True", "False") else first) if first else None):
            ops_s = with_setting(ops, path, value)
            out_mov = work / ec._name(ops_s, chk.EC_FRAMES)
            if not ec._run(ops_s, out_mov):
                continue
            try:
                d = rc.diff(rc.decode_rgba(out_mov), base)
            except Exception:
                continue
            peak = float(d.max()) if len(d) else 0.0
            if peak > rc.CHANGED:
                out.append(r | {"renders": True, "probe": f"{path}={value}", "note": f"peak frame change {peak:.1f}"})
                break
    return out


def base_ops(effect: str, fill: Path) -> list[tuple[str, dict]]:
    """The effect at its measured defaults: on the moving clip for a filter, on black for a generated look."""
    if effect in ec.GENERATORS:
        ops = [("comp.new", {"name": "Main", "width": rc.W, "height": rc.H, "frameRate": ec.FPS, "duration": chk.EC_FRAMES / ec.FPS}),
               ("layer.newSolid", {"color": "#000000"}), ("effect.apply", {"effect": effect})]
        return ops + [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": v}) for k, v in ec.FILTER_PARAMS.get(effect, {}).items()]
    ops = chk.ec_ops(fill, effect)
    at = next(i for i, (c, _) in enumerate(ops) if c == "effect.apply") + 1
    return ops[:at] + [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": v}) for k, v in ec.FILTER_PARAMS.get(effect, {}).items()] + ops[at:]


def with_setting(ops: list[tuple[str, dict]], path: str, value) -> list[tuple[str, dict]]:
    at = next(i for i, (c, _) in enumerate(ops) if c == "effect.apply") + 1
    # the setting goes after the measured defaults, so it wins over them, as a template's settings do in filter_clip
    end = at
    while end < len(ops) and ops[end][0] == "prop.set":
        end += 1
    return ops[:end] + [("prop.set", {"layer": 1, "path": f"effects/#1/{path}", "value": value})] + ops[end:]


def measure_effect(effect: str, work: Path, fill: Path) -> list[dict]:
    ops = base_ops(effect, fill)
    mov = work / ec._name(ops, chk.EC_FRAMES)
    if not ec._run(ops, mov):
        return []  # not measured: the baseline did not render
    base = rc.decode_rgba(mov)
    rows = []
    for suffix, path, value in candidates(ec.catalogue().get(effect, {})):
        row = {"field": "effect_param", "id": f"{effect}.{suffix}", "engine": "ec", "scope": "in", "writes": False, "renders": None,
               "probe": f"{path}={value}", "note": ""}
        ops_s = with_setting(ops, path, value)
        out = work / ec._name(ops_s, chk.EC_FRAMES)
        if not ec._run(ops_s, out):
            rows.append(row | {"note": "EffectCraft could not set it or render it"})
            continue
        try:
            d = rc.diff(rc.decode_rgba(out), base)
        except Exception as e:
            rows.append(row | {"writes": True, "note": f"{type(e).__name__}: {e}"})
            continue
        peak = float(d.max()) if len(d) else 0.0
        rows.append(row | {"writes": True, "renders": peak > rc.CHANGED, "note": f"peak frame change {peak:.1f}"})
    return rows


def effects() -> list[str]:
    """The filters and generated looks the vocabulary has (a converter effect row that draws) and that have settings."""
    drawn = {r["id"] for r in capfile.read() if r["field"] == "effect" and r["engine"] == "ec" and r["scope"] == "in" and r["renders"] is True}
    return sorted(e for e in {*ec.FILTERS, *ec.GENERATORS} if e in drawn and e in ec.catalogue())


def main_more(args: list[str]) -> None:
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    rows = [r for r in capfile.read() if r["via"] == "sweep" and r["engine"] == "ec" and r["renders"] is False]
    by: dict[str, list[dict]] = {}
    for r in rows:
        eff = next((e for e in ec.catalogue() if r["id"].startswith(e + ".")), None)
        if eff:
            by.setdefault(eff, []).append(r)
    root = Path(tempfile.mkdtemp(prefix="ec_more_"))
    fill = rc.fill_clip(root)
    hit = 0
    with ThreadPoolExecutor(jobs) as ex:
        futures = {ex.submit(measure_more, e, rs, root / f"m_{i}", fill): e for i, (e, rs) in enumerate(by.items())}
        for n, f in enumerate(as_completed(futures), 1):
            got = f.result()
            hit += len(got)
            if "--write" in args and got:
                capfile.write(got, "sweep")  # same key as the row that drew nothing: it is replaced
            print(f"{n}/{len(by)} {futures[f]}: {len(got)} more draw", flush=True)
    print(f"{hit} more settings draw")


def main() -> None:
    args = sys.argv[1:]
    if "--more" in args:
        return main_more(args)
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    todo = [e for e in effects() if not only or e in only]
    root = Path(tempfile.mkdtemp(prefix="ec_settings_"))
    fill = rc.fill_clip(root)
    done = hit = n = 0
    with ThreadPoolExecutor(jobs) as ex:
        futures = {ex.submit(measure_effect, e, root / f"s_{i}", fill): e for i, e in enumerate(todo)}
        for f in as_completed(futures):
            effect, rows = futures[f], f.result()
            done += 1
            n += len(rows)
            hit += sum(r["renders"] is True for r in rows)
            if "--write" in args and rows:
                capfile.write(rows, "sweep", drop=lambda r, e=effect: r["field"] == "effect_param" and r["engine"] == "ec" and r["id"].startswith(e + "."))
            print(f"{done}/{len(todo)} {effect}: {sum(r['renders'] is True for r in rows)} of {len(rows)} draw", flush=True)
    print(f"{hit} of {n} settings draw")


if __name__ == "__main__":
    main()
