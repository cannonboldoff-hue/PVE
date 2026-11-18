"""Thin ffprobe / ffmpeg subprocess helpers. FFmpeg decodes and normalises the reference; it never renders output."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np


def _ensure_ffmpeg_on_path() -> None:
    if shutil.which("ffmpeg"):
        return
    # winget installs ffmpeg but a running shell may not have the new PATH yet
    for hit in Path.home().glob("AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
        os.environ["PATH"] = str(hit.parent) + os.pathsep + os.environ["PATH"]
        return
    raise RuntimeError("ffmpeg not found; install FFmpeg (winget install Gyan.FFmpeg)")


_ensure_ffmpeg_on_path()


def run(args: list[str], cwd: str | Path | None = None) -> None:
    """ffmpeg with args; raises with the last stderr lines on failure. cwd lets filters take bare file names."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *map(str, args)],
                       cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode:
        tail = "\n".join(p.stderr.strip().splitlines()[-8:])
        raise RuntimeError(f"ffmpeg failed ({p.returncode}): {tail}")


def probe(path: str | Path, count: bool = False) -> dict:
    """ffprobe JSON (format + streams). count=True decodes to fill nb_read_frames (exact, slower)."""
    args = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams"]
    if count:
        args += ["-count_frames"]
    p = subprocess.run([*args, str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode:
        raise RuntimeError(f"ffprobe failed on {path}: {p.stderr.strip()[-400:]}")
    return json.loads(p.stdout)


def video_stream(info: dict) -> dict:
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def fps(path: str | Path) -> float:
    n, d = video_stream(probe(path))["r_frame_rate"].split("/")
    return int(n) / int(d)


def count_frames(path: str | Path) -> int:
    return int(video_stream(probe(path, count=True))["nb_read_frames"])


def decode(path: str | Path, width: int, height: int, gray: bool = False, vf: str = "") -> np.ndarray:
    """Every frame scaled to width x height as uint8 (n, h, w, 3) RGB, or (n, h, w) when gray."""
    chain = ",".join(x for x in (vf, f"scale={width}:{height}:flags=area") if x)
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-vf", chain,
                        "-f", "rawvideo", "-pix_fmt", "gray" if gray else "rgb24", "-"], capture_output=True)
    if p.returncode:
        raise RuntimeError(f"decode failed on {path}: {p.stderr.decode(errors='replace')[-400:]}")
    shape = (-1, height, width) if gray else (-1, height, width, 3)
    return np.frombuffer(p.stdout, dtype=np.uint8).reshape(shape)
