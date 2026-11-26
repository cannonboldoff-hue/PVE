"""Structural FilmCraft features for engine_check: colour grading, text and shape styling, blend modes, keyframe kinds,
masks, generators, keying. Each case edits a project the converter wrote (raw dict) and compares the picture with the
same project before the edit, so a row says "this setting changes the picture", not "the look matches its name".

A parameter sweep tries one parameter at a time: a choice is enumerated (one row per option), a number goes to the ends
of its range, a colour to two strong colours, a curve to two shapes, a wheel and a point off centre. A parameter that
only matters while another is on (a stroke width while the stroke is off) is tried with that one switched on first."""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import convert as fb
from app import ir
from tools import engine_check as ec_
from tools import engine_inventory as inv
from tools import render_check as rc

P, tk = fb.P, fb.tk
GREEN = [0.0, 1.0, 0.0, 1.0]
MAX_OPTIONS = 30  # a choice with more options than this (a font list) is swept, not enumerated
FONTS = ("Inter", "JetBrains Mono", "Noto Serif", "Arial", "Impact")  # three bundled, two system: tests headless font lookup
LUMETRI_TOGGLE = (  # (id prefix or exact ids, settings that must be on first)
    (("creative_on",), None),
    (("look", "look_lut", "look_intensity", "faded_film", "vibrance", "sharpen", "creative_sat", "shadow_tint", "highlight_tint"), {"creative_on": P("Bool", True)}),
    (("curve_", "hue_vs_", "luma_vs_", "sat_vs_", "curves_hdr"), {"curves_on": P("Bool", True)}),
    (("wheel_",), {"wheels_on": P("Bool", True)}),
    (("hsl_",), {"hsl_on": P("Bool", True)}),
    (("vignette_",), {"vignette_on": P("Bool", True)}),
)
LOOK_FIRST = {"look_intensity", "look_lut"}  # these only matter once a look is picked
TEXT_TOGGLE = {"stroke_": {"stroke": P("Bool", True)}, "stroke2_": {"stroke2": P("Bool", True)}, "shadow_": {"shadow": P("Bool", True)},
               "background_": {"background": P("Bool", True)}, "gradient_": {"fill_kind": P("Choice", 1)}}
CURVES = ([[0.0, 0.0], [0.5, 0.9], [1.0, 1.0]], [[0.0, 0.5], [0.5, 0.9], [1.0, 0.5]])
MODES = ("Add", "Subtract", "Intersect", "Lighten", "Darken", "Difference", "None")
INTERPS = ("Linear", "Hold", "Bezier", "AutoBezier", "ContinuousBezier", "EaseIn", "EaseOut")
INTERP_WINDOW = (4, 26)  # frames inside the move where the kinds differ (the ends coincide)
GENERATORS = (("bars_and_tone", "BarsAndTone"), ("black_video", "BlackVideo"), ("transparent_video", "TransparentVideo"),
              ("counting_leader", "CountingLeader"), *((f"demo_{s.lower()}", {"Demo": s}) for s in ("Aurora", "OceanSunset", "CityNight", "Dunes", "Plasma", "Forest")))
KEY_ID = ("ultra_key", "color_key")
CLIP_WINDOW = (0, rc.CUT)  # the first slot clip's frames


def row(field: str, id_: str, **kw) -> dict:
    return {"field": field, "id": id_, "engine": "fc", "scope": "in", "writes": False, "renders": None, "probe": "", "note": ""} | kw


def candidates(info: dict) -> list[tuple[str, dict]]:
    """ec_.candidates plus the kinds it leaves to a structural case: curve, wheel and point."""
    pid, kind = info["id"], info["type"]
    if kind == "curve":
        return [(f"{pid}={c}", {pid: P("Curve", c)}) for c in CURVES]
    if kind == "wheel":
        return [(f"{pid}={v:g}", {pid: P("Vec2", {"x": v, "y": v})}) for v in (0.6, -0.6)]
    if kind == "point":
        return [(f"{pid}=+60px", {pid: P("Vec2", {"x": rc.W / 2 + 60, "y": rc.H / 2})})]
    return ec_.candidates(info)


