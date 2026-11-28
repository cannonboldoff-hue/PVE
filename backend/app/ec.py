"""The EffectCraft side of the converter: what FilmCraft cannot draw itself is rendered here as a clip with alpha.

    text_clip(event, w, h, out_dir)    a text event with its EffectCraft animation presets (anim_in / anim_out)
    generator_clip(effect, frames, w, h, out_dir)   a generated look (lens flare, light sweep, grain) on black
    filter_clip(effect, src, frames, w, h, out_dir) a filter (glow, kaleidoscope, ...) applied to a clip of the shot

A clip is a ProRes 4444 file with alpha that FilmCraft places on a track above the slots (measured: the alpha composites,
the corner keeps the slot colour). Clips are cached by a hash of what made them, so a run only renders what changed.
EffectCraft's batch render dies at random with a memory error that is not a real shortage, so a render is retried.
Everything is optional: with no EffectCraft binary or no preset files, available() is False and the converter reports
these parts instead."""
import hashlib
import json
import math
import os
import subprocess
from functools import lru_cache
from pathlib import Path

from app import ir

ROOT = Path(__file__).resolve().parents[2]
PRESETS = ROOT / "effectcraft" / "crates" / "engine" / "presets"
FPS = ir.FPS
RETRIES = 5  # EffectCraft's render fails at random; a render that fails five times in a row is a real failure
TIMEOUT = 180  # seconds per EffectCraft call
GENERATORS = (  # light on black: they work as overlays
    "ec.generate.lensflare", "ec.generate.cclightsweep", "ec.noise.addgrain",
    # C4g, from a render of each over a black solid (2026-11-24, mean light above GEN_LIGHT) and kept to true sources of light or pattern:
    # the others that were bright on black (strobe, find edges, emboss, equalize, colorama, plastic, page turn) are filters
    "ec.generate.checkerboard", "ec.generate.gradientramp", "ec.generate.fourcolor", "ec.generate.cellpattern", "ec.generate.fill",
    "ec.generate.circle", "ec.generate.advancedlightning", "ec.generate.grid", "ec.generate.fractal", "ec.generate.radiowaves",
    "ec.noise.turbulent", "ec.noise.fractal",
    "ec.sim.caustics", "ec.sim.shatter", "ec.sim.waveworld", "ec.sim.ccsnowfall", "ec.sim.cchair", "ec.sim.ccrainfall",
)
SCREEN = 8  # FilmCraft's blend mode index for Screen (effect.rs BLEND_MODES): light on black adds to what is below
# Filters change the shot under them, so they run on a clip of that shot (filter_clip). The settings are the ones that
# showed a clear change on a 270x480 test clip (2026-11-22; mean pixel change 9 to 126 of 255). Motion tile and film burn
# draw nothing at their defaults. shortcut: glow radius is in pixels and was only tried at 270 wide, so a full-size frame
# gets a tighter glow; calibrate against a real glow frame when one is at hand.
FILTER_PARAMS: dict[str, dict[str, float]] = {
    "ec.stylize.glow": {"threshold": 20.0, "radius": 30.0, "intensity": 3.0},
    "ec.stylize.cckaleida": {},
    "ec.stylize.motiontile": {"tileWidth": 50.0, "tileHeight": 50.0, "outputWidth": 200.0, "outputHeight": 200.0},
    "ec.stylize.ccburnfilm": {"burn": 60.0},
    "ec.vr.digitalglitch": {},
    "ec.time.echo": {"numberOfEchoes": 5.0, "echoTime": -0.1},
    # C5c: filters that drew at their defaults in the raw measure (tools/engine_check.py, 2026-11-24); key, OCIO and utility filters are left out
    "ec.blur.cameralens": {},
    "ec.blur.camerashakedeblur": {},
    "ec.blur.compound": {},
    "ec.blur.cccross": {},
    "ec.blur.ccradialfast": {},
    "ec.blur.radial": {},
    "ec.blur.smart": {},
    "ec.blur.ccradial": {},
    "ec.color.blackwhite": {},
    "ec.color.broadcast": {},
    "ec.color.changetocolor": {},
    "ec.color.colorlink": {},
    "ec.color.colorstabilizer": {},
    "ec.color.colorama": {},
    "ec.color.equalize": {},
    "ec.color.cctoner": {},
    "ec.color.photofilter": {},
    "ec.color.tint": {},
    "ec.color.tritone": {},
    "ec.distort.ccsmear": {},
    "ec.distort.displacementmap": {},
    "ec.distort.ccflomotion": {},
    "ec.distort.ccsplit2": {},
    "ec.distort.cclens": {},
    "ec.distort.magnify": {},
    "ec.distort.mirror": {},
    "ec.distort.ccblobbylize": {},
    "ec.distort.ccpageturn": {},
    "ec.distort.ripple": {},
    "ec.distort.cctiler": {},
    "ec.distort.ccsplit": {},
    "ec.distort.turbulentdisplace": {},
    "ec.distort.wavewarp": {},
    "ec.generate.ellipse": {},
    "ec.generate.eyedropperfill": {},
    "ec.generate.cclightrays": {},
    "ec.generate.cclightburst": {},
    "ec.generate.scribble": {},
    "ec.generate.ccthreads": {},
    "ec.noise.curlnoise": {},
    "ec.perspective.3dglasses": {},
    "ec.perspective.beveledges": {},
    "ec.perspective.cccylinder": {},
    "ec.perspective.ccenvironment": {},
    "ec.perspective.ccsphere": {},
    "ec.perspective.ccspotlight": {},
    "ec.sim.ccballaction": {},
    "ec.sim.ccbubbles": {},
    "ec.sim.foam": {},
    "ec.sim.ccmrmercury": {},
    "ec.sim.ccparticlesystems2": {},
    "ec.sim.ccparticleworld": {},
    "ec.sim.particleplayground": {},
    "ec.sim.ccpixelpolly": {},
    "ec.sim.ccdrizzle": {},
    "ec.stylize.ccblockload": {},
    "ec.stylize.brushstrokes": {},
    "ec.stylize.cartoon": {},
    "ec.stylize.ccthreshold": {},
    "ec.stylize.coloremboss": {},
    "ec.stylize.emboss": {},
    "ec.stylize.findedges": {},
    "ec.stylize.cchextile": {},
    "ec.stylize.mosaic": {},
    "ec.stylize.ccmrsmoothie": {},
    "ec.stylize.ccplastic": {},
    "ec.stylize.ccthresholdrgb": {},
    "ec.stylize.strobe": {},
    "ec.stylize.threshold": {},
    "ec.stylize.ccvignette": {},
    "ec.time.pixelmotionblur": {},
    "ec.time.posterizetime": {},
    "ec.time.ccwidetime": {},
    "ec.time.timedifference": {},
    "ec.time.timedisplacement": {},
    "ec.time.timewarp": {},
    # C5d: filters that draw only with a setting changed, found by tools/ec_probe.py (2026-11-24); the setting is the measured default
    "ec.blur.bilateral": {"colorize": False},
    "ec.blur.ccvector": {"type": 1},
    "ec.blur.channel": {"redBlurriness": 50.0},
    "ec.blur.directional": {"length": 50.0},
    "ec.blur.fastbox": {"radius": 50.0},
    "ec.blur.gaussian": {"blurriness": 50.0},
    "ec.blur.unsharp": {"amount": 200.0},
    "ec.color.brightnesscontrast": {"brightness": 50.0},
    "ec.color.cccolorneutralizer": {"darks": 50.0},
    "ec.color.cccoloroffset": {"redPhase": 50.0},
    "ec.color.cckernel": {"k1": 50.0},
    "ec.color.changecolor": {"hueTransform": 50.0},
    "ec.color.channelmixer": {"rr": 400.0},
    "ec.color.colorbalance": {"shadowRed": 50.0},
    "ec.color.colorbalancehls": {"hue": 50.0},
    "ec.color.exposure": {"master/exposure": 50.0},
    "ec.color.gammapedestalgain": {"redGamma": 4.0},
    "ec.color.huesaturation": {"hue": 50.0},
    "ec.color.leavecolor": {"amount": 50.0},
    "ec.color.levels": {"inBlack": 50.0},
    "ec.color.levelsic": {"rgb/rgbInBlack": 50.0},
    "ec.color.lumetri": {"basicCorrection/whiteBalance/temperature": 50.0},
    "ec.color.psarbitrarymap": {"phase": 50.0},
    "ec.color.shadowhighlight": {"moreOptions/shadowTonalWidth": 200.0},
    "ec.color.videolimiter": {"clipLevel": 0},
    "ec.distort.bulge": {"hradius": 200.0},
    "ec.distort.ccbender": {"amount": 50.0},
    "ec.distort.ccbendit": {"bend": 50.0},
    "ec.distort.ccgriddler": {"horizontalScale": 400.0},
    "ec.distort.ccpowerpin": {"expandTop": 50.0},
    "ec.distort.ccripplepulse": {"pulseLevel": 50.0},
    "ec.distort.ccslant": {"slant": 50.0},
    "ec.distort.opticscompensation": {"fieldOfView": 50.0},
    "ec.distort.polar": {"interpolation": 50.0},
    "ec.distort.transform": {"scaleHeight": 400.0},
    "ec.distort.twirl": {"angle": 50.0},
    "ec.distort.upscale": {"scale": 400.0},
    "ec.distort.warp": {"bend": 50.0},
    "ec.generate.ccgluegun": {"strokeWidth": 100.0},
    "ec.noise.median": {"radius": 50.0},
    "ec.noise.noise": {"amount": 50.0},
    "ec.noise.noisehls": {"hue": 50.0},
    "ec.noise.removegrain": {"noiseReductionSettings/passes": 4.0},
    "ec.paint.paint": {"on_transparent": True},
    "ec.perspective.dropshadow": {"shadowOnly": True},
    "ec.perspective.radialshadow": {"shadowOnly": True},
    "ec.sim.carddance": {"xPosition/xPosOffset": 50.0},
    "ec.sim.ccscatterize": {"scatter": 50.0},
    "ec.stylize.ccglass": {"lightIntensity": 400.0},
    "ec.stylize.scatter": {"amount": 50.0},
    # C8: probes from tools/real_check.py on real footage (data/data); {} = defaults, nothing seen yet (assumed by the user, 2026-11-25)
    "ec.noise.noisehlsauto": {"hue": 50.0},
    "ec.sim.ccstarburst": {},
    "ec.color.curves": {},
    "ec.distort.bezierwarp": {},
    "ec.distort.cornerpin": {},
    "ec.distort.meshwarp": {},
    "ec.distort.offset": {},
    "ec.distort.puppet": {},
    "ec.distort.reshape": {},
    "ec.distort.smear": {},
    "ec.distort.twirllegacy": {},
    "ec.generate.vegas": {"preBlur": -50.0},
    "ec.noise.matchgrain": {},
    "ec.noise.noisealpha": {},
    "ec.perspective.bevelalpha": {},
    "ec.stylize.ccrepetile": {},
    "ec.stylize.texturize": {},
    "ec.blur.sharpen": {"amount": 100.0},
    "ec.color.autocolor": {},
    "ec.color.autocontrast": {},
    "ec.color.autolevels": {},
    "ec.color.selectivecolor": {"details/reds/redsCyan": 100.0},
    "ec.color.vibrance": {"vibrance": 50.0},
    "ec.distort.liquify": {"viewFreezeAreaMask": True, "viewMesh": True},
    "ec.distort.spherize": {"radius": 100.0},
    "ec.generate.beam": {"perspective3d": False, "compositeOnOriginal": False},
    "ec.generate.paintbucket": {"viewThreshold": True},
    "ec.generate.stroke": {"paintStyle": 1},
    "ec.generate.writeon": {"brushSize": 100.0},
    "ec.noise.dustscratches": {"radius": 100.0},
    "ec.noise.medianlegacy": {"radius": 100.0},
    "ec.stylize.posterize": {},
    "ec.stylize.roughenedges": {"edgeSharpness": -50.0},
    "ec.time.ccforcemotionblur": {"shutterAngle": -50.0},
    # C11: the transitions play over their window (PROGRESS); the rest draw at their defaults or with the one setting the probe showed (tools/ec_probe.py --c11)
    "ec.channel.arithmetic": {"redValue": 50.0},
    "ec.channel.blend": {},
    "ec.channel.calculations": {"inputChannel": 1},
    "ec.channel.cccomposite": {},
    "ec.channel.combiner": {},
    "ec.channel.compoundarithmetic": {"operator": 1},
    "ec.channel.invert": {},
    "ec.channel.minimax": {"radius": 50.0},
    "ec.channel.removecolormatting": {},
    "ec.channel.setchannels": {"setRedTo": 1},
    "ec.channel.setmatte": {"takeMatteFrom": 0},
    "ec.channel.shiftchannels": {"takeAlphaFrom": 1},
    "ec.channel.solidcomposite": {"blendingMode": 1},
    "ec.color.ociocdl": {"slopeRed": 4.0},
    "ec.color.ociocolorspace": {},
    "ec.color.ociodisplay": {},
    "ec.color.ociofile": {},
    "ec.color.ociolook": {"look": 1},
    "ec.key.advancedspill": {},
    "ec.key.ccsimplewireremoval": {},
    "ec.key.colordifference": {},
    "ec.key.colorrange": {},
    "ec.key.differencematte": {},
    "ec.key.extract": {"blackPoint": 50.0},
    "ec.key.innerouter": {},
    "ec.key.keycleaner": {},
    "ec.key.linearcolor": {},
    "ec.key.screen": {},
    "ec.key.unmult": {"blackLevel": 50.0},
    "ec.keying.keylight": {},
    "ec.matte.mattechoker": {"geometricSoftness1": 16.0},
    "ec.matte.refinehard": {},
    "ec.matte.refinesoft": {},
    "ec.matte.simplechoker": {"view": 1},
    "ec.transition.blockdissolve": {},
    "ec.transition.cardwipe": {},
    "ec.transition.ccglasswipe": {},
    "ec.transition.ccgridwipe": {},
    "ec.transition.ccimagewipe": {},
    "ec.transition.ccjaws": {},
    "ec.transition.cclightwipe": {},
    "ec.transition.cclinesweep": {},
    "ec.transition.ccradialscalewipe": {},
    "ec.transition.ccscalewipe": {},
    "ec.transition.cctwister": {},
    "ec.transition.ccwarpomatic": {},
    "ec.transition.gradientwipe": {},
    "ec.transition.iriswipe": {},
    "ec.transition.linearwipe": {},
    "ec.transition.radialwipe": {},
    "ec.transition.venetian": {},
    "ec.utility.applylut": {},
    "ec.utility.ccoverbrights": {},
    "ec.utility.cineon": {},
    "ec.utility.colorprofileconverter": {"linearizeInputProfile": True},
    "ec.utility.growbounds": {},
    "ec.utility.hdrcompander": {"gain": 4.0},
    "ec.utility.hdrcompression": {},
}
FILTERS = tuple(FILTER_PARAMS)
CAPABILITY = ROOT / "docs" / "capability.json"


