import subprocess

import app.clients.ff  # noqa: F401  (puts ffmpeg on PATH)


def way_context() -> dict:
    """What `template_way` looks a vocabulary row up in: the template's effect ids, the converter's catalogue, the converter rows, EffectCraft's catalogue."""
    import json
    from typing import get_args

    from app import convert, ec, ir
    rows = {(r["field"], r["id"]) for r in json.loads(convert.CAPABILITY.read_text(encoding="utf-8")) if r.get("via", "converter") == "converter"}
    return {"effects": set(get_args(ir.EffectType)), "cat": convert.effect_catalogue(), "rows": rows, "ec": ec.catalogue()}


LAYER_FIELDS = {"text": "graphic_text", "shape": "graphic_shape", "motion": "motion", "time_remap": "time_remap"}  # vocabulary field -> converter catalogue key


def template_way(r: dict, ctx: dict) -> bool:
    """True when a vocabulary row has a field in the template and a writer in the converter (the rule of tests/test_c8.py and tests/test_three_way.py)."""
    from app import ir
    f, i, cat = r["field"], r["id"], ctx["cat"]
    if f == "effect":
        return i in ctx["effects"]
    if f in LAYER_FIELDS:  # "text.kerning" or "text.align=Center": a setting of the layer, written from TextEvent.params / Overlay.params / Slot.clip_params
        return i.partition(".")[2].split("=")[0] in cat.get(LAYER_FIELDS[f], {})
    if f == "opacity":  # the clip's own opacity setting: Slot.clip_params["opacity.opacity"]
        return i.partition(".")[2] in cat.get("opacity", {})
    if f == "keyed_param":  # keys on opacity: Key.opacity
        return "opacity" in ir.Key.model_fields
    if f in ("param", "effect_param") and r["engine"] == "fc":
        eff, _, name = i.partition(".")
        return eff in ctx["effects"] and cat.get(eff, {}).get(name.split("=")[0], {}).get("type") in ("float", "angle", "choice", "bool", "color", "point", "wheel", "curve")
    if f in ("param", "effect_param"):
        sid = r["spec"]["id"] if "spec" in r else i.rpartition(".")[2]
        eff = i[: -len(sid) - 1]
        return eff in ctx["effects"] and sid.split("=")[0] in ctx["ec"].get(eff, {})
    return (f, i) in ctx["rows"]


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def clip(path, size="360x640", rate=25, seconds=2, audio=True):
    """A small test clip with a known frame count and, optionally, a sine soundtrack."""
    src = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}"]
    if audio:
        src += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    ff(*src, "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if audio else []), str(path))
    return path
