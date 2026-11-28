"""D1 at scale: deal every row of docs/vocabulary.json across thousands of synthetic reels (the 10,000-reel Colab run, Syntatic.ipynb).

synth_reels.build() already deals the converter rows (transitions, effects, texts, overlays, masks, ...) round-robin over ten reels.
This module adds what build() does not carry, on top of a built template, and measures coverage against the vocabulary itself:

  param          an effect's own setting: each effect that a reel carries also takes PER_EFFECT of its settings, rotated by round, so
                 every setting of every effect is written once enough rounds have passed. Rows marked `drew: false` are dealt too
                 (the user's call, 2026-11-25): the record lists them as `invisible_rows`, because their pixels do not show the label.
  text_behavior  a looping motion on a preset text;  font  a font on a preset text;  slow_motion / fit  on a slot.

Rows with no template form are listed, never faked: raw rows (the engine's own probes: text.*, shape.*, motion.*, opacity, time_remap), effects
`ir.EffectType` lacks, `lut`. `crop` rows are what the collage and camera boxes draw, so a reel with those carries them (implicit)."""
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import get_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ir  # noqa: E402
from tools import synth_reels as sr  # noqa: E402

VOCAB = Path(__file__).resolve().parents[2] / "docs" / "vocabulary.json"
PER_EFFECT = 3  # settings forced onto each effect a reel carries: more per effect fills a reel's frames with settings, fewer needs more rounds
MIN_EXAMPLES = 20  # reels that must carry each row before the data build passes: higher teaches a rare row better but multiplies the reels to render (a chosen number, not measured)
VOCAB_ONLY_EVERY = 10  # one reel in this many swaps one effect for an effect only the vocabulary has: more reels lose a converter effect, fewer starve those rows
CARRIED = {"param", "text_behavior", "font", "slow_motion", "fit"}  # fields this module writes (the rest come from synth_reels.build)
IMPLICIT = {"crop"}  # drawn by the collage / camera boxes whenever a reel has them; no template field
SLOW = ("blend", "flow")  # Slot.slow_motion values besides "sampling"
SAFE = {"ec.distort.upscale.scale": 400.0}  # the sweep's 1000 % made EffectCraft hold about 8 GB on one 544x960 reel (measured 2026-11-27); 400 is value()'s far point, not rendered yet


