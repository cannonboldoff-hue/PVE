"""Intermediate representation of a reference reel: Evidence -> Observed -> Template -> Delta.
Every time is an integer frame at config.FPS (docs/mvp-plan.md 3.3). Seconds appear only at the edges via f2s."""
import hashlib
import json
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator

from . import config

FPS = config.FPS
T = TypeVar("T")


def f2s(frame: int | float) -> float:
    return frame / FPS


def s2f(seconds: float) -> int:
    return int(round(seconds * FPS))


# closed vocabularies; each has "other", and an "other" value always carries raw
# Transition, effect and text-animation ids are FilmCraft / EffectCraft's own (docs/model-prompt.md), so the converter
# writes them without a translation table. A direction is params["direction"] ("From North" | "From East" | ...).
TransitionType = Literal[
    "cut",
    # dissolve
    "cross_dissolve", "additive_dissolve", "blur_dissolve", "film_dissolve", "dip_to_black", "dip_to_white",
    "dip_to_color", "luma_fade", "burn_alpha", "mosaic_transition",
    # slide
    "slide", "push", "whip", "split", "stretch", "roll", "roll_3d", "film_roll",
    # motion
    "block_motion", "flip_motion", "fold_motion", "pop_motion", "pull_motion", "spin_motion", "spring_motion",
    "travel_motion",
    # lights
    "flash", "cross_zoom", "zoom_blur", "radial_blur", "directional_blur_transition", "lens_blur", "glow", "flare",
    "light_leak", "light_sweep", "chroma_leak", "burn_chroma", "phosphor", "ray", "solarize", "stripe",
    # grunge
    "glitch", "chaos", "earthquake", "flicker", "glass", "grunge", "kaleidoscope", "liquid_distortion", "tv_power",
    "vhs_damage",
    # transformers
    "spin_3d", "spinback_3d", "frame", "louver", "mirror_transition", "page_peel", "slice", "wave",
    # wipe
    "linear_wipe", "soft_wipe", "clock_wipe", "radial_wipe", "panel_wipe", "plateau_wipe", "stretch_wipe", "star_wipe",
    "neon_wipe",
    # iris
    "iris_round", "iris_box", "iris_diamond", "iris_cross", "barn_doors", "center_split", "inset",
    # C8: raw rows that drew in the engine's own test (inside max 53 to 74) but had no template id; the converter writes them like any other transition
    "text_animator", "typewriter", "morph_cut", "motion_camera", "motion_tween", "shape_dissolve", "shape_flow",
    "other",
]
EffectType = Literal[
    # lights
    "rgb_split", "light_leaks", "edge_glow", "echo_glow", "wonder_glow", "glint", "volumetric_rays",
    "ec.generate.lensflare", "ec.generate.cclightsweep", "ec.stylize.glow",
    # blur
    "gaussian_blur", "directional_blur", "bokeh_blur", "focus_blur", "channel_blur",
    # colour
    "vignette", "tint", "black_white", "invert", "color_pass", "brightness_contrast",
    # distort
    "lens_distortion", "magnify", "mirror", "spherize", "twirl", "wave_warp", "turbulent_displace",
    # stylize
    "strobe", "mosaic", "posterize", "find_edges", "roughen_edges", "brush_strokes", "ec.stylize.cckaleida",
    "ec.stylize.motiontile", "ec.stylize.ccburnfilm",
    # noise
    "noise", "ec.noise.addgrain", "ec.vr.digitalglitch",
    # time
    "posterize_time", "ec.time.echo",
    # motion
    "camera_shake", "wiggle", "spin", "rotate_3d", "horizontal_flip", "vertical_flip",
    # C4b: colour grade and correction. "lumetri" is FilmCraft's Color Grading; its params (exposure, look, ...) are in
    # the `via: spec` rows of docs/capability.json and docs/model-prompt.md
    "lumetri", "levels", "proc_amp", "gamma_correction", "asc_cdl", "channel_mix", "color_replace", "extract",
    # C4b: sharpen, softer blur, generated and lit looks, shape
    "sharpen", "unsharp_mask", "compound_blur", "color_emboss", "four_color_gradient", "gradient", "lens_flare",
    "lighting_effects", "rounded_crop", "basic_3d",
    # C7c: FilmCraft effects the raw sweep showed drawing (tools/engine_check.py), now written by the converter and measured through it
    "transform", "luma_key", "simple_text", "reduce_interlace_flicker", "alpha_adjust", "grow", "shrink", "move", "spacer", "cineon_converter", "clone", "stroke",
    # C4f: keying. An instruction for the user's shot, not a look: the colour to take out of it (params key_color / color, tolerance)
    "ultra_key", "color_key",
    # C4g: EffectCraft generators and particles, light or pattern drawn on black and screened over the shots (app/ec.py GENERATORS)
    "ec.generate.checkerboard", "ec.generate.gradientramp", "ec.generate.fourcolor", "ec.generate.cellpattern", "ec.generate.fill",
    "ec.generate.circle", "ec.generate.advancedlightning", "ec.generate.grid", "ec.generate.fractal", "ec.generate.radiowaves",
    "ec.noise.turbulent", "ec.noise.fractal",
    "ec.sim.caustics", "ec.sim.shatter", "ec.sim.waveworld", "ec.sim.ccsnowfall", "ec.sim.cchair", "ec.sim.ccrainfall",
    # C5c: EffectCraft filters (they change the shot under them: drawn at export by app/export.py)
    # blur
    "ec.blur.cameralens", "ec.blur.camerashakedeblur", "ec.blur.compound", "ec.blur.cccross", "ec.blur.ccradialfast", "ec.blur.radial", "ec.blur.smart", "ec.blur.ccradial",
    # color
    "ec.color.blackwhite", "ec.color.broadcast", "ec.color.changetocolor", "ec.color.colorlink", "ec.color.colorstabilizer", "ec.color.colorama", "ec.color.equalize", "ec.color.cctoner", "ec.color.photofilter", "ec.color.tint", "ec.color.tritone",
    # distort
    "ec.distort.ccsmear", "ec.distort.displacementmap", "ec.distort.ccflomotion", "ec.distort.ccsplit2", "ec.distort.cclens", "ec.distort.magnify", "ec.distort.mirror", "ec.distort.ccblobbylize", "ec.distort.ccpageturn", "ec.distort.ripple", "ec.distort.cctiler", "ec.distort.ccsplit", "ec.distort.turbulentdisplace", "ec.distort.wavewarp",
    # generate
    "ec.generate.ellipse", "ec.generate.eyedropperfill", "ec.generate.cclightrays", "ec.generate.cclightburst", "ec.generate.scribble", "ec.generate.ccthreads",
    # noise
    "ec.noise.curlnoise",
    # perspective
    "ec.perspective.3dglasses", "ec.perspective.beveledges", "ec.perspective.cccylinder", "ec.perspective.ccenvironment", "ec.perspective.ccsphere", "ec.perspective.ccspotlight",
    # sim
    "ec.sim.ccballaction", "ec.sim.ccbubbles", "ec.sim.foam", "ec.sim.ccmrmercury", "ec.sim.ccparticlesystems2", "ec.sim.ccparticleworld", "ec.sim.particleplayground", "ec.sim.ccpixelpolly", "ec.sim.ccdrizzle",
    # stylize
    "ec.stylize.ccblockload", "ec.stylize.brushstrokes", "ec.stylize.cartoon", "ec.stylize.ccthreshold", "ec.stylize.coloremboss", "ec.stylize.emboss", "ec.stylize.findedges", "ec.stylize.cchextile", "ec.stylize.mosaic", "ec.stylize.ccmrsmoothie", "ec.stylize.ccplastic", "ec.stylize.ccthresholdrgb", "ec.stylize.strobe", "ec.stylize.threshold", "ec.stylize.ccvignette",
    # time
    "ec.time.pixelmotionblur", "ec.time.posterizetime", "ec.time.ccwidetime", "ec.time.timedifference", "ec.time.timedisplacement", "ec.time.timewarp",
    # C5d: EffectCraft filters that draw with one setting changed (it is their default here)
    # blur
    "ec.blur.bilateral", "ec.blur.ccvector", "ec.blur.channel", "ec.blur.directional", "ec.blur.fastbox", "ec.blur.gaussian", "ec.blur.unsharp",
    # color
    "ec.color.brightnesscontrast", "ec.color.cccolorneutralizer", "ec.color.cccoloroffset", "ec.color.cckernel", "ec.color.changecolor", "ec.color.channelmixer", "ec.color.colorbalance", "ec.color.colorbalancehls", "ec.color.exposure", "ec.color.gammapedestalgain", "ec.color.huesaturation", "ec.color.leavecolor", "ec.color.levels", "ec.color.levelsic", "ec.color.lumetri", "ec.color.psarbitrarymap", "ec.color.shadowhighlight", "ec.color.videolimiter",
    # distort
    "ec.distort.bulge", "ec.distort.ccbender", "ec.distort.ccbendit", "ec.distort.ccgriddler", "ec.distort.ccpowerpin", "ec.distort.ccripplepulse", "ec.distort.ccslant", "ec.distort.opticscompensation", "ec.distort.polar", "ec.distort.transform", "ec.distort.twirl", "ec.distort.upscale", "ec.distort.warp",
    # generate
    "ec.generate.ccgluegun",
    # noise
    "ec.noise.median", "ec.noise.noise", "ec.noise.noisehls", "ec.noise.removegrain",
    # paint
    "ec.paint.paint",
    # perspective
    "ec.perspective.dropshadow", "ec.perspective.radialshadow",
    # sim
    "ec.sim.carddance", "ec.sim.ccscatterize",
    # stylize
    "ec.stylize.ccglass", "ec.stylize.scatter",
    # C8 (2026-11-25): effects the first sweep called flat; real footage showed 20 drawing, the rest are the user's decision (assumed)
    "ec.noise.noisehlsauto", "ec.sim.ccstarburst", "offset", "track_matte", "corner_pin", "ec.color.curves", "ec.distort.bezierwarp", "ec.distort.cornerpin", "ec.distort.meshwarp", "ec.distort.offset", "ec.distort.puppet", "ec.distort.reshape", "ec.distort.smear", "ec.distort.twirllegacy", "ec.generate.vegas", "ec.noise.matchgrain", "ec.noise.noisealpha", "ec.perspective.bevelalpha", "ec.stylize.ccrepetile", "ec.stylize.texturize", "drop_shadow", "long_shadow", "video_limiter", "ec.blur.sharpen", "ec.color.autocolor", "ec.color.autocontrast", "ec.color.autolevels", "ec.color.selectivecolor", "ec.color.vibrance", "ec.distort.liquify", "ec.distort.spherize", "ec.generate.beam", "ec.generate.paintbucket", "ec.generate.stroke", "ec.generate.writeon", "ec.noise.dustscratches", "ec.noise.medianlegacy", "ec.stylize.posterize", "ec.stylize.roughenedges", "ec.time.ccforcemotionblur",
    # C11 (2026-11-26, the user: D2): EffectCraft transitions (progress keyed over the window, ec.PROGRESS), keying, matte, channel and colour-management tools
    "ec.channel.arithmetic", "ec.channel.blend", "ec.channel.calculations", "ec.channel.cccomposite", "ec.channel.combiner", "ec.channel.compoundarithmetic", "ec.channel.invert", "ec.channel.minimax", "ec.channel.removecolormatting", "ec.channel.setchannels", "ec.channel.setmatte", "ec.channel.shiftchannels", "ec.channel.solidcomposite",
    "ec.color.ociocdl", "ec.color.ociocolorspace", "ec.color.ociodisplay", "ec.color.ociofile", "ec.color.ociolook",
    "ec.key.advancedspill", "ec.key.ccsimplewireremoval", "ec.key.colordifference", "ec.key.colorrange", "ec.key.differencematte", "ec.key.extract", "ec.key.innerouter", "ec.key.keycleaner", "ec.key.linearcolor", "ec.key.screen", "ec.key.unmult",
    "ec.keying.keylight",
    "ec.matte.mattechoker", "ec.matte.refinehard", "ec.matte.refinesoft", "ec.matte.simplechoker",
    "ec.transition.blockdissolve", "ec.transition.cardwipe", "ec.transition.ccglasswipe", "ec.transition.ccgridwipe", "ec.transition.ccimagewipe", "ec.transition.ccjaws", "ec.transition.cclightwipe", "ec.transition.cclinesweep", "ec.transition.ccradialscalewipe", "ec.transition.ccscalewipe", "ec.transition.cctwister", "ec.transition.ccwarpomatic", "ec.transition.gradientwipe", "ec.transition.iriswipe", "ec.transition.linearwipe", "ec.transition.radialwipe", "ec.transition.venetian",
    "ec.utility.applylut", "ec.utility.ccoverbrights", "ec.utility.cineon", "ec.utility.colorprofileconverter", "ec.utility.growbounds", "ec.utility.hdrcompander", "ec.utility.hdrcompression",
    "other",
]
CameraMove = Literal["static", "zoom_in", "zoom_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "handheld",
                     "shake", "other"]
