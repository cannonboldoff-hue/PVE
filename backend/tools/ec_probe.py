"""Find a setting that makes an EffectCraft effect draw when its defaults draw nothing (the raw rows of docs/capability.json with
renders false), using the settings tools/ec_inventory.py wrote.

    .venv\\Scripts\\python -m tools.ec_probe [-j 3] [--only id,id] [--write]

EffectCraft lists no ranges, so each probe moves ONE setting to a value that is far from its default (a number to 50 when it is 0,
else four times its size, or 1 when it is below 1; an option other than the default; a flipped bool; red or blue for a colour) and
compares the moving test clip with and without the effect. At most MAX_PROBES settings are tried per effect, so a probe that finds
nothing says "not seen with these probes", not "cannot draw". A hit is stored as the row's `probe`: the JSON of {path: prop.set
value}, ready to be an entry of ec.FILTER_PARAMS."""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec, ir  # noqa: E402
from tools import capfile  # noqa: E402
from tools import engine_check as chk  # noqa: E402
from tools import render_check as rc  # noqa: E402

MAX_PROBES = 6  # renders spent per effect; more costs minutes and finds little (the same trade as engine_check.MAX_PROBES)
SKIP = ("ec.key.", "ec.keying.", "ec.color.ocio", "ec.utility.")  # key, colour management: not looks (the C5c rule)
RED, BLUE = [1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]


def candidates(settings: dict[str, dict]) -> list[tuple[str, object]]:
    """(path, prop.set value) pairs to try, numbers first: a number is the likeliest to show."""
    out = []
    for kind in ("float", "choice", "bool", "color"):
        for path, s in settings.items():
            d = s.get("default")
            if s["type"] != kind:
                continue
            if kind == "float" and isinstance(d, (int, float)):
                out.append((path, 50.0 if d == 0 else (float(d) * 4 if abs(d) >= 1 else 1.0)))
            elif kind == "choice" and isinstance(d, int) and len(s.get("options", [])) > 1:
                out.append((path, 1 if d == 0 else 0))
            elif kind == "bool" and isinstance(d, bool):
                out.append((path, not d))
            elif kind == "color":
                out.append((path, BLUE if d == RED else RED))
    return out


def probe_ops(fill: Path, effect: str, settings: list[tuple[str, object]]) -> list[tuple[str, dict]]:
    ops = chk.ec_ops(fill, effect)
    at = next(i for i, (c, _) in enumerate(ops) if c == "effect.apply") + 1
    return ops[:at] + [("prop.set", {"layer": 1, "path": f"effects/#1/{p}", "value": v}) for p, v in settings] + ops[at:]


def probe_one(effect: str, work: Path, base, fill: Path) -> dict:
    row = {"field": "effect", "id": effect, "engine": "ec", "scope": "in", "writes": True, "renders": False, "probe": "",
           "note": f"no change at the defaults or with {MAX_PROBES} one-setting probes"}
    best = (0.0, None)
    for path, v in candidates(ec.catalogue().get(effect, {}))[:MAX_PROBES]:
        ops = probe_ops(fill, effect, [(path, v)])
        mov = work / ec._name(ops, chk.EC_FRAMES)
        if not ec._run(ops, mov):
            continue
        try:
            d = rc.diff(rc.decode_rgba(mov), base)
        except Exception:
            continue
        peak = float(d.max()) if len(d) else 0.0
        if peak > best[0]:
            best = (peak, (path, v))
        if peak > rc.CHANGED:
            break
    if best[1] and best[0] > rc.CHANGED:
        return row | {"renders": True, "probe": json.dumps({best[1][0]: best[1][1]}), "note": f"{best[1][0]} = {best[1][1]}: peak frame change {best[0]:.1f}"}
    return row | {"note": row["note"] + f" (best peak {best[0]:.1f})"}


C11 = ("ec.key.", "ec.keying.", "ec.transition.", "ec.matte.", "ec.channel.", "ec.color.ocio", "ec.utility.")  # the groups C11 brings in (D2: transitions, keying, matte, channel, colour management)
C11_STAYS_OUT = {"ec.key.colorkey", "ec.key.luma", "ec.key.spill", "ec.matte.rotobrush", "ec.matte.objectmatte", "ec.utility.facemeasurements", "ec.utility.facetrackpoints"}  # obsolete, segmentation or face analysis: fixed decisions
C11_MASK = ir.Mask(shape="ellipse", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))
C11_ROUTES = ("clip", "green", "clip + ellipse mask", "clip + the shot as the effect's layer")  # in this order; the first that shows a change decides the row