@lru_cache(maxsize=1)
def rows() -> list[dict]:
    return json.loads(VOCAB.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def companions() -> dict[str, dict]:
    """`<effect>.<setting>` -> {"with": {setting: value}}: written beside a row that draws nothing alone, so its pixels carry the cause.
    The `with` field of the vocabulary row (tools/ec_deps.py finds it)."""
    return {r["id"]: {"with": r["with"]} for r in rows() if r.get("with")}


def key(r: dict) -> str:
    return f"{r['field']}:{r['id']}"


def effect_types() -> set[str]:
    return set(get_args(ir.EffectType))


@lru_cache(maxsize=1)
def settings() -> dict[str, list[tuple[str, dict, dict]]]:
    """effect type -> [(setting key, spec, row)] for every `param` row whose effect `ir.EffectType` has, in row-id order."""
    out: dict[str, list] = {}
    have = effect_types()
    for r in sorted((r for r in rows() if r["field"] == "param"), key=lambda r: r["id"]):
        sid = r["spec"]["id"]
        ty = r["id"][: -len(sid) - 1]
        if ty in have and value(r["spec"], 0) is not None:  # a setting with no value to deal (a choice with no options) has no template form: unrepresentable() lists it
            out.setdefault(ty, []).append((sid, r["spec"], r))
    return out


def vocab_only() -> list[str]:
    """Effects the vocabulary has settings for that synth_reels.build() never places (its table row is not written-and-drawing): deal() carries them."""
    return sorted(set(settings()) - set(sr.capability()["effect"]) - {"lumetri"})


def unrepresentable() -> list[str]:
    """Vocabulary rows no template can carry: they cannot be dealt, so the coverage report lists them instead."""
    from tools import synth_reels  # noqa: PLC0415 (the sampler's own table says which converter rows it deals)
    dealt = {(f, i) for f, ids in synth_reels.capability().items() for i in ids}
    carried = {key(r) for ids in settings().values() for _, _, r in ids}
    only = set(vocab_only())
    out = []
    for r in rows():
        if key(r) in carried or r["field"] in IMPLICIT or (r["field"] == "effect" and r["id"] in only) or (r["field"], r["id"]) in dealt or r["field"] in CARRIED - {"param"}:
            continue
        out.append(key(r))
    return out


def value(spec: dict, k: int, drew_options: list | None = None):
    """A template value for one setting, away from its default and inside its range; k rotates the choice among the several valid ones.
    `drew_options` (the vocabulary row's items that a render showed drawing, C11) narrows a choice to those; empty or None deals any item."""
    kind, d = spec["type"], spec.get("default")
    d = next(iter(d.values()), None) if isinstance(d, dict) else d
    if kind in ("float", "angle"):
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and hi is not None:
            v = round(lo + (hi - lo) * (0.25, 0.75)[k % 2], 2)
            return round(lo + (hi - lo) * (0.75, 0.25)[k % 2], 2) if v == d else v  # never the default: it would draw nothing
        if kind == "angle":
            return (45.0, 135.0, 270.0)[k % 3]
        if isinstance(d, (int, float)) and not isinstance(d, bool):
            return 50.0 if d == 0 else (float(d) * 4 if abs(d) >= 1 else 1.0)  # EffectCraft lists no range: the sweep's own far value
        return 1.0
    if kind == "bool":
        return (not d) if isinstance(d, bool) else True
    if kind == "choice":
        opts = spec.get("options", [])
        others = [o for n, o in enumerate(opts) if n != d]
        others = [o for o in others if o in drew_options] or others if drew_options else others
        return others[k % len(others)] if others else None
    if kind == "color":
        return sr.COLOURS[k % len(sr.COLOURS)]
    if kind in ("point", "point2"):
        return [0.25, 0.75] if k % 2 == 0 else [0.75, 0.25]
    if kind == "wheel":
        return [0.4, -0.4]
    if kind == "curve":
        return [[0.0, 0.0], [0.5, 0.7], [1.0, 1.0]]
    return None


@lru_cache(maxsize=1)
def known_values() -> dict[str, object]:
    """`<effect>.<setting>` -> a value a real-footage sweep saw change the picture (the sweep row's probe, "<setting>=<value>"). Only numbers, switches and
    colours: a dropdown has `drew_options`, and a point is in the engine's pixels, not a template's shares. The export proof (tools/export_proof.py, 2026-11-27)
    found 534 settings the range's quarter or three-quarter point left flat, and some where that point is the default itself."""
    out: dict[str, object] = {}
    kinds = {r["id"]: r["spec"]["type"] for r in rows() if r["field"] == "param"}
    for r in json.loads(sr.convert.CAPABILITY.read_text(encoding="utf-8")):
        if r.get("via") != "sweep" or r["renders"] is not True or "=" in r["id"] or "=" not in r["probe"] or r["id"] not in kinds:
            continue
        raw = r["probe"].partition("=")[2].split(" (")[0]
        try:
            v = json.loads(raw.lower() if raw in ("True", "False") else raw)
        except ValueError:
            continue
        kind = kinds[r["id"]]
        if kind in ("float", "angle") and isinstance(v, (int, float)) and not isinstance(v, bool) or kind == "bool" and isinstance(v, bool):
            out[r["id"]] = v
        elif kind == "color" and isinstance(v, list) and len(v) >= 3:
            out[r["id"]] = "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02X}" for c in v[:3])
    return out