# EffectCraft text-animator and transition presets. Slides and pops are not ids: they are the text's `keys`.
# Karaoke-style word lighting is `words` + `highlight`.
TextAnim = Literal[
    "none", "typewriter", "fadeUpCharacters", "bounceInWords", "trackingIn", "scramble", "blurIn", "jitter",
    "dropInLines",
    "fadeIn", "wipeInFromLeft", "wipeInFromRight", "wipeInFromTop", "wipeInFromBottom", "diagonalSweepIn",
    "clockReveal", "fanOpen", "blindsOpen", "slatsDown", "pixelDissolveIn", "mosaicFadeIn", "cardFlipIn",
    "gridDoorsIn", "lensPopIn", "lineSweepIn", "jawsCloseIn",
    "fadeOut", "wipeOutToRight", "clockWipeOut", "blindsClose", "pixelDissolveOut", "cardFlipOut",
    "other",
]
Layout = Literal["single", "blur_fill", "letterbox", "split_h", "split_v", "collage", "pip", "other"]
OverlayKind = Literal["sticker", "emoji", "shape", "frame", "progress_bar", "logo", "picture", "other"]  # picture: a user's shot in a box above the slots
Role = Literal["hook", "establish", "detail", "action", "reveal", "reaction", "payoff", "cta", "other"]
TextRole = Literal["hook_line", "title", "list_item", "label", "punchline", "cta", "caption", "other"]
# every closed vocabulary keeps "other": meaning.normalise maps out-of-vocabulary answers there
ShotSize = Literal["extreme_close", "close", "medium", "wide", "extreme_wide", "none", "other"]
Binding = Literal["keep", "swap", "drop"]
Media = Literal["video", "photo", "other"]
LayerKind = Literal["shape_mask", "cutout", "moving_layer", "other"]
# C4c. FilmCraft's 27 blend modes in its own order (the list position is the engine's index; tests check it against the parameter
# catalogue), and its 7 mask modes. A blend needs something below to blend with, so it is a field of overlays and layers, not slots.
BlendMode = Literal[
    "normal", "dissolve", "darken", "multiply", "color_burn", "linear_burn", "darker_color", "lighten", "screen", "color_dodge",
    "linear_dodge", "lighter_color", "overlay", "soft_light", "hard_light", "vivid_light", "linear_light", "pin_light", "hard_mix",
    "difference", "exclusion", "subtract", "divide", "hue", "saturation", "color", "luminosity",
]
MaskMode = Literal["add", "subtract", "intersect", "lighten", "darken", "difference", "none"]
# C4e. FilmCraft's keyframe interpolations: how a key moves on to the next one.
Interp = Literal["linear", "hold", "bezier", "auto_bezier", "continuous_bezier", "ease_in", "ease_out"]