@lru_cache(maxsize=1)
def catalogue() -> dict[str, dict[str, dict]]:
    """EffectCraft's settings per effect, {effect id: {setting path: {id, type, default, options?}}}, from the `via: spec` rows of
    docs/capability.json with engine "ec" (tools/ec_inventory.py). There is no range: EffectCraft lists none."""
    try:
        rows = json.loads(CAPABILITY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r.get("via") == "spec" and r.get("engine") == "ec":
            out.setdefault(r["id"][: -len(r["spec"]["id"]) - 1], {})[r["spec"]["id"]] = r["spec"]
    return out


def prop_value(info: dict, v, w: int, h: int):
    """A template value as EffectCraft's `prop.set` takes it for the setting `info`, or None when it does not fit: a number as is, a
    bool, an enum as its option's index (a name or the index), a colour "#RRGGBB" as [r, g, b, 1], a point [x, y] as shares of the
    frame in pixels."""
    kind = info.get("type")
    if kind == "float" and isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if kind == "bool" and isinstance(v, bool):
        return v
    if kind == "choice":
        opts = info.get("options", [])
        if isinstance(v, str) and v in opts:
            return opts.index(v)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(opts):
            return v
    if kind == "color" and isinstance(v, str) and len(v) == 7 and v[0] == "#":
        try:
            return [int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)] + [1.0]
        except ValueError:
            return None
    if kind == "point2" and isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
        return [float(v[0]) * w, float(v[1]) * h]
    return None


