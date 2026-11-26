"""What docs/capability.json says the model could be allowed to ask for, and how docs/vocabulary.json differs from it.

Since 2026-11-26 docs/vocabulary.json is NOT derived from the table: it is the authority and the converter and the engine are held to it. `derive`
stays as the measured view that `drift` compares the vocabulary with. (Older text below describes how the file was first made.)

    .venv\\Scripts\\python -m tools.vocab_gen [--write]

A row is kept when scope is "in", something can write it (the converter writes it, or it is a `via: spec` setting that convert.coerce
writes) and a render showed it drawing (renders is true; a spec setting needs an `effect_param` sweep row that drew, on an effect that
draws). The row loses scope, via, writes and renders, and has no flag: a setting that was not rendered, or rendered and drew nothing,
is left out until a render shows it.
2026-11-25, at the user's request: a setting a sweep rendered that drew nothing with its one far value stays in, marked `drew: false`
(absent means it drew), so the model sees it exists; a setting nobody rendered is still left out.
capability.json stays the one measured source; never edit vocabulary.json by hand.
2026-11-26: a `drew: false` EffectCraft setting may carry `with` ({"<companion setting>": value}): the setting that makes it show (tools/ec_deps.py finds it,
tools/synth_vocab.py deals the two together). `drew` set or cleared by `set_flags` drops `with` and `why` from a row that draws."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import capfile  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "docs" / "vocabulary.json"


def good(r: dict) -> bool:
    """A render showed it drawing, or the user decided it draws (`assumed`: a measure saw no change, 2026-11-25, and the first test was too weak)."""
    return r["renders"] is True or bool(r.get("assumed"))


def derive(rows: list[dict]) -> list[dict]:
    """The rows the model may name. `drew: false` marks a row no render showed drawing: measured flat, or never swept (2026-11-25, at the user's
    request: nobody knows how to test these, so they stay in and the converter writes them; absent means a render showed it drawing)."""
    # an effect a template can write: a spec setting of any other effect has nowhere to go
    usable = {(r["engine"], r["id"]) for r in rows
              if r["field"] == "effect" and r["scope"] == "in" and r["writes"] and good(r)}
    # an effect that rendered and drew nothing, or one the user decided draws (`assumed`), was never swept: its settings stay, marked drew false
    unsure_fx = {(r["engine"], r["id"]) for r in rows if r["field"] == "effect" and r["scope"] == "in" and r["writes"]
                 and (r["renders"] is False or r.get("assumed"))}
    # what the setting sweeps found: an effect_param row is "<effect>.<setting>" or "<effect>.<setting>=<option>"
    shown = {(r["engine"], r["id"].split("=")[0]) for r in rows if r["field"] == "effect_param" and r["renders"] is True}
    weak = {(r["engine"], r["id"].split("=")[0]) for r in rows if r["field"] == "effect_param" and (r["renders"] is False or r.get("assumed"))} - shown
    folded = {(r["engine"], r["id"]) for r in rows if r["via"] == "spec"}  # a sweep row of a spec setting lives on that setting's row
    out = []
    for r in rows:
        if r["field"] == "effect_param" and (r["engine"], r["id"].split("=")[0]) in folded:
            continue
        if r["scope"] != "in" or not r["writes"] and r["via"] != "spec":
            continue
        v = {"engine": r["engine"], "field": r["field"], "id": r["id"]}
        if "spec" in r:
            parent, key = (r["engine"], r["id"][: -len(r["spec"]["id"]) - 1]), (r["engine"], r["id"])
            if parent not in usable | unsure_fx:
                continue
            if key in shown:
                pass
            elif key in weak or parent in unsure_fx:
                v["drew"] = False
            else:
                continue  # an unswept setting of an effect a render showed drawing: left out until a render shows it
            v["spec"] = r["spec"]
        elif r["renders"] is False or r.get("assumed"):  # writable, but no render showed it: kept so the model sees it exists
            v["drew"] = False
        elif r["renders"] is not True:
            continue
        if r.get("probe"):
            v["probe"] = r["probe"]  # the setting that made it visible
        out.append(v)
    return out


def keys(rows: list[dict]) -> set[tuple[str, str, str]]:
    return {(r["engine"], r["field"], r["id"]) for r in rows}


def drift(vocab: list[dict], rows: list[dict]) -> dict[str, list]:
    """How the vocabulary and the measured table differ. The vocabulary is the authority (2026-11-26, the user: the engine and the converter run
    according to it, not the other way round), so this only REPORTS; it never changes docs/vocabulary.json.
        not_in_table   vocabulary rows with no row in capability.json: the converter and engine have no evidence for them
        could_add      rows `derive` would put on the menu that the vocabulary lacks (measured drawing, writable, in scope)
        flag_stale     rows whose `drew` flag disagrees with the table (a render now shows the row drawing, or the reverse)"""
    table, derived = keys(rows), {(v["engine"], v["field"], v["id"]): v for v in derive(rows)}
    have = {(v["engine"], v["field"], v["id"]): v for v in vocab}
    return {"not_in_table": sorted(set(have) - table), "could_add": sorted(set(derived) - set(have)),
            "flag_stale": sorted(k for k in set(have) & set(derived) if have[k].get("drew") != derived[k].get("drew"))}


def set_flags(vocab: list[dict], rows: list[dict]) -> list[dict]:
    """`drew` and `probe` set or cleared on rows already in `vocab`, from what the table now shows. Never adds or removes a row."""
    derived = {(v["engine"], v["field"], v["id"]): v for v in derive(rows)}
    out = []
    for v in vocab:
        v = dict(v)
        m = derived.get((v["engine"], v["field"], v["id"]))
        if m is not None:
            v.pop("drew", None)
            v.update({k: m[k] for k in ("drew", "probe") if k in m})
            if "drew" not in v:
                v.pop("why", None)  # a row that now draws has no reason to give, and needs no companion setting
                v.pop("with", None)
        out.append(v)
    return out


def add_missing(vocab: list[dict], rows: list[dict]) -> list[dict]:
    """The `could_add` rows appended to `vocab`, each after the last row of its own effect (or at the end when the effect has none). Never removes or moves a row."""
    out = list(vocab)
    have = keys(out)
    for v in derive(rows):
        if (v["engine"], v["field"], v["id"]) in have:
            continue
        parent = v["id"][: -len(v["spec"]["id"]) - 1] + "." if "spec" in v else None
        at = max((i for i, o in enumerate(out) if parent and o["engine"] == v["engine"] and o["id"].startswith(parent)), default=len(out) - 1)
        out.insert(at + 1, v)
    return out


NO_INPUT = "needs an input no template field gives (mesh points, pins, curve points, masks, a noise or texture layer): nothing showed on any of the four fixtures (C9 P2)"
STORED = "the engine stores the value and draws nothing at any value (C9 P1)"
WHY_NAMED = {("fc", "effect", "track_matte"): "needs a matte track, and the template has no form for one (C9 P3)",
             ("fc", "motion", "motion.anti_flicker"): STORED, ("fc", "time_remap", "time_remap.speed"): STORED}


def why_rows(vocab: list[dict], rows: list[dict]) -> list[dict]:
    """Every `drew: false` row gets a `why` saying what was tried and what it showed; a row that draws has none (the user, 2026-11-26).
    Named rows have their reason above; a setting takes the route and best peak from its own sweep rows (never one that drew: it would not be flagged);
    a setting nobody swept says so. A row with nothing to go on gets the plain statement that no render showed it."""
    sweeps: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        if r["via"] == "sweep":
            sweeps.setdefault((r["engine"], r["id"].split("=")[0]), []).append(r)
    effect = {(r["engine"], r["id"]): r for r in rows if r["field"] == "effect" and r["via"] == "converter"}
    out = []
    for v in vocab:
        v = dict(v)
        if v.get("drew") is not False:
            v.pop("why", None)
            v.pop("with", None)
        elif (v["engine"], v["field"], v["id"]) in WHY_NAMED:
            v["why"] = WHY_NAMED[(v["engine"], v["field"], v["id"])]
        elif v["field"] == "effect" and v["engine"] == "ec":
            v["why"] = NO_INPUT
        elif v["field"] == "param" and (swept := sweeps.get((v["engine"], v["id"]))):
            note = " ".join(r["note"] for r in swept if not r["renders"])
            route = (re.search(r"real footage \(data/data\),? ([^:]+):", note) or re.search(r"(measured no visible change)", note))
            peak = re.findall(r"best(?: peak)? (\d+(?:\.\d+)?)", note)
            v["why"] = f"swept on real footage ({route.group(1) if route else 'EffectCraft direct'}): no change at any value" + (f", best peak {max(map(float, peak)):g}" if peak else "")
        elif v["field"] == "param":
            parent = effect.get((v["engine"], v["id"][: -len(v["spec"]["id"]) - 1]), {})
            v["why"] = "never swept one setting at a time" + ("" if parent.get("renders") is True else ": its effect draws nothing, so there was no base to compare against")
        else:
            v["why"] = "no render showed it drawing (capability.json has the measure)"
        out.append(v)
    return out


def save(vocab: list[dict]) -> None:
    OUT.write_text(json.dumps(vocab, indent=1, ensure_ascii=False) + chr(10), encoding="utf-8")


if __name__ == "__main__":
    vocab = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
    d = drift(vocab, capfile.read())
    print(f"{len(vocab)} vocabulary rows ({sum(1 for v in vocab if v.get('drew') is False)} drew false); the vocabulary is the authority and this tool never writes it unless a flag below is given")
    print({k: len(v) for k, v in d.items()})
    if "--flags" in sys.argv:  # only after the user says so: set or clear `drew` and `probe` on rows that are already there; never add or remove a row
        vocab = set_flags(vocab, capfile.read())  # kept, so --flags --add apply one after the other
        save(vocab)
        print("flags updated; rows unchanged:", len(vocab))
    if "--why" in sys.argv:  # a reason on every row that still draws nothing, from the sweep rows; clears it from a row that now draws
        vocab = why_rows(vocab, capfile.read())
        save(vocab)
        print("why set on", sum(1 for v in vocab if "why" in v), "rows")
    if "--add" in sys.argv:  # only after the user says so: append the rows measured drawing that the vocabulary lacks
        new = add_missing(vocab, capfile.read())
        save(new)
        print("rows added:", len(new) - len(vocab))