class F(BaseModel, Generic[T]):
    """One observed or templated value. A label never travels without its raw value."""
    value: T
    raw: Any = None  # measurement or free text the value came from
    conf: float = 1.0  # 0..1
    source: str = ""  # "model", "premiere", "vn", "after_effects", "user"
    binding: Binding | None = None  # keep / swap / drop; set by the readers

    @model_validator(mode="before")
    @classmethod
    def _bare(cls, d: Any) -> Any:
        """Accept the compact forms from compact(): a bare value, or {"v": ...}."""
        if not isinstance(d, dict):
            return {"value": d}
        if "v" in d and "value" not in d:
            return {**{k: x for k, x in d.items() if k != "v"}, "value": d["v"]}
        return d


class Source(BaseModel):
    key: str
    fingerprint: str
    n_frames: int
    width: int
    height: int
    src_fps: float  # the original frame rate, for the record


class Box(BaseModel):  # normalised 0..1, origin top-left
    x: float
    y: float
    w: float
    h: float

    @model_validator(mode="before")
    @classmethod
    def _from_list(cls, d: Any) -> Any:
        """Accept [x, y, w, h], the form docs/model-prompt.md tells the model to write."""
        return dict(zip("xywh", d)) if isinstance(d, (list, tuple)) and len(d) == 4 else d


