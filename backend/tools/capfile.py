"""The one capability table, docs/capability.json, and how the two measuring tools share it.

A row: {field, id, engine, scope, via, writes, renders, probe, note}, and for a spec row also `spec`.
    via "converter"  measured through app/convert.py (tools/render_check.py): the model's vocabulary, what the converter writes
    via "raw"        measured on an edited project dict (tools/engine_check.py): what the engines draw that the converter does not write yet
    via "spec"       what an effect's settings are (tools/engine_inventory.py --write-params): field "param", id "<effect>.<setting>",
                     `spec` = {id, type, min, max, default, options} as FilmCraft lists it. Nothing is measured: renders is null.
The key is (field, id, engine). A converter row wins over a raw row with the same key, because a converter row implies the engine
draws it; so promoting an id (a converter writer plus its measure) replaces its raw row without a file move."""
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "docs" / "capability.json"
KEYS = {"field", "id", "engine", "scope", "via", "writes", "renders", "probe", "note"}
OPTIONAL = {"spec"}  # only a spec row has it
VIAS = ("converter", "raw", "spec")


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
    is dropped when a converter row holds its key. Rows come in the order of VIAS (converter, raw, spec), each in its old order."""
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


def write(new: list[dict], via: str, drop=None, path: Path = PATH) -> list[dict]:
    """Merge `new` (rows as a tool measured them) into the file and write it; returns the rows of kind `via` that were kept."""
    rows = merge(normalize(read(path), "converter"), normalize(new, via), via, drop)  # an older file's rows have no `via`: converter rows
    path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return [r for r in rows if r["via"] == via]
