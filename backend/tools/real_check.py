"""Re-measure the effects `docs/vocabulary.json` marks `drew: false` on REAL footage (data/data), with a wider probe than the first sweep.

    .venv\\Scripts\\python -m tools.real_check [-j 3] [--only id,id] [--app fc|ec] [--out report.json]

The first measure used one synthetic clip (FFmpeg testsrc2), one setting at a time, a few values. That cannot see an effect that needs a real
picture (faces, edges, noise, colour range) or a setting that only acts once another is on. Here each effect is tried on several real clips
(videos and a still photo, scaled to the test size) with: its defaults; then every setting at several values; then, for EffectCraft, every
bool switched on at once and the numbers moved on top of that. An effect draws when ANY clip shows a change; the report says which clip and
which setting. Nothing is written to docs/capability.json: this only writes a JSON report, to merge by hand.

The footage is the user's own and stays local (data/ is gitignored). Nothing is uploaded."""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert, ec  # noqa: E402
from tools import engine_check as chk  # noqa: E402
from tools import render_check as rc  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "data" / "data" / "files"
VOCAB = Path(__file__).resolve().parents[2] / "docs" / "vocabulary.json"
VIDEOS, PHOTOS = 3, 1  # clips used: a few different pictures cost less than all 40 and show more than one
MAX_RENDERS = 40  # per effect and clip: more finds little and costs minutes (the first sweep spent 6)
RED, BLUE = [1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]


def prepare(root: Path) -> list[Path]:
    """The test clips: a few videos and a photo from data/data, 4 s at the test size and 30 fps, cropped to fill (no bars)."""
    folders = sorted((p for p in DATA.iterdir() if p.is_dir()), key=lambda p: int(p.name))
    vids = [v for f in folders for v in sorted(f.glob("*.mp4"))][: VIDEOS]
    pics = [v for f in folders for v in sorted(f.glob("*.jpg"))][: PHOTOS]
    fit = f"scale={rc.W}:{rc.H}:force_original_aspect_ratio=increase,crop={rc.W}:{rc.H},fps=30,format=yuv420p"
    out = []
    for i, src in enumerate([*vids, *pics]):
        dst = root / f"real_{i}.mp4"
        pre = ["-loop", "1"] if src.suffix == ".jpg" else []
        subprocess.run(["ffmpeg", "-v", "error", "-y", *pre, "-i", str(src), "-t", "4", "-vf", fit, "-an", str(dst)], check=True, timeout=rc.TIMEOUT)
        out.append(dst)
    return out


def flat(app: str) -> list[str]:
    """The effects the vocabulary marks drew false, for one app."""
    rows = json.loads(VOCAB.read_text(encoding="utf-8"))
    return sorted(r["id"] for r in rows if r["engine"] == app and r["field"] == "effect" and r.get("drew") is False)


# ---- FilmCraft: the effect on an adjustment layer over the real clip (the converter's carrier project) ----
def fc_values(info: dict) -> list[tuple[str, dict]]:
    pid, kind, d = info["id"], info["type"], info.get("default", {})
    if kind in ("float", "angle"):
        lo, hi = info.get("min"), info.get("max")
        cur = next(iter(d.values()), 0.0) if d else 0.0
        mid = (lo + hi) / 2 if lo is not None and hi is not None else None
        vals = [v for v in (hi, lo, mid, 1.0, 100.0, 50.0) if v is not None and v != cur]
        return [(f"{pid}={v:g}", {pid: convert.P("Float", float(v))}) for v in dict.fromkeys(vals)][:4]
    if kind == "choice":
        return [(f"{pid}={o}", {pid: convert.P("Choice", i)}) for i, o in enumerate(info.get("options", [])[:8]) if i != d.get("Choice", 0)]
    if kind == "bool":
        return [(f"{pid}={not d.get('Bool', False)}", {pid: convert.P("Bool", not d.get("Bool", False))})]
    if kind == "color":
        return [(f"{pid}={c}", {pid: convert.P("Color", c)}) for c in (RED, BLUE)]
    if kind == "point":  # frame pixels: the centre is the usual default, so move it to the corners and edges
        return [(f"{pid}=({x:.2f},{y:.2f})", {pid: convert.P("Vec2", {"x": x * rc.W, "y": y * rc.H})}) for x, y in ((0.2, 0.2), (0.8, 0.8), (0.5, 0.1), (0.9, 0.5))]
    return []


def fc_one(effect: str, clip: Path, work: Path, base) -> dict:
    infos = list(convert.effect_catalogue().get(effect, {}).values())
    tries = [("defaults", {})] + [t for i in infos for t in fc_values(i)]
    best, tried = (0.0, "", ""), 0
    for label, params in tries[:MAX_RENDERS]:
        try:
            frames = rc.render(chk.effect_project(effect, params, clip), work / str(tried))
        except Exception as e:
            best = best if best[0] else (0.0, label, f"{type(e).__name__}: {str(e)[:80]}")
            tried += 1
            continue
        tried += 1
        d = rc.diff(frames, base)
        inside = float(d[10:40].max())
        outside = float(max(d[:10].max(), d[40:].max()))
        if inside > best[0] and outside < rc.SAME:
            best = (inside, label, "")
        if best[0] > rc.CHANGED:
            break
    return {"peak": round(best[0], 2), "probe": best[1], "draws": best[0] > rc.CHANGED, "renders": tried, "note": best[2]}