class Key(BaseModel):  # one keyframe of a moving thing
    frame: int
    box: Box
    scale: float = 1.0
    rotation: float = 0.0
    opacity: float = 1.0
    ease: Interp = "linear"  # how it moves on to the next key; drawn for text and overlay keys, not for a slot's camera path

    @model_validator(mode="before")
    @classmethod
    def _from_list(cls, d: Any) -> Any:
        """Accept the compact form [frame, x, y, w, h, scale?, rotation?, opacity?, ease?]."""
        if not isinstance(d, (list, tuple)):
            return d
        out = dict(zip(("frame", "scale", "rotation", "opacity"), (d[0], *d[5:8])), box=dict(zip("xywh", d[1:5])))
        if len(d) > 8:
            out["ease"] = d[8]
        return out


class ShakeWindow(BaseModel):
    """A stretch of shake inside a slot; frames relative to the slot start, end exclusive."""
    start: int
    end: int
    amp: float  # residual std as share of width
    hz: float


class Tile(BaseModel):
    """One box of a multi-box slot (split, pip, collage), with its own measured motion. Box order = layout_boxes."""
    box: int
    speed: list[tuple[float, float]] = Field(default_factory=lambda: [(0.0, 1.0)])
    freeze: list[tuple[int, int]] = Field(default_factory=list)
    reverse: bool = False
    camera: CameraMove = "static"
    camera_path: list[Key] = Field(default_factory=list)
    shake_windows: list[ShakeWindow] = Field(default_factory=list)
    continues: bool = False  # no cut in this box at the slot's start: the previous slot's clip keeps playing
    role: str = ""  # what the box shows ("main content", "satisfying loop"), from the video AI


