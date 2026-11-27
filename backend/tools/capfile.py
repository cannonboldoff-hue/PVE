"""The one capability table, docs/capability.json, and how the two measuring tools share it.

A row: {field, id, engine, scope, via, writes, renders, probe, note}, and for a spec row also `spec`. A row that draws nothing also carries
`why` (and `with`, the companion setting that makes it show): it is kept here when `vocab_gen --prune` takes it off the vocabulary.
    via "converter"  measured through app/convert.py (tools/render_check.py): the model's vocabulary, what the converter writes
    via "raw"        measured on an edited project dict (tools/engine_check.py): what the engines draw that the converter does not write yet
    via "sweep"      one setting of an effect moved by one far value and rendered (tools/render_check.py settings through the converter for
                     FilmCraft, tools/ec_settings.py straight in EffectCraft): field "effect_param", id "<effect>.<setting>" or "...=<option>".
                     Not the model's vocabulary yet (the sampler deals converter rows only), so no test or sampler reads these.
    via "spec"       what an effect's settings are (tools/engine_inventory.py --write-params): field "param", id "<effect>.<setting>",
                     `spec` = {id, type, min, max, default, options} as FilmCraft lists it. Nothing is measured: renders is null.
The key is (field, id, engine). A converter row wins over a raw row with the same key, because a converter row implies the engine
draws it; so promoting an id (a converter writer plus its measure) replaces its raw row without a file move."""
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "docs" / "capability.json"
KEYS = {"field", "id", "engine", "scope", "via", "writes", "renders", "probe", "note"}
OPTIONAL = {"spec", "assumed", "why", "with"}  # a spec row has `spec`; an `assumed` row is one the user decided draws although a measure saw no change (2026-11-25)
VIAS = ("converter", "raw", "sweep", "spec")


def engine_of(row: dict) -> str:
    """EffectCraft draws `ec.*` ids and the text presets; everything else is FilmCraft."""
    return "ec" if row["id"].startswith("ec.") or row["field"] == "text_preset" else "fc"


def key(row: dict) -> tuple[str, str, str]:
    return row["field"], row["id"], row.get("engine") or engine_of(row)


def normalize(rows: list[dict], via: str) -> list[dict]:
    """Every row in the full shape; a value a row already has is kept."""
    if via not in VIAS:
        raise ValueError(f"via must be one of {VIAS}, not {via!r}")
    return [{"engine": engine_of(r), "scope": "in", "via": via, "probe": ""} | r for r in rows]


def read(path: Path = PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def converter_rows(rows: list[dict]) -> list[dict]:
    """The rows the converter's own checks read; a row with no `via` (an older file) is a converter row."""
    return [r for r in rows if r.get("via", "converter") == "converter"]


def merge(old: list[dict], new: list[dict], via: str, drop=None) -> list[dict]:
    """`old` with `new` (rows of kind `via`, already normalized) put in. `drop(row)` names old rows of kind `via` the run owns and
    replaces whole (a full run clears ids that no longer exist). A new converter row replaces a raw row with its key; a new raw row
    is dropped when a converter row holds its key. Rows come in the order of VIAS (converter, raw, sweep, spec), each in its old order."""
    old = [r for r in old if not (drop and r["via"] == via and drop(r))]
    if via == "converter":
        taken = {key(r) for r in new}
        rows = [r for r in old if key(r) not in taken] + new  # a re-measured converter row replaces itself, and takes a raw row's key
    else:
        held = {key(r) for r in old if r["via"] == "converter"}
        new = [r for r in new if key(r) not in held]
        taken = {key(r) for r in new}
        rows = [r for r in old if not (r["via"] == via and key(r) in taken)] + new
    return sorted(rows, key=lambda r: VIAS.index(r["via"]))  # stable: the order inside each kind is kept


REAL = "real footage"  # a note that starts so says the row was measured on the user's own clips (tools/real_check.py), where the synthetic clip saw nothing
UNLICENSED = {"sticker", "emoji", "logo"}  # overlay kinds the converter has no writer for on purpose: there is no licensed source of the picture (C11)
RESWEEP = "re-sweep 2026-11-26"  # ends every note of the C11 re-test (tools/real_sweep.py), so a vocabulary `why` can say the row was tried again with the fixed sweep


NOTE_MAX = 600  # a note is cut to this: a row measured again and again would grow without end
NOTE_HEAD = 200  # of NOTE_MAX, the start of a long note is kept (the original verdict), and the rest is its end (the latest measure, and the RESWEEP tag)


def clip_note(note: str, limit: int = NOTE_MAX) -> str:
    """`note` cut to `limit` characters from its middle, so the start (what was first measured) and the end (the latest re-measure) both stay. A cut from the
    end lost the RESWEEP tag of every row measured three times (C11)."""
    if len(note) <= limit:
        return note
    return note[:NOTE_HEAD] + " ... " + note[-(limit - NOTE_HEAD - 5):]


def assume(measured: dict, was: dict) -> dict:
    """A row the user decided draws (`assumed`), or one seen drawing on real footage, keeps its verdict when a tool measures it again on the synthetic
    clip: the new measure goes into the note, the verdict does not change. A new measure that itself starts with REAL and draws replaces the assumption."""
    if measured["renders"] is True and measured["note"].startswith(REAL):
        return measured  # seen drawing on real footage: that replaces the assumption (C9)
    verdict = {"renders": None, "assumed": True} if was.get("assumed") else {"renders": was["renders"]}
    return measured | verdict | {"note": clip_note(f"{was['note']} | re-measured: renders {measured['renders']}, {measured['note']}")}


def write(new: list[dict], via: str, drop=None, path: Path = PATH) -> list[dict]:
    """Merge `new` (rows as a tool measured them) into the file and write it; returns the rows of kind `via` that were kept."""
    old = normalize(read(path), "converter")  # an older file's rows have no `via`: converter rows
    kept = {key(r): r for r in old if r.get("assumed") or r["note"].startswith(REAL)}
    new = [assume(r, kept[key(r)]) if key(r) in kept else r for r in normalize(new, via)]
    said = {key(r): {k: r[k] for k in ("why", "with") if k in r} for r in old}
    new = [r if r["renders"] is True else said.get(key(r), {}) | r for r in new]  # a re-measure that still draws nothing keeps the reason
    rows = merge(old, new, via, drop)
    path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return [r for r in rows if r["via"] == via]