def valid(effect: str, params: dict, w: int, h: int) -> tuple[dict, list[str]]:
    """The settings of `params` that the effect has, as {path: prop.set value}, and the keys that were dropped (not a setting of this
    effect, or a value that does not fit it)."""
    cat, out, dropped = catalogue().get(effect, {}), {}, []
    for k, v in params.items():
        val = prop_value(cat[k], v, w, h) if k in cat else None
        if val is None:
            dropped.append(k)
        else:
            out[k] = val
    return out, dropped


def cli() -> Path | None:
    env = os.environ.get("EFFECTCRAFT_CLI")  # a Linux build (Colab) lives outside tools-bin
    if env and Path(env).is_file():
        return Path(env)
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
    tag = f".{os.getpid()}"  # several processes may share one cache folder: each renders under its own names, then renames, so `out` is never half written
    proj, part = out.with_name(out.stem + tag + ".ecproj"), out.with_name(out.stem + tag + ".part.mov")
    args = [str(exe), "run", "--empty", "--save-as", str(proj)]
    for cmd, params in ops:
        args += [cmd, json.dumps(params, separators=(",", ":"))]
    try:
        if subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT).returncode:
            return False
        for _ in range(RETRIES):
            r = subprocess.run([str(exe), "render", str(proj), "--comp", "Main", "--out", str(part), "--format", "prores", "--prores", "4444",
                                "--channels", "rgba", "--audio", "off", "--fps", str(FPS)], capture_output=True, text=True, timeout=TIMEOUT)
            if r.returncode == 0 and part.exists():
                os.replace(part, out)  # another process may have made the same clip meanwhile: same bytes, either one wins
                return True
            part.unlink(missing_ok=True)
    except (subprocess.SubprocessError, OSError):
        return False
    return False