class Mask(BaseModel):
    """A shape that cuts the thing it is on: inside it shows, or outside when inverted. All sizes are shares of the frame
    (feather and expansion of its width; a negative expansion shrinks), so the same mask fits any frame size."""
    # circle, rounded_rect, band and linear are parametric (center, size, rotation): the form a model can write
    shape: Literal["ellipse", "rect", "polygon", "circle", "rounded_rect", "band", "linear"] = "ellipse"
    box: Box | None = None  # ellipse and rect: where it is
    points: list[tuple[float, float]] = Field(default_factory=list)  # polygon: corners, [x, y] each
    mode: MaskMode = "add"
    feather: float = 0.0
    expansion: float = 0.0
    opacity: float = 1.0
    inverted: bool = False
    center: tuple[float, float] | None = None  # parametric: [x share of the width, y share of the height]
    size: tuple[float, float] | None = None  # [width, height] shares; a band's height is its thickness, measured across it
    rotation: float = 0.0  # degrees, clockwise
    radius: float = 0.0  # rounded_rect corner, a share of its short side
    # a moving mask, drawn on overlays: (frame, corners) for a polygon, (frame, center, size, rotation) for a parametric one
    keys: list[tuple[int, list[tuple[float, float]]] | tuple[int, tuple[float, float], tuple[float, float], float]] = Field(default_factory=list)


def _mix(a, b, u: float):
    """Linear between two numbers, or two equally nested sequences of numbers."""
    return a + (b - a) * u if isinstance(a, (int, float)) else tuple(_mix(x, y, u) for x, y in zip(a, b))


def mask_at(keys: list, frame: int) -> tuple:
    """The values of mask keys (frame, *values) at a frame: held outside them, straight between neighbours."""
    ks = sorted(keys, key=lambda k: k[0])
    if frame <= ks[0][0]:
        return tuple(ks[0][1:])
    for a, b in zip(ks, ks[1:]):
        if frame <= b[0]:
            return tuple(_mix(x, y, (frame - a[0]) / max(1, b[0] - a[0])) for x, y in zip(a[1:], b[1:]))
    return tuple(ks[-1][1:])


class Word(BaseModel):
    """One word of a text event: when it first shows or lights up (absolute frame), and its colour then."""
    i: int
    start: int
    fill: str | None = None


class Cutout(BaseModel):
    """The subject of this shot cut out of it (EffectCraft Roto Brush, drawn at export from the user's own shot) and put above the texts,
    so words sit behind the subject. The model names the subject and where it is in the shot's first frame; it never writes a mask."""
    subject: F[str] = Field(default_factory=lambda: F[str](value=""))  # "the dancer", a few words
    box: Box  # where the subject is in the slot's first frame, shares of the frame


class Slot(BaseModel):
    id: str  # "s01"
    start: int  # nominal frames; boundaries between slots are the cut frames
    end: int
    media: F[Media] = Field(default_factory=lambda: F[Media](value="video"))
    role: F[Role] = Field(default_factory=lambda: F[Role](value="other"))
    function: F[str] = Field(default_factory=lambda: F[str](value=""))  # why this shot exists in the story
    subject: F[str] = Field(default_factory=lambda: F[str](value="", binding="swap"))
    action: F[str] = Field(default_factory=lambda: F[str](value="", binding="swap"))
    shot_size: F[ShotSize] = Field(default_factory=lambda: F[ShotSize](value="none"))
    angle: F[str] = Field(default_factory=lambda: F[str](value=""))
    layout: F[Layout] = Field(default_factory=lambda: F[Layout](value="single"))
    layout_boxes: list[Box] = Field(default_factory=list)
    camera: F[CameraMove] = Field(default_factory=lambda: F[CameraMove](value="static"))
    camera_path: list[Key] = Field(default_factory=list)  # zoom / pan as keyframes of the view region
    shake: dict | None = None  # {amp: residual std as share of width, hz}, over the whole slot
    shake_windows: list[ShakeWindow] = Field(default_factory=list)  # where it shakes, when not the whole slot
    tiles: list[Tile] = Field(default_factory=list)  # per box of a multi-box layout; empty for single
    speed: list[tuple[float, float]] = Field(default_factory=lambda: [(0.0, 1.0)])  # (position 0..1, factor)
    reverse: bool = False
    speed_ramp: bool = False  # C8: the factor changes linearly between the speed points instead of holding (a smooth ramp); the converter cuts it into short constant pieces
    slow_motion: Literal["sampling", "blend", "flow"] = "sampling"  # C5d: how slowed footage fills the frames between: repeat (sampling), cross-fade (blend) or optical flow
    fit: Literal["native", "fit"] = "native"  # C6a: a source of another size than the frame: drawn at its own size (native) or scaled to fit the frame (fit)
    cutout: Cutout | None = None  # C6b
    clip_params: dict = Field(default_factory=dict)  # C8: settings of the slot's clips as "motion.anti_flicker": 0, "time_remap.speed": 100 (a clip's own motion and time remap)
    freeze: list[tuple[int, int]] = Field(default_factory=list)  # frame ranges inside the slot that hold one frame
    masks: list[Mask] = Field(default_factory=list)  # shapes the shot shows through; drawn on a single-shot slot, not on collage boxes

    @property
    def frames(self) -> int:
        return self.end - self.start


