"""F1 frame gate: which frames of a 30 fps 544 x 960 proxy the model sees. Training (tools/t0_prep.py) and inference call the
same code, so the model never sees frames picked another way. Frames left out are "gap a-b" lines in the prompt (docs/model-prompt.md)."""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .clients import ff

THRESHOLD = 2.0  # mean abs grey difference (0..255) in one grid cell; lower keeps more frames (more tokens), higher loses cuts and fade starts (user's choice 2026-11-28; 5 lost 5 of 1,000 cuts on shard_001, 3 lost 2)
GRID = 4  # 4 x 4 cells: a caption popping into one corner moves its cell, not the whole-frame mean
DIFF_W, DIFF_H = 68, 120  # grey decode size for comparing frames: small enough to be fast, a 1/8 scale of 544 x 960 keeps caption-sized changes


@dataclass
class Gated:
    kept: list[int]  # frame numbers the model sees as images
    gaps: list[tuple[int, int]]  # half-open runs of frames not kept
    n_frames: int
    diff: list[float]  # diff[i]: largest cell difference between frames i-1 and i (diff[0] = 0); the chunker splits where it is low


def _cells(a: np.ndarray, b: np.ndarray) -> float:
    """Largest per-cell mean absolute difference of two grey frames."""
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).astype(np.float32)
    h, w = d.shape
    ys, xs = np.linspace(0, h, GRID + 1).astype(int), np.linspace(0, w, GRID + 1).astype(int)
    return max(float(d[ys[i]:ys[i + 1], xs[j]:xs[j + 1]].mean()) for i in range(GRID) for j in range(GRID))


def gaps_of(kept: list[int], n: int) -> list[tuple[int, int]]:
    out, prev = [], -1
    for k in [*kept, n]:
        if k > prev + 1:
            out.append((prev + 1, k))
        prev = k
    return out


def select(gray: np.ndarray) -> Gated:
    """gray: (n, h, w) uint8. The user's rule (2026-11-28): frame i is dropped when its delta to the last kept frame (the largest
    cell difference) is below THRESHOLD, and kept otherwise; frame 0 is always kept. So a dropped frame looks like the image before
    its gap, which is what a "gap a-b" line tells the model."""
    n = len(gray)
    diff = [0.0] + [_cells(gray[i - 1], gray[i]) for i in range(1, n)]
    kept = [0]
    for i in range(1, n):
        if _cells(gray[kept[-1]], gray[i]) >= THRESHOLD:
            kept.append(i)
    return Gated(kept=kept, gaps=gaps_of(kept, n), n_frames=n, diff=diff)


def gate(path: str | Path) -> Gated:
    return select(ff.decode(path, DIFF_W, DIFF_H, gray=True))