def _name(ops: list[tuple[str, dict]], frames: int, salt: str = "") -> str:
    """The cache name: a hash of what made the clip. salt covers an input file the ops only name by path."""
    return "ec_" + hashlib.sha256(json.dumps([ops, frames, salt], sort_keys=True).encode("utf-8")).hexdigest()[:16] + ".mov"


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
    if ev.behavior != "none":  # a loop over the whole event: it sets expressions on position, rotation, scale or opacity
        ops.append(("anim.applyBuiltinPreset", {"preset": ev.behavior}))
    return ops


def text_clip(ev: ir.TextEvent, w: int, h: int, point: bool, text: str, out_dir: Path) -> Path | None:
    """The text event with its presets as an RGBA clip as long as the event, or None when EffectCraft could not make it."""
    frames = ev.end - ev.start
    ops = text_ops(ev, w, h, frames, text, point, (ev.anim_in.value, ev.anim_out.value))
    out = out_dir / _name(ops, frames)
    return out if _run(ops, out) else None


def generator_clip(effect: str, frames: int, w: int, h: int, out_dir: Path, params: dict | None = None) -> Path | None:
    """A generated look (see GENERATORS) over black for `frames` frames; FilmCraft screens it over the shots. `params` are template
    settings of the effect (see valid)."""
    ops = [("comp.new", {"name": "Main", "width": w, "height": h, "frameRate": FPS, "duration": frames / FPS}),
           ("layer.newSolid", {"color": "#000000"}), ("effect.apply", {"effect": effect})]
    ops += [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": v}) for k, v in valid(effect, params or {}, w, h)[0].items()]
    out = out_dir / _name(ops, frames)
    return out if _run(ops, out) else None


LAYER_PARAMS = ROOT / "docs" / "ec_layer_params.json"
NO_SELF_LAYER: frozenset[str] = frozenset()  # effects that draw worse with the shot as their own picture (filled by the export measure, C9 P3)


@lru_cache(maxsize=1)
def layer_params() -> dict[str, list[str]]:
    """{effect id: [settings of type layer]} (tools/ec_layer_params.py): the pickers for a texture, a map or a noise sample."""
    try:
        return json.loads(LAYER_PARAMS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def mask_ops(masks, w: int, h: int) -> list[tuple[str, dict]]:
    """Layer masks on layer 1 for the effect's masks, so an alpha-driven effect (bevel, rough edges) has an edge to work on. Only an
    ellipse or rectangle with a box, added and not inverted is written. shortcut: polygons, feather, expansion, opacity and inversion are
    not (FilmCraft ignores them for a baked clip too); upgrade when a template needs them on a filter."""
    return [("layer.addMask", {"layer": 1, "shape": "ellipse" if m.shape == "ellipse" else "rect",
                               "rect": [m.box.x * w, m.box.y * h, m.box.w * w, m.box.h * h]})
            for m in masks if m.shape in ("ellipse", "rect") and m.box and m.mode == "add" and not m.inverted]


def _comp(frames: int, w: int, h: int) -> tuple[str, dict]:
    return "comp.new", {"name": "Main", "width": w, "height": h, "frameRate": FPS, "duration": frames / FPS}


def picture_ops(src: Path, frames: int, w: int, h: int) -> list[tuple[str, dict]]:
    """The first ops of a filter project that has a second picture: the shot as a layer at the bottom of the stack."""
    return [_comp(frames, w, h), ("file.import", {"paths": [str(src.resolve())], "addToComp": False}), ("layer.addItem", {"item": src.name})]


def picture_uid(src: Path, frames: int, w: int, h: int) -> int | None:
    """The layer id `picture_ops` gets (EffectCraft numbers layers in creation order, so the same ops get the same id in the real run).
    A layer setting takes that id as its value (measured 2026-11-26: an index or a name is ignored, a layer id is not)."""
    exe = cli()
    if exe is None:
        return None
    args = [str(exe), "run", "--empty"]
    for cmd, params in picture_ops(src, frames, w, h):
        args += [cmd, json.dumps(params, separators=(",", ":"))]
    try:
        r = subprocess.run(args + ["--json"], capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT)
        return int(json.loads(r.stdout)[-1]["result"]["layer"]) if r.returncode == 0 else None
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None


# C11 Q5: an EffectCraft transition applied as a filter plays over its window. Its progress setting is keyed from the first frame to the last
# (prop.addKey on effects/#1/<setting> animates it headless: measured 2026-11-26 on linearwipe, completion 0 to 100 changed the picture by 0 at frame 0,
# 95 at frame 30, monotonically, and it stayed there; a static completion=50 changed it by a constant 41.5).
# effect id -> (setting, value at the first frame, value at the last frame). A last value of None is the frame's half-diagonal in pixels (an iris radius).
# The shot wipes away to `under` (app/export.py: a still of the picture that comes right after the window), or to black at the end of the reel.
# shortcut: the incoming picture is held still while the wipe runs; a moving cross-wipe needs handle frames the slots-only render lacks.
PROGRESS: dict[str, tuple[str, float, float | None]] = {
    **{f"ec.transition.{n}": ("completion", 0.0, 100.0) for n in (
        "blockdissolve", "cardwipe", "ccglasswipe", "ccgridwipe", "ccimagewipe", "ccjaws", "cclightwipe", "cclinesweep", "ccradialscalewipe",
        "cctwister", "ccwarpomatic", "gradientwipe", "linearwipe", "radialwipe", "venetian")},
    "ec.transition.ccscalewipe": ("stretch", 0.0, 100.0),
    "ec.transition.iriswipe": ("outerRadius", 0.0, None),
}


def progress_ops(effect: str, sets: dict, frames: int, w: int, h: int) -> tuple[dict, list[tuple[str, dict]]]:
    """(`sets` without the progress setting, the two keys that play it) for an effect in PROGRESS; (`sets`, []) for any other. A value the template
    gives for the progress setting is read as its end value (how far the wipe goes by the last frame)."""
    if effect not in PROGRESS:
        return sets, []
    path, first, last = PROGRESS[effect]
    if effect == "ec.transition.ccscalewipe":  # stretched from the middle it covers half the frame; from the left edge, all of it (measured 2026-11-26)
        sets = {"center": [0.0, h / 2], **sets}
    end = float(sets[path]) if path in sets else (last if last is not None else math.hypot(w, h) / 2)
    keys = [(0.0, first), ((frames - 1) / FPS, end)]
    return {k: v for k, v in sets.items() if k != path}, [("prop.addKey", {"layer": 1, "path": f"effects/#1/{path}", "time": t, "value": v}) for t, v in keys]


def filter_ops(effect: str, src: Path, frames: int, w: int, h: int, params: dict | None = None, *,
               picture: int | None = None, masks=(), extra: list[tuple[str, object]] = (), under: Path | None = None) -> list[tuple[str, dict]]:
    """The EffectCraft project of one filter: the clip, the filter with its settings, flattened over black. `picture` is the layer id from
    picture_uid: every layer setting of the effect points at it, and the layer is hidden (an effect reads a hidden layer's pixels), so a
    texture or a map the effect needs is the shot itself. `masks` cut the clip (alpha edges for the effect); a masked clip is not flattened
    over black, so FilmCraft shows the slots outside the mask. `extra` is raw `prop.set` pairs for the measuring tools. `under` is a
    picture that stays visible below the clip in place of the black (what a transition reveals); `picture` is then its layer id."""
    if under is not None:
        ops = picture_ops(under, frames, w, h)
    elif picture is not None:
        ops = picture_ops(src, frames, w, h) + [("layer.setSwitch", {"layers": [picture], "switch": "video", "value": False})]
    else:
        ops = [_comp(frames, w, h)]
    ops += [("file.import", {"paths": [str(src.resolve())], "addToComp": True})]
    cuts = mask_ops(masks, w, h)
    ops += cuts
    if effect:  # "" is the clip with no filter: the baseline the measuring tools compare with
        ops += [("effect.apply", {"effect": effect})]
        sets = {**FILTER_PARAMS.get(effect, {}), **valid(effect, params or {}, w, h)[0]}  # the template's settings win over the measured ones
        sets, keys = progress_ops(effect, sets, frames, w, h)  # a transition's progress setting is keyed, not set
        ops += [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": v}) for k, v in sets.items()] + keys
        if picture is not None:
            ops += [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": picture}) for k in layer_params().get(effect, [])]
        ops += [("prop.set", {"layer": 1, "path": f"effects/#1/{k}", "value": v}) for k, v in extra]
    if not cuts and under is None:  # over black: film burn makes the shot transparent, and over the unfiltered slots that would show the shot again
        ops += [("layer.newSolid", {"color": "#000000"}), ("layer.arrange", {"to": "back"})]
    return ops


def filter_clip(effect: str, src: Path, frames: int, w: int, h: int, out_dir: Path, params: dict | None = None, masks=(),
                under: Path | None = None) -> Path | None:
    """`src` (the slots-only render of the filter's window, `frames` long) with a filter from FILTER_PARAMS applied, flattened
    over black, as a clip of the same length; None when EffectCraft could not make it. FilmCraft places it over the slots.
    An effect with a layer setting gets the shot as that layer (filter_ops), or `under` when there is one."""
    if effect not in FILTER_PARAMS or not src.exists():
        return None
    picture = picture_uid(under or src, frames, w, h) if layer_params().get(effect) and effect not in NO_SELF_LAYER else None
    ops = filter_ops(effect, src, frames, w, h, params, picture=picture, masks=masks, under=under)
    salt = "|".join(f"{st.st_size}:{st.st_mtime_ns}" for st in (p.stat() for p in (src, under) if p))
    out = out_dir / _name(ops, frames, salt)
    return out if _run(ops, out) else None


ROTO_BG_INSET = 12  # px from the frame edge for the background strokes
ROTO_FG_RADIUS = 0.06  # foreground stroke radius as a share of the box's smaller side


def roto_strokes(box: ir.Box, w: int, h: int) -> tuple[list[list[float]], list[list[float]]]:
    """Foreground points inside the box (a cross through its middle) and background points on the frame's edge outside it, in pixels.
    Background is empty when the box leaves no room for two edge points: Roto Brush then has nothing to tell the subject from."""
    bx, by, bw, bh = box.x * w, box.y * h, box.w * w, box.h * h
    cx, cy = bx + bw / 2, by + bh / 2
    fg = [[cx, cy - 0.15 * bh], [cx, cy + 0.15 * bh], [cx - 0.15 * bw, cy], [cx + 0.15 * bw, cy]]
    m = ROTO_BG_INSET
    ring = [[m, m], [w / 2, m], [w - m, m], [m, h / 2], [w - m, h / 2], [m, h - m], [w / 2, h - m], [w - m, h - m]]
    pad_x, pad_y = 0.06 * w, 0.06 * h
    bg = [p for p in ring if not (bx - pad_x <= p[0] <= bx + bw + pad_x and by - pad_y <= p[1] <= by + bh + pad_y)]
    return fg, bg if len(bg) >= 2 else []


def roto_clip(src: Path, box: ir.Box, frames: int, w: int, h: int, out_dir: Path, engine: str = "classical") -> Path | None:
    """`src` (the slot's shot, `frames` long) as RGBA with only the subject left: Roto Brush strokes from `box` on the first frame,
    propagated over every frame. `engine` is a Roto Brush model id (classical needs no weights). None when EffectCraft could not
    make it or the box leaves no background to tell the subject from. The matte is the layer's alpha."""
    fg, bg = roto_strokes(box, w, h)
    if not bg or not src.exists():
        return None
    r = max(4.0, min(box.w * w, box.h * h) * ROTO_FG_RADIUS)
    ops = [("comp.new", {"name": "Main", "width": w, "height": h, "frameRate": FPS, "duration": frames / FPS}),
           ("file.import", {"paths": [str(src.resolve())], "addToComp": True}),
           ("roto.model.select", {"id": engine, "wait": True}),
           ("roto.stroke", {"layer": "#1", "kind": "fg", "points": fg, "radius": r, "frame": 0}),
           ("roto.stroke", {"layer": "#1", "kind": "bg", "points": bg, "radius": 12, "frame": 0}),
           ("roto.span", {"layer": "#1", "start": 0, "end": frames - 1}),
           ("roto.propagate", {"layer": "#1", "direction": "forward", "wait": True})]  # wait: without it the tracker runs in the background
    st = src.stat()
    out = out_dir / _name(ops, frames, f"{st.st_size}:{st.st_mtime_ns}")
    return out if _run(ops, out) else None
