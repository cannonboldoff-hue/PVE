"""The EFFECT SETTINGS reference (docs/settings-reference.md), generated from the vocabulary and the `via: spec` rows of docs/capability.json.
It is NOT in the model prompt (C10, 2026-11-26): the model learns the settings from its training targets. The file is for people and for the eval.

One line per effect the template accepts, one entry per setting a template can write (convert.coerce has a form for it) and that
FilmCraft draws. Run `python -m tools.prompt_gen --write` after the table changes; tests/test_promote.py fails until you do."""
import argparse
import json
import re
import sys
from pathlib import Path

from app import convert, ec, ir

PROMPT = Path(__file__).resolve().parents[2] / "docs" / "settings-reference.md"  # not the prompt any more: the name stays so callers and tests keep working
HEAD = "EFFECT SETTINGS (generated from docs/capability.json by tools/prompt_gen.py, do not edit; ranges and defaults are FilmCraft's own)"
EC_HEAD = ("EFFECTCRAFT SETTINGS (generated from docs/capability.json by tools/prompt_gen.py, do not edit; EffectCraft's own setting paths, no ranges; "
           "name = a number, name? = true or false, name# = colour, name@ = [x,y] 0..1 of the frame, name a|b = one option; first %d settings of each)")
EC_MAX = 0  # settings named per EffectCraft effect; 0 leaves the block out. 8 per effect costs 6.2k tokens (Qwen tokenizer, 2026-11-24) on top of 9.1k: too much for a 16k chunk
KINDS = ("float", "angle", "bool", "choice", "color", "point", "wheel", "curve")  # the types convert.coerce has a template form for


def num(x: float) -> str:
    return f"{x:g}"


def default(kind: str, info: dict):
    d = info.get("default") or {}
    return next(iter(d.values()), None) if isinstance(d, dict) else None


def setting(info: dict) -> str:
    """One setting as the model reads it: `name lo..hi =default`, `name a|b|c =a`, `name bool =false`, `name color =#RRGGBB`."""
    kind, name = info["type"], info["id"]
    d = default(kind, info)
    if kind in ("float", "angle"):
        lo, hi = info.get("min"), info.get("max")
        span = f" {num(lo) if lo is not None else ''}..{num(hi) if hi is not None else ''}" if lo is not None or hi is not None else ""
        return f"{name}{span} ={num(d)}" if isinstance(d, (int, float)) else f"{name}{span}"
    if kind == "bool":
        return f"{name} bool ={str(bool(d)).lower()}"
    if kind == "choice":
        opts = info.get("options", [])
        return f"{name} {'|'.join(opts)} ={opts[d] if isinstance(d, int) and 0 <= d < len(opts) else opts[0]}"
    if kind == "point":
        return f"{name} [x,y] 0..1 of the frame"  # the default is FilmCraft's own centre: leave it out to keep it
    if kind == "wheel":
        return f"{name} [x,y] -1..1 =[0,0]"
    if kind == "curve":
        return f"{name} [[x,y],..] 0..1" + (" =straight line" if d else " =none")
    r, g, b = (round(c * 255) for c in (d or [0, 0, 0])[:3])
    return f"{name} color =#{r:02X}{g:02X}{b:02X}"


def flat() -> set[str]:
    """Settings the table says FilmCraft does not draw (effect_param rows with renders false): the sampler (tools/synth_reels.py) does not deal them.
    The prompt no longer uses this: it follows the vocabulary."""
    return {r["id"] for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")) if r["field"] == "effect_param" and r["renders"] is False}


VOCAB = Path(__file__).resolve().parents[2] / "docs" / "vocabulary.json"


def listed() -> set[str]:
    """The FilmCraft settings the vocabulary holds ("effect.setting"). The vocabulary is the authority (the user, 2026-11-26): the prompt teaches exactly
    what is in it, whatever the measured table says about whether a setting drew."""
    rows = json.loads(VOCAB.read_text(encoding="utf-8"))
    return {r["id"] for r in rows if r["engine"] == "fc" and r["field"] in ("param", "effect_param") and "spec" in r}


def lines() -> list[str]:
    cat, ok = convert.effect_catalogue(), listed()
    out = []
    for ty in ir.EffectType.__args__:
        s = [setting(i) for i in cat.get(ty, {}).values() if i["type"] in KINDS and f"{ty}.{i['id']}" in ok]
        if s:
            out.append(f"{ty}: " + "; ".join(s))
    return out


def ec_setting(s: dict) -> str:
    n = s["id"]
    return {"float": n, "bool": n + "?", "color": n + "#", "point2": n + "@"}.get(s["type"]) or f"{n} {'|'.join(s.get('options', []))}"


def ec_lines() -> list[str]:
    if not EC_MAX:
        return []
    cat = ec.catalogue()
    usable = lambda s: s["type"] != "choice" or s.get("options")  # noqa: E731  a choice with no options is a layer picker: not a setting a template can write
    return [f"{ty}: " + "; ".join(ec_setting(s) for s in [s for s in cat[ty].values() if usable(s)][:EC_MAX]) for ty in ir.EffectType.__args__ if ty.startswith("ec.") and cat.get(ty)]


def section() -> str:
    return "\n".join([HEAD, *lines(), *([EC_HEAD % EC_MAX, *ec_lines()] if EC_MAX else [])])


def current(text: str) -> str:
    """The section as it stands in the prompt file: from HEAD's first words to the next indented or blank line."""
    m = re.search(r"^EFFECT SETTINGS \(.*?(?=\n[ \n])", text, re.S | re.M)
    return m.group(0) if m else ""


def write(path: Path = PROMPT) -> str:
    text = path.read_text(encoding="utf-8")
    old = current(text)
    if not old:
        raise SystemExit("no 'EFFECT SETTINGS (' line in the reference file: add one where the section goes")
    new = section()
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return new


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="rewrite the section in docs/settings-reference.md")
    a = ap.parse_args()
    out = write() if a.write else section()
    print(out if not a.write else f"wrote {len(out.splitlines()) - 1} effect lines, {len(out)} chars")
    sys.stdout.flush()