class Transition(BaseModel):
    after_slot: str  # sits between this slot and the next
    type: F[TransitionType] = Field(default_factory=lambda: F[TransitionType](value="cut"))
    start: int  # window in frames; start == end means a hard cut
    end: int
    params: dict = Field(default_factory=dict)  # direction, softness ...


class Effect(BaseModel):
    id: str
    type: F[EffectType]
    start: int
    end: int
    strength: float = 1.0
    params: dict = Field(default_factory=dict)
    masks: list[Mask] = Field(default_factory=list)  # C6a: the effect shows only through these shapes


class TextStyle(BaseModel):
    font_class: Literal["sans", "serif", "script", "display", "mono"] = "sans"
    font: str = "Arial"  # one of models.FONTS, nearest to font_class
    size: float = 0.04  # glyph height as a fraction of frame height
    fill: str = "#FFFFFF"
    outline: str | None = "#000000"
    outline_w: float = 0.0  # fraction of frame height
    shadow: bool = False
    box: str | None = None  # background box colour, None when there is none
    align: Literal["left", "center", "right"] = "center"
    bold: bool = False  # C8: FilmCraft's faux bold (measured, text_style row "bold"); False so a plain text asks for nothing extra
    # C4d. outline_w, box and shadow above are drawn too. 0 or empty on the fields below means "FilmCraft's own default".
    gradient: list[str] = Field(default_factory=list)  # two colours, first to second along gradient_angle; empty is a solid fill
    gradient_angle: float = 0.0  # degrees
    shadow_color: str | None = None
    shadow_distance: float = 0.0  # fraction of frame height
    shadow_blur: float = 0.0  # fraction of frame height
    caps: Literal["normal", "all", "small"] = "normal"
    tracking: float = 0.0  # letter spacing in FilmCraft's unit, thousandths of the glyph height
    leading: float = 0.0  # extra line spacing, fraction of frame height
    underline: bool = False
    # C5d: the rest of the text layer's settings that draw (a second outline, the box's opacity, size and corner, the shadow's opacity,
    # a baseline shift, slanted and vertical text). Shares are of the frame height.
    outline2: str | None = None  # a second, outer outline colour
    outline2_w: float = 0.0
    box_opacity: float = 1.0  # of the background box
    box_size: float = 0.0  # padding around the text, 0 is FilmCraft's own
    box_radius: float = 0.0  # corner radius of the box
    shadow_opacity: float = 1.0
    baseline_shift: float = 0.0  # up is positive
    italic: bool = False
    vertical: bool = False  # letters stacked top to bottom


TextBehavior = Literal["none", "wiggleSoft", "shake", "floatUpDown", "sway", "orbit", "figureEight", "bouncingBall", "driftRight", "driftDiagonal", "pendulum", "wobble", "spinSlow", "spinFast", "pulse", "heartbeat", "breathe", "rubberBand", "jitterScale", "blink", "strobe", "flicker", "fadePulse"]  # EffectCraft's 22 looping motions (behaviors.json): they move or fade the text over its whole event


class TextEvent(BaseModel):
    id: str
    start: int
    end: int
    text: F[str]  # binding "swap"; raw holds the reference's words
    role: F[TextRole] = Field(default_factory=lambda: F[TextRole](value="caption"))
    keys: list[Key] = Field(default_factory=list)  # box path; first key is the resting position
    style: TextStyle = Field(default_factory=TextStyle)
    anim_in: F[TextAnim] = Field(default_factory=lambda: F[TextAnim](value="none"))
    anim_out: F[TextAnim] = Field(default_factory=lambda: F[TextAnim](value="none"))
    anim_in_frames: int = 0
    anim_out_frames: int = 0
    words: list[Word] = Field(default_factory=list)  # per-word reveal / highlight timing, when seen
    highlight: str | None = None  # colour a lit word turns
    perspective: dict | None = None  # {rx, ry} degrees of 3D tilt
    behavior: TextBehavior = "none"  # C6d: a looping motion over the whole event
    params: dict = Field(default_factory=dict)  # C8: any other FilmCraft text-layer setting by its id ("kerning": true, "align": "Justify"), written over the style


class ShapeStyle(BaseModel):
    """How a shape overlay looks (FilmCraft's graphic shape layer). Empty means the default: a white rectangle. Shares are of the frame height."""
    form: Literal["rect", "ellipse", "polygon"] = "rect"
    sides: int = 5  # polygon only
    fill: str = "#FFFFFF"
    gradient: list[str] = Field(default_factory=list)  # two colours, first to second along gradient_angle; empty is a solid fill
    gradient_angle: float = 0.0
    stroke: str | None = None  # outline colour
    stroke_w: float = 0.0
    shadow: bool = False
    shadow_color: str | None = None
    shadow_distance: float = 0.0
    shadow_blur: float = 0.0