def tasks_for(effect: str, infos: list[dict], toggles_for, skip: set[str] = frozenset()) -> list[tuple[str, dict, list]]:
    """(row id, settings on first, [(label, params)]) per parameter; a choice gives one task per option."""
    tasks = []
    for info in infos:
        pid = info["id"]
        if pid in skip:
            continue
        base = toggles_for(pid)
        if info["type"] == "choice" and len(info.get("options", [])) <= MAX_OPTIONS:
            cur = info["default"].get("Choice", 0)
            for i, o in enumerate(info["options"]):
                if i != cur:
                    tasks.append((f"{effect}.{pid}={o}", base, [(f"{pid}={o}", {pid: P("Choice", i)})]))
        elif cs := candidates(info):
            tasks.append((f"{effect}.{pid}", base, cs))
    return tasks


def sweep(field: str, tasks, build, window, work: Path, jobs: int, *, outside=True, changed=rc.CHANGED) -> list[dict]:
    """Render each task against its own baseline (the project with only its switches on); the first setting that changes the
    picture inside `window` (and not outside it) is the probe."""
    keys = {repr(sorted(t[1].items())): t[1] for t in tasks}
    with ThreadPoolExecutor(jobs) as ex:
        bases = dict(zip(keys, ex.map(lambda i_k: rc.render(build(i_k[1][1]), work / f"b{i_k[0]}"), enumerate(keys.items()))))

        def one(n_t) -> dict:
            n, (id_, on, cands) = n_t
            out = row(field, id_)
            note = ""
            try:
                for j, (label, params) in enumerate(cands):
                    frames = rc.render(build(on | params), work / f"t{n}_{j}")
                    ok, note = rc.judge(rc.diff(frames, bases[repr(sorted(on.items()))]), *window, outside=outside, changed=changed)
                    if ok:
                        return out | {"writes": True, "renders": True, "probe": label, "note": note}
                return out | {"writes": True, "renders": False, "note": f"no change in {len(cands)} setting(s); last {note}"}
            except Exception as e:
                return out | {"note": f"{type(e).__name__}: {e}"}
        return list(ex.map(one, enumerate(tasks)))


def params_of(effect: str) -> list[dict]:
    return next(r["params"] for r in inv.filmcraft() if r["id"] == effect)


def set_params(p: dict, effect: str, params: dict, n: int = 0) -> dict:
    ec_.find_all(p, "effect", effect)[n]["params"].update(params)
    return p


def matte_below(p: dict, color=(1.0, 0.5, 0.0, 1.0)) -> dict:
    """An opaque colour track under everything, so blend modes and keys have something to work on."""
    b = fb.Builder("under", rc.W, rc.H)
    b.next = p["next_id"]
    b.track("under", [b.clip(b.matte("under", list(color), rc.N), "under", 0, rc.N)])
    p["items"].update(b.items)
    p["root"]["children"][0]["Bin"]["children"] += b.bin_children
    rc.sequence(p)["video_tracks"].insert(0, b.video_tracks[0])
    p["next_id"] = b.next + 1
    return p


def with_item(p: dict, media: dict, name: str) -> dict:
    """The first slot clip plays `media` (a generator) instead of the test clip."""
    b = fb.Builder(name, rc.W, rc.H)
    b.next = p["next_id"]
    i = b.media_item(name, {"Generator": media}, b.video_info(name, "Synthetic", rc.N, rc.W, rc.H))
    p["items"].update(b.items)
    p["root"]["children"][0]["Bin"]["children"] += b.bin_children
    rc.slots_track(p)["items"][0]["item"] = i
    p["next_id"] = b.next + 1
    return p


