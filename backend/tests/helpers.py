import subprocess

import app.clients.ff  # noqa: F401  (puts ffmpeg on PATH)


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def clip(path, size="360x640", rate=25, seconds=2, audio=True):
    """A small test clip with a known frame count and, optionally, a sine soundtrack."""
    src = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}"]
    if audio:
        src += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    ff(*src, "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if audio else []), str(path))
    return path
