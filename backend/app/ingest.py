"""Reference intake: fingerprint the upload, then write one video-only 544 x 960, 30 fps proxy (docs/PRD.md FR-17).
The proxy is what the frame gate and the model read; audio is never touched (the output keeps the reference's own)."""
import hashlib
from pathlib import Path

from . import config, ir
from .clients import ff

W, H = 544, 960  # 540 rounds up to the next 32 px multiple (Qwen3-VL patch grid)
CRF = 18  # visually lossless: the gate compares frames, so compression noise must stay below its threshold


def fingerprint(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def proxy_path(key: str) -> Path:
    return ir.ref_dir(key) / "proxy.mp4"


def audio_path(key: str) -> Path:
    """The reference's soundtrack, kept unchanged for the output. It is stored, never analysed."""
    return ir.ref_dir(key) / "audio.wav"


def _rate(s: str) -> float:
    n, d = s.split("/")
    return int(n) / int(d) if int(d) else 0.0


def ingest(path: str | Path) -> ir.Source:
    """Fingerprint, build (or reuse) the proxy, save ir/source.json. Same file in, same key out."""
    path = Path(path)
    fp = fingerprint(path)
    key = fp[:16]
    src = ir.load(key, "source", ir.Source)
    if src and src.fingerprint == fp and proxy_path(key).exists():
        return src
    proxy = proxy_path(key)
    if any(s["codec_type"] == "audio" for s in ff.probe(path)["streams"]):
        ff.run(["-i", str(path), "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(audio_path(key))])
    # shortcut: a non-9:16 reference is letterboxed, not cropped; reels are 9:16, so this is the rare case
    fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    ff.run(["-i", str(path), "-vf", f"fps={config.FPS},{fit}", "-an", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", str(CRF), "-pix_fmt", "yuv420p", "-video_track_timescale", "15360", str(proxy)])
    orig = ff.video_stream(ff.probe(path))
    src = ir.Source(key=key, fingerprint=fp, n_frames=ff.count_frames(proxy), width=W, height=H,
                    src_fps=_rate(orig.get("avg_frame_rate") or orig["r_frame_rate"]))
    ir.save(key, "source", src)
    return src