# ---- EffectCraft: the effect on the layer, flattened over black ----
def ec_values(path: str, s: dict) -> list:
    d, kind = s.get("default"), s["type"]
    if kind == "float" and isinstance(d, (int, float)) and not isinstance(d, bool):
        vals = [50.0 if d == 0 else float(d) * 4 if abs(d) >= 1 else 1.0, 1.0, 100.0, -50.0, 0.0]
        return [v for v in dict.fromkeys(vals) if v != d][:4]
    if kind == "choice" and isinstance(d, int):
        return [i for i in range(min(len(s.get("options", [])), 6)) if i != d][:3]
    if kind == "bool" and isinstance(d, bool):
        return [not d]
    if kind == "color":
        return [BLUE if d == RED else RED]
    return []


def ec_set(effect: str, clip: Path, sets: list[tuple[str, object]]) -> list[tuple[str, dict]]:
    ops = chk.ec_ops(clip, effect)
    at = next(i for i, (c, _) in enumerate(ops) if c == "effect.apply") + 1
    return ops[:at] + [("prop.set", {"layer": 1, "path": f"effects/#1/{p}", "value": v}) for p, v in sets] + ops[at:]


def ec_peak(ops, work: Path, base) -> float | None:
    mov = work / ec._name(ops, chk.EC_FRAMES)
    if not ec._run(ops, mov):
        return None
    try:
        d = rc.diff(rc.decode_rgba(mov), base)
    except Exception:
        return None
    return float(d.max()) if len(d) else 0.0


def ec_tries(effect: str) -> list[tuple[str, list[tuple[str, object]]]]:
    """(label, [(setting path, prop.set value), ...]) to try in order: defaults, every switch flipped, each setting alone, then each with the switches on."""
    cat = ec.catalogue().get(effect, {})
    tries: list[tuple[str, list[tuple[str, object]]]] = [("defaults", [])]
    switches = [(p, v) for p, s in cat.items() if s["type"] == "bool" for v in ec_values(p, s)]
    if switches:
        tries.append(("all switches flipped", switches))
    singles = [(p, v) for p, s in cat.items() for v in ec_values(p, s)]
    tries += [(f"{p}={v}", [(p, v)]) for p, v in singles]
    if switches:  # the numbers again with every switch on: a setting that only acts once another is on
        tries += [(f"switches + {p}={v}", switches + [(p, v)]) for p, v in singles if (p, v) not in switches]
    return tries


def ec_one(effect: str, clip: Path, work: Path, base) -> dict:
    tries = ec_tries(effect)
    best, tried = (0.0, ""), 0
    for label, sets in tries[:MAX_RENDERS]:
        peak = ec_peak(ec_set(effect, clip, sets), work, base)
        tried += 1
        if peak is not None and peak > best[0]:
            best = (peak, label)
        if best[0] > rc.CHANGED:
            break
    return {"peak": round(best[0], 2), "probe": best[1], "draws": best[0] > rc.CHANGED, "renders": tried, "note": ""}


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    apps = [args[args.index("--app") + 1]] if "--app" in args else ["fc", "ec"]
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("real_check.json")
    root = Path(tempfile.mkdtemp(prefix="real_check_"))
    clips = prepare(root)
    report: dict = {"clips": [c.name for c in clips], "effects": {}}
    bases = {}
    for app in apps:
        for c in clips:
            if app == "fc":
                bases[(app, c)] = rc.render(rc.project(rc.template(), c), root / f"base_fc_{c.stem}")
            else:
                ops = chk.ec_ops(c, None)
                mov = root / f"base_ec_{c.stem}" / ec._name(ops, chk.EC_FRAMES)
                if not ec._run(ops, mov):
                    raise SystemExit(f"EffectCraft could not render {c.name}")
                bases[(app, c)] = rc.decode_rgba(mov)
    jobs_ = [(app, e, c) for app in apps for e in flat(app) if not only or e in only for c in clips]
    run = {"fc": fc_one, "ec": ec_one}

    def task(j):
        app, e, c = j
        return j, run[app](e, c, root / f"w_{app}_{e}_{c.stem}", bases[(app, c)])
    with ThreadPoolExecutor(jobs) as ex:
        for (app, e, c), res in ex.map(task, jobs_):
            report["effects"].setdefault(f"{app}:{e}", {})[c.name] = res
    for key, per in report["effects"].items():
        per["draws"] = any(r["draws"] for r in per.values() if isinstance(r, dict))
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    hit = [k for k, v in report["effects"].items() if v["draws"]]
    print(f"{len(hit)} of {len(report['effects'])} effects draw on at least one real clip; report: {out}")


if __name__ == "__main__":
    main()