HSL_DRIVERS = {"hsl_sat", "hsl_temp", "hsl_tint", "hsl_hue_shift"}  # the corrections; every other hsl_ setting only picks what they act on
SHAPE_TOGGLE = TEXT_TOGGLE | {"sides": {"shape": P("Choice", 2)}, "points": {"shape": P("Choice", 3)}, "scale_width": {"uniform_scale": P("Bool", False)}}


def lumetri_toggles(pid: str) -> dict:
    for names, on in LUMETRI_TOGGLE:
        if on and any(pid == n or pid.startswith(n) for n in names):
            extra = {"look": P("Choice", 1)} if pid in LOOK_FIRST else {}
            if pid.startswith("hsl_") and pid not in HSL_DRIVERS:
                extra = {"hsl_hue_shift": P("Float", 90.0)}
            if pid.startswith("vignette_") and pid != "vignette_amount":
                extra = {"vignette_amount": P("Float", -60.0)}
            return on | extra
    return {}


def prefix_toggles(table: dict):
    def toggles(pid: str) -> dict:
        on = next((v for pre, v in table.items() if pid.startswith(pre)), {})
        if pid == "shadow_angle":  # an angle moves nothing at distance 0
            on = on | {"shadow_distance": P("Float", 12.0)}
        for stroke in ("stroke_", "stroke2_"):  # a colour or type shows nothing on a stroke of width 0
            if pid.startswith(stroke) and not pid.endswith("_width"):
                on = on | {stroke + "width": P("Float", 24.0)}  # 8 px on the small test shape stayed under the change threshold
        return on
    return toggles


def text_event(text: str) -> ir.TextEvent:
    """Two lines of mixed case in a tall box, so caps, leading, underline and alignment have something to change."""
    return ir.TextEvent(id="t01", start=0, end=rc.N, text=text, keys=[ir.Key(frame=0, box=ir.Box(x=0.1, y=0.3, w=0.8, h=0.35))],
                        style=ir.TextStyle(size=0.07), anim_in="none", anim_out="none")


def measure(root: Path, jobs: int) -> list[dict]:
    fill = rc.fill_clip(root)
    rows: list[dict] = []

    # colour grading: every Color Grading parameter against the grade with only its switch on
    rows += sweep("lumetri", tasks_for("lumetri", params_of("lumetri"), lumetri_toggles, skip={"basic_on", "creative_on", "curves_on", "wheels_on", "hsl_on", "vignette_on"}),
                  lambda on: ec_.effect_project("lumetri", dict(on), fill), rc.EFFECT, root / "lum", jobs, changed=rc.THIN)

    # text styling on a plain text clip
    def text_build(on: dict) -> dict:
        t = rc.template()
        t.texts = [text_event("Hello wOrld\nsecond line")]
        return set_params(rc.project(t), "graphic_text", on)
    text_info = params_of("graphic_text")
    tasks = tasks_for("text", text_info, prefix_toggles(TEXT_TOGGLE | {"scale_width": {"uniform_scale": P("Bool", False)}}), skip={"text", "font"})
    tasks += [(f"text.font={f}", {}, [(f"font={f}", {"font": P("Text", f)})]) for f in FONTS]
    rows += sweep("text", tasks, text_build, (0, rc.N), root / "text", jobs, outside=False, changed=rc.THIN)

    # a shape overlay
    def shape_build(on: dict) -> dict:
        t = rc.template()
        t.overlays = [ir.Overlay(id="o01", kind="shape", start=rc.EFFECT[0], end=rc.EFFECT[1],
                                 keys=[ir.Key(frame=rc.EFFECT[0], box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.1))])]
        return set_params(rc.project(t), "graphic_shape", on)
    rows += sweep("shape", tasks_for("shape", params_of("graphic_shape"), prefix_toggles(SHAPE_TOGGLE), skip={"name"}), shape_build, rc.EFFECT, root / "shape", jobs, changed=rc.THIN)

    # clip motion, and opacity with 27 blend modes over an orange track (the track under the slots shifts them to index 1)
    rows += sweep("motion", tasks_for("motion", params_of("motion"), prefix_toggles({"scale_width": {"uniform_scale": P("Bool", False)}})),
                  lambda on: set_params(rc.project(rc.template(), fill), "motion", on), CLIP_WINDOW, root / "motion", jobs)
    rows += sweep("opacity", tasks_for("opacity", params_of("opacity"), lambda pid: {}),
                  lambda on: set_params(matte_below(rc.project(rc.template(), fill)), "opacity", on, 1), CLIP_WINDOW, root / "opacity", jobs)
    rows += sweep("time_remap", tasks_for("time_remap", params_of("time_remap"), lambda pid: {}),
                  lambda on: set_params(rc.project(rc.template(), fill), "time_remap", on), CLIP_WINDOW, root / "remap", jobs)

    for field, fn in (("interp", lambda: measure_interp(root / "interp", fill, jobs)), ("mask", lambda: measure_masks(root / "mask", fill, jobs)),
                      ("clip", lambda: measure_clip(root / "clip", fill, jobs)), ("generator", lambda: measure_generators(root / "gen", fill, jobs)),
                      ("keying", lambda: measure_keying(root / "key", jobs))):
        try:  # a section whose baseline cannot render is one row saying why, not a lost run
            rows += fn()
        except Exception as e:
            rows.append(row(field, f"{field}_section", note=f"{type(e).__name__}: {e}"))
    rows.append(row("caption", "caption_track", note="not measured: needs a caption-track fixture and burnCaptions in the export settings"))
    return rows


