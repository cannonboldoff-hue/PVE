"""The EffectCraft side of the converter: what FilmCraft cannot draw itself is rendered here as a clip with alpha.

    text_clip(event, w, h, out_dir)    a text event with its EffectCraft animation presets (anim_in / anim_out)
    generator_clip(effect, frames, w, h, out_dir)   a generated look (lens flare, light sweep, grain) on black

A clip is a ProRes 4444 file with alpha that FilmCraft places on a track above the slots (measured: the alpha composites,
the corner keeps the slot colour). Clips are cached by a hash of what made them, so a run only renders what changed.
EffectCraft's batch render dies at random with a memory error that is not a real shortage, so a render is retried.
Everything is optional: with no EffectCraft binary or no preset files, available() is False and the converter reports
these parts instead."""
import hashlib
import json
import math
import subprocess
from functools import lru_cache
from pathlib import Path

from app import ir

ROOT = Path(__file__).resolve().parents[2]
PRESETS = ROOT / "effectcraft" / "crates" / "engine" / "presets"
FPS = ir.FPS
RETRIES = 5  # EffectCraft's render fails at random; a render that fails five times in a row is a real failure
TIMEOUT = 180  # seconds per EffectCraft call
GENERATORS = ("ec.generate.lensflare", "ec.generate.cclightsweep", "ec.noise.addgrain")  # light on black: they work as overlays
SCREEN = 8  # FilmCraft's blend mode index for Screen (effect.rs BLEND_MODES): light on black adds to what is below


def cli() -> Path | None:
    found = sorted((ROOT / "tools-bin" / "effectcraft").glob("*/effectcraft-cli.exe"))
    return found[-1] if found else None


def _max_key_time(o) -> float:
    """The latest key time (seconds) in a preset: every dict named "keys" maps a property to [[time, value], ...]."""
    best = 0.0
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "keys" and isinstance(v, dict):
                best = max([best] + [float(p[0]) for lst in v.values() if isinstance(lst, list) for p in lst
                                     if isinstance(p, list) and p and isinstance(p[0], (int, float))])
            else:
                best = max(best, _max_key_time(v))
    elif isinstance(o, list):
        best = max([best] + [_max_key_time(x) for x in o])
    return best


@lru_cache(maxsize=1)
def presets() -> dict[str, dict]:
    """EffectCraft's text presets by id: {kind: "animator" (per character or word) | "layer", direction, seconds}."""
    out: dict[str, dict] = {}
    try:
        for name, kind in (("text_animators.json", "animator"), ("transitions.json", "layer")):
            for p in json.loads((PRESETS / name).read_text(encoding="utf-8"))["presets"]:
                out[p["id"]] = {"kind": kind, "direction": p.get("direction", "in"), "seconds": _max_key_time(p)}
    except (OSError, KeyError, json.JSONDecodeError):
        return {}
    return out


def available() -> bool:
    return cli() is not None and bool(presets())


def native_frames(preset: str) -> int:
    """How many frames a preset runs for: its own length, not the template's anim_in_frames."""
    return max(1, math.ceil(presets()[preset]["seconds"] * FPS - 1e-6))


def shown_frames(preset: str, event_frames: int) -> int:
    """How many frames a preset moves for in a text event of this length: its own length, or the whole event for a loop."""
    return min(event_frames, native_frames(preset)) if presets()[preset]["seconds"] > 0 else event_frames


def _run(ops: list[tuple[str, dict]], out: Path) -> bool:
    """Build an EffectCraft project from commands and render it as ProRes 4444 with alpha. True when `out` exists."""
    if out.exists():
        return True
    exe = cli()
    if exe is None:
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    proj = out.with_suffix(".ecproj")
    args = [str(exe), "run", "--empty", "--save-as", str(proj)]
    for cmd, params in ops:
        args += [cmd, json.dumps(params, separators=(",", ":"))]
    try:
        if subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT).returncode:
            return False
        for _ in range(RETRIES):
            r = subprocess.run([str(exe), "render", str(proj), "--comp", "Main", "--out", str(out), "--format", "prores", "--prores", "4444",
                                "--channels", "rgba", "--audio", "off", "--fps", str(FPS)], capture_output=True, text=True, timeout=TIMEOUT)
            if r.returncode == 0 and out.exists():
                return True
            out.unlink(missing_ok=True)
    except (subprocess.SubprocessError, OSError):
        return False
    return False


def _name(ops: list[tuple[str, dict]], frames: int) -> str:
    return "ec_" + hashlib.sha256(json.dumps([ops, frames], sort_keys=True).encode("utf-8")).hexdigest()[:16] + ".mov"


def text_ops(ev: ir.TextEvent, w: int, h: int, frames: int, text: str, point: bool, presets_: tuple[str, str]) -> list[tuple[str, dict]]:
    """EffectCraft commands for one text event: a comp as long as the event, the text, then its presets. The in preset
    starts at the first frame; the out preset starts early enough to end on the last."""
    rest = ev.keys[0].box
    size = max(1.0, ev.style.size * h)
    ax = {"left": 0.0, "center": 0.5, "right": 1.0}.get(ev.style.align, 0.5)
    new = {"text": text, "size": size, "fill": ev.style.fill, "justify": ev.style.align}
    if ev.style.font:
        new["font"] = ev.style.font
    if point:  # the alignment point on the first baseline, as the FilmCraft text layer is placed
        new["position"] = [(rest.x + rest.w * ax) * w, rest.y * h + size * 0.8]
    else:
        new["box"] = [rest.x * w, rest.y * h, rest.w * w * 1.06, rest.h * h]
    ops: list[tuple[str, dict]] = [("comp.new", {"name": "Main", "width": w, "height": h, "frameRate": FPS, "duration": frames / FPS}),
                                   ("layer.newText", new)]
    for side, pid in zip(("in", "out"), presets_):
        if pid == "none":
            continue
        if side == "out":
            ops.append(("time.set", {"time": max(0, frames - native_frames(pid)) / FPS}))
        ops.append(("layer.applyTextPreset", {"preset": pid}) if presets()[pid]["kind"] == "animator" else ("anim.applyBuiltinPreset", {"preset": pid}))
    return ops


def text_clip(ev: ir.TextEvent, w: int, h: int, point: bool, text: str, out_dir: Path) -> Path | None:
    """The text event with its presets as an RGBA clip as long as the event, or None when EffectCraft could not make it."""
    frames = ev.end - ev.start
    ops = text_ops(ev, w, h, frames, text, point, (ev.anim_in.value, ev.anim_out.value))
    out = out_dir / _name(ops, frames)
    return out if _run(ops, out) else None


def generator_clip(effect: str, frames: int, w: int, h: int, out_dir: Path) -> Path | None:
    """A generated look (see GENERATORS) over black for `frames` frames; FilmCraft screens it over the shots."""
    ops = [("comp.new", {"name": "Main", "width": w, "height": h, "frameRate": FPS, "duration": frames / FPS}),
           ("layer.newSolid", {"color": "#000000"}), ("effect.apply", {"effect": effect})]
    out = out_dir / _name(ops, frames)
    return out if _run(ops, out) else None
