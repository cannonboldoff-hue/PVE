"""Sweep the settings of the effects `tools/real_check.py` found drawing on real footage, so their settings come back into the vocabulary.

    .venv\\Scripts\\python -m tools.real_settings [-j 3] [--only id,id] [--write]

An effect whose capability row flipped from "draws nothing" to "draws" (note starts with "real footage") has settings that no sweep row
covers: `tools/vocab_gen.py` keeps a setting only when a sweep row says what it did. Here each setting is moved alone, ON TOP OF the
setting that made the effect visible (the row's `probe`), on two real clips (data/data), and compared with the effect at that probe.
A setting draws when ANY of the two clips shows a change above `render_check.CHANGED`. EffectCraft settings that draw nothing get the
extra values of `ec_settings.more_values`. The footage stays local; rows go to docs/capability.json as `via: sweep` only with --write."""
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import convert, ec  # noqa: E402
from tools import capfile  # noqa: E402
from tools import ec_settings as ecs  # noqa: E402
from tools import engine_check as chk  # noqa: E402
from tools import real_check as rcheck  # noqa: E402
from tools import render_check as rc  # noqa: E402

CLIPS = (0, 2)  # indexes into real_check.prepare(): two different real videos


def effects(only: set[str] | None) -> list[dict]:
    return [r for r in capfile.read() if r["via"] == "raw" and r["field"] == "effect" and r["renders"] is True and r["note"].startswith("real footage")
            and (not only or r["id"] in only)]


def ec_rows(row: dict, clips: list[Path], work: Path) -> list[dict]:
    """The settings of one EffectCraft effect, each moved alone over the probe that makes the effect show."""
    effect = row["id"]
    ec.FILTER_PARAMS[effect] = json.loads(row["probe"]) if row["probe"] else {}  # base_ops reads the measured defaults from here
    merged: dict[str, dict] = {}
    for i, clip in enumerate(clips):
        got = ecs.measure_effect(effect, work / f"c{i}", clip)
        miss = [r for r in got if r["renders"] is False]
        got += ecs.measure_more(effect, miss, work / f"m{i}", clip)
        for r in got:
            old = merged.get(r["id"])
            if old is None or (r["renders"] and not old["renders"]):
                merged[r["id"]] = r | {"note": r["note"] + f"; real footage clip {i}"}
    return list(merged.values())


def fc_rows(row: dict, clips: list[Path], work: Path) -> list[dict]:
    """The settings of one FilmCraft effect, each moved alone over the probe that makes the effect show."""
    effect = row["id"]
    infos = list(convert.effect_catalogue().get(effect, {}).values())
    base_params: dict = {}
    if row["probe"]:
        base_params = next((p for info in infos for lab, p in rcheck.fc_values(info) if lab == row["probe"]), {})
    out: dict[str, dict] = {}
    for i, clip in enumerate(clips):
        base = rc.render(chk.effect_project(effect, base_params, clip), work / f"b{i}")
        for info in infos:
            for k, (label, params) in enumerate(rcheck.fc_values(info)[:2]):
                rid = f"{effect}.{label}" if info["type"] == "choice" else f"{effect}.{info['id']}"
                r = {"field": "effect_param", "id": rid, "engine": "fc", "scope": "in", "writes": True, "renders": False, "probe": label, "note": ""}
                try:
                    d = rc.diff(rc.render(chk.effect_project(effect, base_params | params, clip), work / f"s{i}_{info['id']}_{k}"), base)
                except Exception as e:
                    out.setdefault(rid, r | {"writes": False, "renders": None, "note": f"{type(e).__name__}: {str(e)[:60]}"})
                    continue
                inside, outside = float(d[10:40].max()), float(max(d[:10].max(), d[40:].max()))
                ok = inside > rc.CHANGED and outside < rc.SAME
                old = out.get(rid)
                if old is None or (ok and not old["renders"]):
                    out[rid] = r | {"renders": ok, "note": f"inside max {inside:.1f}, outside max {outside:.1f}; real footage clip {i}"}
    return list(out.values())


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    root = Path(tempfile.mkdtemp(prefix="real_settings_"))
    clips = [c for i, c in enumerate(rcheck.prepare(root)) if i in CLIPS]
    todo = effects(only)

    def one(row: dict) -> list[dict]:
        work = root / f"w_{row['id']}"
        return (fc_rows if row["engine"] == "fc" else ec_rows)(row, clips, work)
    with ThreadPoolExecutor(jobs) as ex:
        results = list(ex.map(one, todo))
    rows = [r for rs in results for r in rs]
    for row, rs in zip(todo, results):
        print(f"{row['id']}: {sum(bool(r['renders']) for r in rs)} of {len(rs)} settings draw")
    if "--write" in args:
        capfile.write(rows, "sweep")
        print(f"wrote {len(rows)} sweep rows")


if __name__ == "__main__":
    main()
