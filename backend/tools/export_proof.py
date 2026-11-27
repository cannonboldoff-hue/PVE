"""Does every effect setting on the menu change the picture through the real export path (app/export.py)? (2026-11-26, the user)

    .venv\\Scripts\\python -m tools.export_proof [-j 3] [--only effect,effect] [--limit N] [--report docs/export_proof.json]

For each effect on the menu, once with no setting (the baseline) and then once per setting at the value the training sampler deals
(`synth_vocab.dealt`, with the row's `with` companion beside it), the template goes through `export.export` (FilmCraft slots-only render, EffectCraft,
the final FilmCraft export). A setting draws when some frame differs from the effect's baseline by more than `render_check.THIN`. A row with a
`with` companion is compared against the companion alone, so only the setting itself is measured.

The report is {"<effect>.<setting>": {"peak": float | null, "error": str}}; it is written after every effect, and a run with the same report
file skips the settings already in it, so a stop loses at most one effect. Nothing here edits the vocabulary or the capability table."""
import argparse
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import export, ir  # noqa: E402
from tools import render_check as rc  # noqa: E402
from tools import synth_vocab as sv  # noqa: E402

REPORT = Path(__file__).resolve().parents[2] / "docs" / "export_proof.json"
RETRIES = 2  # EffectCraft fails at random under load (C9 P4): a failed render is tried again before it counts as an error


def window_template(effect: str, params: dict) -> ir.Template:
    """The two-slot check reel with `effect` over frames 10 to 40, as render_check's own effect cases."""
    t = rc.template()
    t.effects = [ir.Effect(id="e01", type=effect, start=rc.EFFECT[0], end=rc.EFFECT[1], strength=1.0, params=params)]
    return t


def render(effect: str, params: dict, fill: Path, work: Path):
    last = None
    for n in range(RETRIES):
        try:
            return rc.render_export(window_template(effect, params), fill, work / str(n))
        except Exception as e:  # noqa: BLE001 an engine failure is data, not a stop
            last = e
    raise last


def switches_on(effect: str, skip: str) -> dict:
    """Every on/off setting of `effect` except `skip`, flipped from its default: the base a setting is measured against when the old sweep only
    saw it draw "with every switch on" (that sweep's change came from the switches, not the setting, so the baseline must hold them too)."""
    from app import ec  # noqa: PLC0415
    return {p: not bool(s.get("default")) for p, s in ec.catalogue().get(effect, {}).items() if s["type"] == "bool" and p != skip}


def prove_effect(effect: str, rows: list[tuple[str, dict, dict]], fill: Path, work: Path, done: dict, only: set[str] | None = None, switches: bool = False) -> dict:
    """{"<effect>.<setting>": result} for every setting of `effect` not already in `done`."""
    out: dict = {}
    todo = [(sid, spec, row) for sid, spec, row in rows if f"{effect}.{sid}" not in done and (only is None or f"{effect}.{sid}" in only)]
    if not todo:
        return out
    comp = sv.companions()
    bases: dict[str, object] = {}  # one baseline per companion set (none for most settings)
    for sid, spec, row in todo:
        key = f"{effect}.{sid}"
        value = sv.dealt(row, 0)
        if value is None:
            out[key] = {"peak": None, "error": "no value to deal"}
            continue
        with_ = comp.get(key, {}).get("with", {}) or (switches_on(effect, sid) if switches else {})
        tag = json.dumps(with_, sort_keys=True)
        try:
            if tag not in bases:
                bases[tag] = render(effect, dict(with_), fill, work / f"b{len(bases)}")
            frames = render(effect, {**with_, sid: value}, fill, work / f"s_{abs(hash(sid))}")
            out[key] = {"peak": round(float(rc.diff(frames, bases[tag]).max()), 2)}
        except Exception as e:  # noqa: BLE001
            out[key] = {"peak": None, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    return out


def targets(only: list[str] | None) -> dict[str, list[tuple[str, dict, dict]]]:
    cat = sv.settings()
    return {e: v for e, v in sorted(cat.items()) if not only or e in only}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-j", type=int, default=3)
    ap.add_argument("--only", help="comma-separated effect ids")
    ap.add_argument("--limit", type=int, help="stop after this many effects (a trial run)")
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--ids", type=Path, help="a JSON list of `<effect>.<setting>` ids: only these are measured")
    ap.add_argument("--switches", action="store_true", help="measure each setting over a baseline with every on/off setting of its effect flipped on")
    ap.add_argument("--redo-flat", action="store_true", help="measure again the settings the report says did not draw (after the dealt value changed)")
    a = ap.parse_args()
    report = json.loads(a.report.read_text(encoding="utf-8")) if a.report.exists() else {}
    if a.redo_flat:
        report = {k: r for k, r in report.items() if r["peak"] is not None and r["peak"] > rc.THIN}
    work = Path(tempfile.mkdtemp(prefix="export_proof_"))
    fill = rc.fill_clip(work)
    todo = targets(a.only.split(",") if a.only else None)
    todo = dict(list(todo.items())[: a.limit]) if a.limit else todo
    only = set(json.loads(a.ids.read_text(encoding="utf-8"))) if a.ids else None
    todo = {e: r for e, r in todo.items() if only is None or any(f"{e}.{sid}" in only for sid, _, _ in r)}

    def one(item):
        e, rows = item
        return prove_effect(e, rows, fill, work / e.replace(".", "_"), report, only, a.switches)

    with ThreadPoolExecutor(a.j) as ex:
        for fut in as_completed([ex.submit(one, item) for item in todo.items()]):  # saved as each effect ends: one slow effect holds nothing back
            report.update(fut.result())
            a.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    drew = sum(1 for r in report.values() if r["peak"] is not None and r["peak"] > rc.THIN)
    print(f"{len(report)} settings: {drew} draw, {sum(1 for r in report.values() if r['peak'] is not None and r['peak'] <= rc.THIN)} do not, "
          f"{sum(1 for r in report.values() if r['peak'] is None)} errors")


if __name__ == "__main__":
    main()
