"""Derive docs/vocabulary.json from docs/capability.json: only what the model may ask for, without the bookkeeping columns.

    .venv\\Scripts\\python -m tools.vocab_gen [--write]

A row is kept when scope is "in", something can write it (the converter writes it, or it is a `via: spec` setting that convert.coerce
writes) and a render showed it drawing (renders is true; a spec setting needs an `effect_param` sweep row that drew, on an effect that
draws). The row loses scope, via, writes and renders, and has no flag: a setting that was not rendered, or rendered and drew nothing,
is left out until a render shows it.
2026-11-25, at the user's request: a setting a sweep rendered that drew nothing with its one far value stays in, marked `drew: false`
(absent means it drew), so the model sees it exists; a setting nobody rendered is still left out.
capability.json stays the one measured source; never edit vocabulary.json by hand."""
import json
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


if __name__ == "__main__":
    vocab = derive(capfile.read())
    print(f"{len(vocab)} rows ({sum(1 for v in vocab if v.get("drew") is False)} swept and drew nothing)")
    if "--write" in sys.argv:
        OUT.write_text(json.dumps(vocab, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