def dealt(row: dict, k: int):
    """The template value for one vocabulary row: a SAFE cap, else a value a sweep saw draw, else `value` (the range's quarter or three-quarter point)."""
    if row["id"] in SAFE:
        return SAFE[row["id"]]
    known = known_values().get(row["id"])
    return known if known is not None else value(row["spec"], k, row.get("drew_options"))


def ids(field: str) -> list[str]:
    return [r["id"] for r in rows() if r["field"] == field]


def deal(t: ir.Template, r: int, rnd: int) -> ir.Template:
    """Write this reel's share of the carried vocabulary fields onto a template built by synth_reels.build (r: reel number, rnd: its round)."""
    cat = settings()
    extra = vocab_only()
    if extra and r % VOCAB_ONLY_EVERY == 0:  # the last effect that is not a colour grade becomes one of the effects build() cannot place
        host = next(e for e in reversed(t.effects) if e.type.value != "lumetri")
        host.type, host.params, host.strength, host.masks = ir.F[ir.EffectType](value=extra[(r // VOCAB_ONLY_EVERY) % len(extra)]), {}, 1.0, []
    for e in t.effects:
        lst = cat.get(e.type.value)
        for i in range(min(PER_EFFECT, len(lst or []))):
            sid, spec, row = lst[(PER_EFFECT * rnd + i) % len(lst)]
            v = dealt(row, rnd + i)
            if v is not None:
                e.params.setdefault(sid, v)  # a value build() chose to make the effect visible stays
                for cp, cv in companions().get(f"{e.type.value}.{sid}", {}).get("with", {}).items():
                    e.params.setdefault(cp, cv)
    behaviours, fonts = ids("text_behavior"), ids("font")
    for i, x in enumerate(x for x in t.texts if x.anim_in.value != "none"):  # texts that carry a text_style row are left as they are
        x.behavior = behaviours[(r + 7 * i) % len(behaviours)]
        x.style = x.style.model_copy(update={"font": fonts[(r + i) % len(fonts)]})
    for s in t.slots:
        if any(f < 1 for _, f in s.speed):
            s.slow_motion = SLOW[r % len(SLOW)]
    t.slots[0].fit = "fit" if r % 2 == 0 else "native"
    return t


def carries(t: ir.Template) -> set[str]:
    """The `field:id` vocabulary keys of the carried fields this template writes."""
    c = {f"param:{e.type.value}.{k}" for e in t.effects for k in e.params}
    c |= {f"text_behavior:{x.behavior}" for x in t.texts if x.behavior != "none"}
    c |= {f"font:{x.style.font}" for x in t.texts}
    c |= {f"slow_motion:{s.slow_motion}" for s in t.slots if s.slow_motion != "sampling"}
    c |= {"fit:fit"} if any(s.fit == "fit" for s in t.slots) else set()
    return c


def all_covers(t: ir.Template) -> set[str]:
    """Every vocabulary key the template uses: synth_reels.covers (the converter rows) plus carries (the rest)."""
    t = t.model_copy(update={"effects": [e for e in t.effects if e.start < e.end]})  # an effect whose window is empty (build() can start one past the last frame) is in no picture: it teaches nothing
    c = {f"{f}:{i}" for f, i in sr.covers(t)} | carries(t)
    if any(s.layout.value != "single" or s.camera_path for s in t.slots):
        c |= {f"crop:{i}" for i in ids("crop")}
    return c


def dealt_keys() -> set[str]:
    """Every vocabulary key a template can carry (`drew: false` rows included, the user's call): what the data must teach."""
    return {key(r) for r in rows()} - set(unrepresentable())


def under_covered(counts: Counter, n: int = MIN_EXAMPLES) -> list[str]:
    """The vocabulary keys that fewer than n planned reels carry. With a short prompt (C10) the weights are the only place a row lives."""
    return sorted(k for k in dealt_keys() if counts[k] < n)


def invisible(keys: set[str]) -> list[str]:
    """The keys of a reel whose vocabulary row says it drew nothing in its sweep render."""
    no = {key(r) for r in rows() if r.get("drew") is False}
    return sorted(keys & no)