class Overlay(BaseModel):
    id: str
    kind: F[OverlayKind]
    start: int
    end: int
    keys: list[Key] = Field(default_factory=list)
    description: F[str] = Field(default_factory=lambda: F[str](value=""))  # "red arrow sticker"
    binding: Binding = "swap"
    blend: BlendMode = "normal"
    masks: list[Mask] = Field(default_factory=list)
    style: ShapeStyle | None = None  # only for kind "shape"
    params: dict = Field(default_factory=dict)  # C8: any FilmCraft shape-layer setting by its id ("corner_radius": 20, "stroke_type": "Inner"), for shape, frame and progress bar
    asset: str = ""  # C8: kind sticker or emoji: the id of a bundled picture (backend/assets/stickers/<id>.png); empty when none fits
    media: Literal["photo", "video"] = "photo"  # kind picture: what the user drops in
    fill: int = -1  # kind picture: index into the fill pool; -1: the converter takes the next one, as for a slot


class Layer(BaseModel):
    """A mask, cutout or moving layer."""
    id: str
    kind: F[LayerKind]
    start: int
    end: int
    keys: list[Key] = Field(default_factory=list)  # first and last box; two keys when it moves
    shape: str = ""  # circle, heart, person outline ...
    above_text: bool = False  # drawn over the text layer (a cutout in front of the words)
    bg: str | None = None  # shape mask: the flat colour around the shape
    blend: BlendMode = "normal"
    masks: list[Mask] = Field(default_factory=list)


class Caption(BaseModel):
    start: int
    end: int
    text: str  # lines split with 



class CaptionStyle(BaseModel):
    """FilmCraft's caption track style, set once per track (the style of every caption on it). Sizes are shares of the frame height."""
    font: str = "Inter"
    size: float = 0.05  # glyph height; FilmCraft's own default is 54 px of 1080
    fill: str = "#FFFFFF"
    box: str | None = None  # background box colour; None (the default) draws none, so the compact form can leave it out
    box_opacity: float = 0.75
    outline: str | None = None
    outline_w: float = 0.0
    align: Literal["left", "center", "right"] = "center"
    anchor: Literal["top", "middle", "bottom"] = "bottom"
    margin: float = 0.08  # from the anchored frame edge


class CaptionTrack(BaseModel):
    """Subtitle lines burned into the picture at export (FilmCraft caption track): the words read from the frames, timed like texts."""
    id: str
    captions: list[Caption] = Field(default_factory=list)
    style: CaptionStyle = Field(default_factory=CaptionStyle)


class Template(BaseModel):
    v: int
    key: str
    n_frames: int
    audio: str = ""
    slots: list[Slot]
    transitions: list[Transition] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    texts: list[TextEvent] = Field(default_factory=list)
    overlays: list[Overlay] = Field(default_factory=list)
    layers: list[Layer] = Field(default_factory=list)
    captions: list[CaptionTrack] = Field(default_factory=list)  # C6a
    narrative: dict = Field(default_factory=dict)  # hook, arc, payoff, cta as free text
    unsupported: list[str] = Field(default_factory=list)  # lines a reader could not represent, one reason each
    low_conf: list[str] = Field(default_factory=list)  # field paths that need a user confirm

    def cuts(self) -> list[int]:
        return [s.start for s in self.slots[1:]]


# ---- compact form: what the VL model reads and writes (fewer tokens, no bookkeeping) ----
# Lossy on purpose: provenance (source, conf >= 0.8) and the unsupported / low_conf logs are not the model's
# to emit; floats round to 4 places; keyframes in the middle of a hold collapse. Defaults are omitted.
# expand() restores them through validation.

_DERIVED = {"unsupported", "low_conf"}
_F_KEYS = set(F.model_fields)


# tolerance per channel when a key is dropped: what linear interpolation of the neighbours may be off by
_TOL = (0.002, 0.002, 0.002, 0.002, 0.01, 0.5, 0.02)  # x y w h scale rotation opacity
_KEY_DEFAULT = (1.0, 0.0, 1.0)  # scale rotation opacity


def _vec(k: dict) -> list[float]:
    b = k["box"]
    return [b["x"], b["y"], b["w"], b["h"], k.get("scale", 1.0), k.get("rotation", 0.0), k.get("opacity", 1.0)]


def _off(ks: list[dict], i: int, j: int, m: int) -> float:
    """How far key m is from the straight line between keys i and j, in tolerance units."""
    span = ks[j]["frame"] - ks[i]["frame"]
    t = (ks[m]["frame"] - ks[i]["frame"]) / span if span else 0.0
    return max(abs(c - (a + (b - a) * t)) / tol for a, b, c, tol in zip(_vec(ks[i]), _vec(ks[j]), _vec(ks[m]), _TOL))