def c11_ids() -> list[str]:
    """The EffectCraft ids C11 tries to bring in: every id of its groups that the table lists and that is not a fixed-decision out."""
    ids = {r["id"] for r in capfile.read() if r["engine"] == "ec" and r["field"] == "effect" and r["id"].startswith(C11)}
    return sorted(ids - C11_STAYS_OUT)


def c11_probe(effect: str, work: Path, fill: Path, green: Path) -> dict:
    """Through ec.filter_ops (the converter's own route: the keyed progress of a transition, the shot as a layer setting, a mask on the clip), on each route
    in C11_ROUTES, the defaults and then up to MAX_PROBES one-setting probes against the same route with no filter. The row says which route and which
    setting showed a change over rc.CHANGED, else the best peak of all of them: not seen with these probes, not "cannot draw"."""
    frames = 60 if effect in ec.PROGRESS or effect.startswith(("ec.sim.", "ec.time.", "ec.generate.")) else 30
    best = {"peak": 0.0, "route": "", "probe": ""}
    for route in C11_ROUTES:
        fixture, masks, picture = (green if route == "green" else fill), (C11_MASK,) if "mask" in route else (), None
        if "layer" in route:
            if not ec.layer_params().get(effect):
                continue
            picture = ec.picture_uid(fixture, frames, rc.W, rc.H)
            if picture is None:
                continue
        base_ops = ec.filter_ops("", fixture, frames, rc.W, rc.H, masks=masks)
        base_mov = work / route.replace(" ", "_") / "base" / ec._name(base_ops, frames)
        if not ec._run(base_ops, base_mov):
            continue
        base = rc.decode_rgba(base_mov)
        tries = [("defaults", [])] + [(f"{p}={v}", [(p, v)]) for p, v in candidates(ec.catalogue().get(effect, {}))[:MAX_PROBES] if p != (ec.PROGRESS.get(effect) or ("",))[0]]
        for label, extra in tries:
            ops = ec.filter_ops(effect, fixture, frames, rc.W, rc.H, picture=picture, masks=masks, extra=extra)
            mov = work / route.replace(" ", "_") / ec._name(ops, frames)
            if not ec._run(ops, mov):
                continue
            try:
                d = rc.diff(rc.decode_rgba(mov), base)
            except Exception:
                continue
            peak = float(d.max()) if len(d) else 0.0
            if peak > best["peak"]:
                best = {"peak": round(peak, 1), "route": route, "probe": label}
            if peak > rc.CHANGED:
                return {"id": effect, "renders": True, **best}
    return {"id": effect, "renders": False, **best}


def main_c11(args: list[str]) -> None:
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("ec_probe_c11.json")
    ids = [i for i in c11_ids() if not only or i in only]
    root = Path(tempfile.mkdtemp(prefix="ec_probe_c11_"))
    from tools import engine_structural as st  # noqa: PLC0415 (it imports render_check)
    fill, green = rc.fill_clip(root), st.graded_green_clip(root / "green")
    rows = []
    with ThreadPoolExecutor(jobs) as ex:
        for r in ex.map(lambda i: c11_probe(i, root / i.replace(".", "_"), fill, green), ids):
            rows.append(r)
            out.write_text(json.dumps(rows, indent=1), encoding="utf-8")  # kept as it goes
            print(f"{r['id']}: {'draws' if r['renders'] else 'no change'}, best {r['peak']} on {r['route'] or 'none'} with {r['probe'] or '-'}", flush=True)
    print(f"{sum(r['renders'] for r in rows)} of {len(rows)} draw")


def main() -> None:
    args = sys.argv[1:]
    if "--c11" in args:
        return main_c11(args)
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    todo = sorted(r["id"] for r in capfile.read() if r["via"] == "raw" and r["engine"] == "ec" and r["field"] == "effect" and r["scope"] == "in"
                  and r["renders"] is False and not r["id"].startswith(SKIP) and (not only or r["id"] in only))
    root = Path(tempfile.mkdtemp(prefix="ec_probe_"))
    fill = rc.fill_clip(root)
    base_ops = chk.ec_ops(fill, None)
    base_mov = root / "base" / ec._name(base_ops, chk.EC_FRAMES)
    if not ec._run(base_ops, base_mov):
        raise SystemExit("EffectCraft could not render the baseline clip")
    base = rc.decode_rgba(base_mov)
    with ThreadPoolExecutor(jobs) as ex:
        rows = list(ex.map(lambda i: probe_one(i, root / f"p_{i}", base, fill), todo))
    hit = [r for r in rows if r["renders"]]
    print(f"{len(hit)} of {len(rows)} effects draw with a probe")
    if "--write" in args:
        capfile.write(rows, "raw")
        print("wrote the rows")


if __name__ == "__main__":
    main()
