"""Export a template as a video. FilmCraft draws it; the six ec.* filters (glow, kaleidoscope, motion tile, film burn,
digital glitch, echo) change the shot under them, so they are drawn here, at export, once the shot exists:

    1. FilmCraft exports the slots alone for the filter's window (frame exact: --start / --end)
    2. EffectCraft applies the filter to that clip (ec.filter_clip)
    3. the project is rebuilt with the filtered clip over the slots and under every FilmCraft effect, then exported

A transition filter (ec.PROGRESS) also gets the frame that follows its window, so it wipes to what plays next.

A filter that cannot be made stays a report row and the export goes on. The video has no audio: the reference reel's own
audio is added where the product exports (T4), never analysed."""
import json
import os
import subprocess
from pathlib import Path

from app import convert, ec, ir
from app.clients import ff

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 600  # seconds per FilmCraft export: a full-size reel renders at about 6 frames per second


def filmcraft_cli() -> Path | None:
    env = os.environ.get("FILMCRAFT_CLI")  # a Linux build (Colab) lives outside tools-bin
    if env and Path(env).is_file():
        return Path(env)
    found = sorted((ROOT / "tools-bin" / "filmcraft").glob("*/filmcraft-cli.exe"))
    return found[-1] if found else None


def has_captions(proj: dict) -> bool:
    """True when the project's sequence has a caption track with a caption."""
    return any(c["captions"] for v in proj["items"].values() for c in v.get("kind", {}).get("Sequence", {}).get("caption_tracks", []))


def run_export(proj: dict, out: Path, *, start: int | None = None, end: int | None = None) -> bool:
    """Write `proj` next to `out` and export it with filmcraft-cli, all of it or frames start..end (frame exact, measured
    2026-11-22). True when `out` exists afterwards."""
    exe = filmcraft_cli()
    if exe is None:
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    out_proj = out.with_suffix(".fcproj")
    out_proj.write_text(json.dumps(proj, separators=(",", ":")), encoding="utf-8")
    settings = {"hardwareEncoding": "auto", **({"burnCaptions": True} if has_captions(proj) else {})}  # a caption track is drawn into the picture only when asked
    args = [str(exe), "--project", str(out_proj), "export", str(out), "--no-audio", "--gpu-rendering", "auto",
            "--settings", json.dumps(settings, separators=(",", ":"))]  # GPU render and GPU encode, set explicitly so a default change cannot move them to the CPU (60 to 97 fps, measured 2026-11-23 on an RTX 2050)
    if start is not None and end is not None:
        args += ["--start", str(start / ir.FPS), "--end", str(end / ir.FPS)]
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except (subprocess.SubprocessError, OSError):
        return False
    return r.returncode == 0 and out.exists()


def filter_jobs(t: ir.Template) -> list[tuple[ir.Effect, tuple[int, int]]]:
    """Every ec.* filter in the template with its frame window (clamped to the reel; one with no window is not a job)."""
    jobs = []
    for e in t.effects:
        win = convert.effect_window(t, e) if e.type.value in ec.FILTERS else None
        if win:
            jobs.append((e, win))
    return jobs


def next_picture(slots: dict, frame: int, work: Path) -> Path | None:
    """Frame `frame` of the slots-only project as a PNG; None when it could not be made."""
    shot, still = work / f"next_{frame}.mp4", work / f"next_{frame}.png"
    if not run_export(slots, shot, start=frame, end=frame + 1):
        return None
    try:
        ff.run(["-i", shot, "-frames:v", "1", still])  # decoding one frame, not rendering output
    except RuntimeError:
        return None
    return still


def export(t: ir.Template, out: Path, *, fill: Path | list[Path] | None = None, effectcraft: Path, work: Path) -> list[dict]:
    """Draw `t` to `out` and return the loss report. fill is the moving clip under every slot (as in convert.to_project);
    effectcraft is the folder for EffectCraft's clips; work holds the slots-only renders. Raises when the final export fails."""
    src = t.narrative.get("source", {})
    w, h = int(src.get("width") or 1080), int(src.get("height") or 1920)
    jobs = filter_jobs(t)
    cuts = [s for s in t.slots if s.cutout and s.end > s.start]
    clips: dict[str, Path] = {}
    if (jobs or cuts) and ec.available():
        slots = convert.to_project(t, slots_only=True, fill=fill)[0]
        last = max((s.end for s in t.slots), default=0)
        for e, (a, b) in jobs:
            shot = work / f"shot_{e.id}_{a}_{b}.mp4"
            wipes = e.type.value in ec.PROGRESS and b < last  # at the end of the reel there is nothing to reveal: black
            under = next_picture(slots, b, work) if wipes else None
            made = run_export(slots, shot, start=a, end=b) and (under is not None or not wipes)
            clip = ec.filter_clip(e.type.value, shot, b - a, w, h, effectcraft, e.params, e.masks, under) if made else None
            if clip:
                clips[e.id] = clip
        for s in cuts:  # the subject of the user's shot, cut out by Roto Brush from the slot's own frames
            shot = work / f"cutshot_{s.id}_{s.start}_{s.end}.mp4"
            clip = ec.roto_clip(shot, s.cutout.box, s.end - s.start, w, h, effectcraft) if run_export(slots, shot, start=s.start, end=s.end) else None
            if clip:
                clips[f"cutout:{s.id}"] = clip
    proj, report = convert.to_project(t, fill=fill, effectcraft=effectcraft, filters=clips)
    if not run_export(proj, out):
        raise RuntimeError(f"filmcraft-cli could not export {out.name}")
    return report