def keyed_position(p: dict, interp: str) -> dict:
    """Position keys 0 -> +80px -> 0 over the first clip, the first segment leaving with `interp`."""
    mid = {"x": rc.W / 2 + 80, "y": rc.H / 2}
    ends = {"x": rc.W / 2, "y": rc.H / 2}
    keys = [{"time": tk(f), "value": {"Vec2": v}, "interp": i} for f, v, i in ((0, ends, interp), (rc.CUT // 2, mid, interp), (rc.CUT - 1, ends, "Linear"))]
    ec_.find_all(p, "effect", "motion")[0]["params"]["position"] = {"value": {"Vec2": ends}, "keyframes": keys}
    return p


def measure_interp(work: Path, fill: Path, jobs: int) -> list[dict]:
    """Each keyframe kind differs from Linear in the middle of the move; Linear differs from the static clip."""
    still = rc.render(rc.project(rc.template(), fill), work / "still")
    lin = rc.render(keyed_position(rc.project(rc.template(), fill), "Linear"), work / "Linear")

    def one(kind: str) -> dict:
        out = row("interp", kind)
        try:
            frames = lin if kind == "Linear" else rc.render(keyed_position(rc.project(rc.template(), fill), kind), work / kind)
        except Exception as e:
            return out | {"note": f"{type(e).__name__}: {e}"}
        ok, note = rc.judge(rc.diff(frames, still if kind == "Linear" else lin), *INTERP_WINDOW, outside=False)
        return out | {"writes": True, "renders": ok, "note": note + ("" if kind == "Linear" else "; against Linear")}
    with ThreadPoolExecutor(jobs) as ex:
        out = list(ex.map(one, INTERPS))
    p = rc.project(rc.template(), fill)  # opacity keys: 100 -> 0 over the clip
    ec_.find_all(p, "effect", "opacity")[0]["params"]["opacity"] = {"value": {"Float": 100.0}, "keyframes": [
        {"time": tk(0), "value": {"Float": 100.0}, "interp": "Linear"}, {"time": tk(rc.CUT - 1), "value": {"Float": 0.0}, "interp": "Linear"}]}
    r = row("keyed_param", "opacity")
    try:
        ok, note = rc.judge(rc.diff(rc.render(p, work / "opkeys"), still), *CLIP_WINDOW, outside=True)
        out.append(r | {"writes": True, "renders": ok, "note": note})
    except Exception as e:
        out.append(r | {"note": f"{type(e).__name__}: {e}"})
    return out


def mask(mode="Add", inverted=False, feather=0.0, expansion=0.0, opacity=100.0) -> dict:
    c, rx, ry = (rc.W / 2, rc.H / 2), 80.0, 120.0
    k = 0.5522847498
    pts = [((c[0], c[1] - ry), (rx * k, 0)), ((c[0] + rx, c[1]), (0, ry * k)), ((c[0], c[1] + ry), (-rx * k, 0)), ((c[0] - rx, c[1]), (0, -ry * k))]
    verts = [{"p": {"x": p[0], "y": p[1]}, "t_in": {"x": -t[0], "y": -t[1]}, "t_out": {"x": t[0], "y": t[1]}} for p, t in pts]
    return {"name": "m", "path": {"value": {"Path": {"vertices": verts, "closed": True}}}, "feather": P("Float", feather),
            "opacity": P("Float", opacity), "expansion": P("Float", expansion), "inverted": inverted, "mode": mode, "track_method": "Position"}


def measure_masks(work: Path, fill: Path, jobs: int) -> list[dict]:
    """An ellipse mask on the first clip's Opacity: each mode against the unmasked clip, then invert, feather, expansion and
    opacity against the plain Add mask."""
    def build(m: dict | None) -> dict:
        p = rc.project(rc.template(), fill)
        if m:
            ec_.find_all(p, "effect", "opacity")[0]["masks"] = [m]
        return p
    base = rc.render(build(None), work / "plain")
    add = rc.render(build(mask()), work / "add")
    cases = [(f"mode={m}", mask(m), base, m != "None") for m in MODES]
    cases += [("inverted", mask(inverted=True), add, True), ("feather", mask(feather=60.0), add, True),
              ("expansion", mask(expansion=-40.0), add, True), ("opacity", mask(opacity=50.0), add, True)]

    def one(n_c) -> dict:
        n, (id_, m, ref, expect) = n_c
        out = row("mask", id_)
        try:
            frames = rc.render(build(m), work / f"c{n}")
        except Exception as e:
            return out | {"note": f"{type(e).__name__}: {e}"}
        ok, note = rc.judge(rc.diff(frames, ref), *CLIP_WINDOW, outside=True)
        return out | {"writes": True, "renders": ok if expect else not ok, "note": note + ("" if expect else "; mode None must leave the clip alone")}
    with ThreadPoolExecutor(jobs) as ex:
        return list(ex.map(one, enumerate(cases)))


def measure_clip(work: Path, fill: Path, jobs: int) -> list[dict]:
    """Frame interpolation of a half-speed clip: blending and optical flow against plain frame sampling."""
    def build(kind: str) -> dict:
        p = rc.project(rc.template(), fill)
        c = rc.slots_track(p)["items"][0]
        c["speed"], c["time_interpolation"] = 0.5, kind[0].lower() + kind[1:]  # this enum serialises in camelCase
        return p
    base = rc.render(build("FrameSampling"), work / "sampling")
    out = []
    for kind in ("FrameBlending", "OpticalFlow"):
        r = row("clip", f"time_interpolation={kind}")
        try:
            ok, note = rc.judge(rc.diff(rc.render(build(kind), work / kind), base), *CLIP_WINDOW, outside=True, changed=rc.THIN)
            out.append(r | {"writes": True, "renders": ok, "note": note + "; against frame sampling"})
        except Exception as e:
            out.append(r | {"note": f"{type(e).__name__}: {e}"})
    # C11: the converter row `fit` is this measure (a half-size source drawn with scale_to_frame fills the frame), so the vocabulary has it there
    out.append(row("clip", "scale_to_frame", scope="out: measured through the converter row `fit`", note="a half-size source drawn with scale_to_frame fills the frame: see `fit`"))
    return out


def measure_generators(work: Path, fill: Path, jobs: int) -> list[dict]:
    base = rc.render(rc.project(rc.template(), fill), work / "base")

    def one(n_g) -> dict:
        n, (id_, media) = n_g
        out = row("generator", id_)
        try:
            frames = rc.render(with_item(rc.project(rc.template(), fill), media, id_), work / f"g{n}")
        except Exception as e:
            return out | {"note": f"{type(e).__name__}: {e}"}
        ok, note = rc.judge(rc.diff(frames, base), *CLIP_WINDOW, outside=True)
        # C5d: they draw, but they are test patterns and demo scenes, not reel content: out of scope, with what was measured in the note
        return out | {"scope": "out: test and demo sources, not reel content", "note": f"{'draws' if ok else 'does not draw'}: {note}"}
    with ThreadPoolExecutor(jobs) as ex:
        return list(ex.map(one, enumerate(GENERATORS)))


def green_clip(work: Path) -> Path:
    """Four seconds of a red box on a green field: a key must turn the green into whatever lies below."""
    f = work / "green.mp4"
    if not f.exists():
        work.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x00FF00:s={rc.W}x{rc.H}:r=30:d=4", "-vf",
                        f"drawbox=x={rc.W // 4}:y={rc.H // 4}:w={rc.W // 2}:h={rc.H // 2}:color=red:t=fill", "-pix_fmt", "yuv420p", str(f)],
                       check=True, timeout=rc.TIMEOUT)
    return f


def graded_green_clip(work: Path) -> Path:
    """C11: a field of shades near the key colour (a green a little off #00FF00, with noise added after the blur so it is not smoothed away) and a
    soft-edged skin-coloured box. green_clip is one exact green and a hard edge, so a key setting that acts on near-green pixels (tolerance,
    pedestal, spill, range) has nothing to act on there: ultra_key drew 0 of 13 on it. Pure green plus noise would clip: red and blue sit at 0."""
    f = work / "green_graded.mp4"
    if not f.exists():
        work.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x10F020:s={rc.W}x{rc.H}:r=30:d=4", "-vf",
                        f"drawbox=x={rc.W // 4}:y={rc.H // 4}:w={rc.W // 2}:h={rc.H // 2}:color=0xC08060:t=fill,gblur=sigma=2,noise=alls=30:allf=t+u",
                        "-pix_fmt", "yuv420p", str(f)], check=True, timeout=rc.TIMEOUT)
    return f