def _simplify(ks: list[dict]) -> list[dict]:
    """Douglas-Peucker over time: keep the first and last key, and any key a straight line would miss."""
    ks = [k for n, k in enumerate(ks) if n == 0 or k != ks[n - 1]]
    keep = {0, len(ks) - 1} | {n for n, k in enumerate(ks) if "ease" in k}  # a key with an easing says how the move leaves it: never dropped
    todo = [(0, len(ks) - 1)]
    while todo:
        i, j = todo.pop()
        far = max(range(i + 1, j), key=lambda m: _off(ks, i, j, m), default=None)
        if far is not None and _off(ks, i, j, far) > 1:
            keep.add(far)
            todo += [(i, far), (far, j)]
    return [ks[n] for n in sorted(keep)]


def _pack(k: dict) -> list:
    """[frame, x, y, w, h] plus scale, rotation, opacity up to the last one that is not the default; an easing goes last, after all three."""
    v = _vec(k)
    tail = v[4:]
    ease = k.get("ease")
    while tail and not ease and tail[-1] == _KEY_DEFAULT[len(tail) - 1]:
        tail.pop()
    return [k["frame"], *v[:4], *tail, *([ease] if ease else [])]


_FREE = {"params", "raw", "narrative", "shake", "perspective"}  # free-form dicts: never read as an F


def _squeeze(o: Any, free: bool = False) -> Any:
    if isinstance(o, float):
        return round(o, 4)
    if isinstance(o, list):
        return [_squeeze(x, free) for x in o]
    if not isinstance(o, dict):
        return o
    if not free and "value" in o and set(o) <= _F_KEYS:  # an F: keep the value, and what only a reader can't guess
        v = _squeeze(o["value"])
        f = {}
        if o.get("raw") not in (None, o["value"]):
            f["raw"] = _squeeze(o["raw"], True)
        if o.get("conf", 1.0) < 0.8:
            f["conf"] = round(o["conf"], 2)
        if o.get("binding"):
            f["binding"] = o["binding"]
        return {"v": v, **f} if f else v
    # shortcut: "outline" None means no outline (its default is black), so it is the one null that carries meaning
    o = {k: v for k, x in o.items() if free or k not in _DERIVED
         if (v := _squeeze(x, free or k in _FREE)) not in (None, [], {}) or k == "outline"}
    for f in () if free else ("keys", "camera_path"):
        if isinstance(o.get(f), list) and all(isinstance(k, dict) and "frame" in k for k in o[f]):
            o[f] = [_pack(k) for k in _simplify(o[f])]
    return o


def _boxes(o: Any) -> Any:
    """A box {"x", "y", "w", "h"} as [x, y, w, h], the form docs/model-prompt.md teaches (a key already holds its box flat)."""
    if isinstance(o, list):
        return [_boxes(x) for x in o]
    if not isinstance(o, dict):
        return o
    if set(o) == {"x", "y", "w", "h"}:
        return [o["x"], o["y"], o["w"], o["h"]]
    return {k: x if k in _FREE else _boxes(x) for k, x in o.items()}


def compact(t: Template) -> dict:
    d = _boxes(_squeeze(t.model_dump(mode="json", exclude_defaults=True)))
    # the app that made an unknown effect is one constant per file: say it once at the top
    raws = [e["type"]["raw"] for e in d.get("effects", [])
            if isinstance(e["type"], dict) and isinstance(e["type"].get("raw"), dict)]
    apps = {r.get("app") for r in raws}
    if raws and len(apps) == 1 and None not in apps:
        d["app"] = apps.pop()
        for r in raws:
            del r["app"]
    return d


def expand(d: dict) -> Template:
    d = dict(d)
    app = d.pop("app", None)
    if app:
        d["effects"] = [{**e, "type": {**e["type"], "raw": {"app": app, **e["type"]["raw"]}}}
                        if isinstance(e["type"], dict) and isinstance(e["type"].get("raw"), dict) else e
                        for e in d.get("effects", [])]
    return Template.model_validate(d)


# ---- storage: data/refs/<key>/ir/<layer>.json = {"v", "inputs", "data"} ----

def ref_dir(key: str) -> Path:
    d = config.REFS / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def digest(obj: Any) -> str:
    """Stable hash of what a layer was built from."""
    s = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha1(s.encode()).hexdigest()[:16]


def save(key: str, layer: str, model: BaseModel, v: int = 1, inputs: str = "") -> Path:
    p = ref_dir(key) / "ir" / f"{layer}.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"v": v, "inputs": inputs, "data": model.model_dump(mode="json")}), encoding="utf-8")
    return p


def load(key: str, layer: str, cls: type[BaseModel], v: int | None = None, inputs: str | None = None):
    """The stored layer, or None when missing or built by another stage version / from other inputs."""
    p = config.REFS / key / "ir" / f"{layer}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    if (v is not None and d.get("v") != v) or (inputs is not None and d.get("inputs") != inputs):
        return None
    return cls.model_validate(d["data"])