def measure_keying(work: Path, jobs: int) -> list[dict]:
    """A key effect on the first clip, over a blue track: the green corner must stop being green. Colour parameters are set to
    green when the defaults do not key it."""
    green = green_clip(work)

    def build(fx: dict | None) -> dict:
        p = matte_below(rc.project(rc.template(), green), (0.0, 0.0, 1.0, 1.0))
        if fx:
            rc.sequence(p)["video_tracks"][1]["items"][0]["effects"].append(fx)  # the slots sit above the blue track
        return p

    def corner(frames) -> tuple[float, float]:
        px = frames[rc.CUT // 2, 4, 4].astype(float)
        return float(px[1]), float(px[2])  # green, blue
    out = []
    for id_ in KEY_ID:
        r = row("keying", id_)
        infos = [i for i in params_of(id_) if i["type"] == "color"]
        tries = [("", {})] + [(f"{i['id']}=green", {i["id"]: P("Color", GREEN)}) for i in infos]
        try:
            for label, params in tries:
                g, b = corner(rc.render(build({"effect": id_, "enabled": True, "params": params}), work / f"{id_}_{label or 'default'}"))
                if g < 100 and b > 150:
                    out.append(r | {"writes": True, "renders": True, "probe": label, "note": f"corner green {g:.0f}, blue {b:.0f} (unkeyed: green)"})
                    break
            else:
                out.append(r | {"writes": True, "renders": False, "note": f"corner stayed green {g:.0f}, blue {b:.0f}"})
        except Exception as e:
            out.append(r | {"note": f"{type(e).__name__}: {e}"})
    return out
