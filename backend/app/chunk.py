"""F2 chunker: split a gated reel into chunks the model reads in one pass, write each chunk's prompt input, and clip a template to a
chunk (the training target, and what the F3 join will merge back). The prompt text and its input lines are docs/model-prompt.md's."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import config, ir

if TYPE_CHECKING:
    from .gate import Gated

CHUNK_TOKENS = 36_003  # about 2 s a chunk (the user, 2026-11-29): T0 measured 7.1 of 14.6 GB at 20.6k tokens with a whole model per T4; larger fits more frames, risks running out of memory
SYSTEM_TOKENS = 216  # docs/model-prompt.md SYSTEM, measured with the Qwen3-VL-2B tokenizer (2026-11-30, with the effects line)
HEADER_TOKENS = 40  # key / reel / chunk lines and the chat template's own tokens (estimate)
TARGET_RESERVE = 2_805  # room for the JSON answer: gold p99 2,337 tokens (measured 2026-11-30) plus 20%; larger leaves fewer frames a chunk
FRAME_TOKENS = 17 * 30 + 10  # a 544 x 960 image is 17 x 30 merged 32 px patches, plus the "f=" line and vision markers (estimate; the notebook checks it)
GAP_TOKENS = 8  # one "gap a-b" line (estimate)
OVERLAP_FRAMES = 10  # frames both chunks describe, for the F3 join; 30 (1 s) gave 84 chunks a reel against 24 at 10 (2026-11-28, 10 reels)
CALM_SHARE = 0.25  # the chunk end is the calmest frame in the last quarter of what fits; wider finds calmer seams, shorter chunks

PROMPT = config.ROOT / "docs" / "model-prompt.md"


def budget() -> int:
    return CHUNK_TOKENS - SYSTEM_TOKENS - HEADER_TOKENS - TARGET_RESERVE


def items(g: Gated, s: int, e: int) -> list[list]:
    """The chunk's input lines in order: ["f", n] for each image, ["gap", a, b] for each run with none. Frame s is always an image."""
    shown = sorted({k for k in g.kept if s <= k < e} | {s})
    out, prev = [], s - 1
    for k in [*shown, e]:
        if k > prev + 1:
            out.append(["gap", prev + 1, k])
        if k < e:
            out.append(["f", k])
        prev = k
    return out


def cost(lines: list[list]) -> int:
    return sum(FRAME_TOKENS if x[0] == "f" else GAP_TOKENS for x in lines)


def plan(g: Gated) -> list[tuple[int, int]]:
    """Chunks [S, E) covering 0..n_frames. Each holds what fits in budget(); E is the frame with the lowest change in the last
    CALM_SHARE of that room (no seam on a cut when a calmer frame is near); the next chunk starts OVERLAP_FRAMES before E."""
    n, room, out, s = g.n_frames, budget(), [], 0
    while True:
        lim = next((k for k in sorted({k for k in g.kept if k > s}) if cost(items(g, s, k + 1)) > room), None)
        if lim is None:
            out.append((s, n))
            return out
        lo = max(s + OVERLAP_FRAMES + 1, lim - int((lim - s) * CALM_SHARE))
        e = min(range(lo, lim + 1), key=lambda f: (g.diff[f], -f)) if lo <= lim else lim  # calmest, the later on a tie
        assert e - OVERLAP_FRAMES > s, f"chunk {s}-{e} too short to move past its overlap: budget() fits too few frames"
        out.append((s, e))
        s = e - OVERLAP_FRAMES


def header(key: str, n_frames: int, s: int, e: int) -> str:
    return f"key={key}\nreel n_frames={n_frames}\nchunk {s}-{e}"


def user_content(key: str, n_frames: int, s: int, e: int, lines: list[list], image: Callable[[int], object]) -> list[dict]:
    """The USER turn as chat content parts (docs/model-prompt.md "USER (per chunk)"); image(n) gives frame n's picture."""
    parts = [{"type": "text", "text": header(key, n_frames, s, e)}]
    for x in lines:
        if x[0] == "f":
            parts += [{"type": "text", "text": f"\nf={x[1]}\n"}, {"type": "image", "image": image(x[1])}]
        else:
            parts.append({"type": "text", "text": f"\ngap {x[1]}-{x[2]}"})
    return parts


def system_prompt(path: Path = PROMPT) -> str:
    """The fenced text block under "## SYSTEM (fixed)": the file stays the one copy of the prompt."""
    body = path.read_text(encoding="utf-8").split("## SYSTEM (fixed)", 1)[1]
    return body.split("```text\n", 1)[1].split("\n```", 1)[0]


# ---- clip a template to a chunk ----

def _lerp(a: ir.Key, b: ir.Key, f: int) -> ir.Key:
    t = (f - a.frame) / (b.frame - a.frame)
    m = lambda x, y: x + (y - x) * t  # noqa: E731
    box = ir.Box(x=m(a.box.x, b.box.x), y=m(a.box.y, b.box.y), w=m(a.box.w, b.box.w), h=m(a.box.h, b.box.h))
    return ir.Key(frame=f, box=box, scale=m(a.scale, b.scale), rotation=m(a.rotation, b.rotation), opacity=m(a.opacity, b.opacity), ease=a.ease)


def key_at(keys: list[ir.Key], f: int) -> ir.Key:
    """The keyed value at frame f: held before the first key and after the last, straight between neighbours."""
    if f <= keys[0].frame:
        return keys[0].model_copy(update={"frame": f})
    if f >= keys[-1].frame:
        return keys[-1].model_copy(update={"frame": f})
    a, b = next((a, b) for a, b in zip(keys, keys[1:]) if a.frame <= f <= b.frame)
    return _lerp(a, b, f)


def cut_keys(keys: list[ir.Key], s: int, e: int) -> list[ir.Key]:
    """Keys inside [s, e), plus the interpolated key at s and at e-1 when the path goes on past them."""
    if not keys:
        return []
    keys = sorted(keys, key=lambda k: k.frame)
    inside = [k for k in keys if s <= k.frame < e]
    head = [key_at(keys, s)] if keys[0].frame < s and not any(k.frame == s for k in inside) else []
    tail = [key_at(keys, e - 1)] if keys[-1].frame > e - 1 and not any(k.frame == e - 1 for k in inside) else []
    return head + inside + tail


def cut_mask(m: ir.Mask, s: int, e: int) -> ir.Mask:
    """A moving mask's keys inside [s, e), plus the state at s and at e-1 when it goes on past them; its resting state is the first."""
    if not m.keys:
        return m
    ks = sorted(m.keys, key=lambda k: k[0])
    at = lambda f: (f, *ir.mask_at(ks, f))  # noqa: E731
    inside = [k for k in ks if s <= k[0] < e]
    head = [at(s)] if ks[0][0] < s and not any(k[0] == s for k in inside) else []
    tail = [at(e - 1)] if ks[-1][0] > e - 1 and not any(k[0] == e - 1 for k in inside) else []
    keys = head + inside + tail or [at(s)]
    first = dict(zip(("points",) if len(keys[0]) == 2 else ("center", "size", "rotation"), keys[0][1:]))
    return ir.Mask.model_validate(m.model_dump() | first | {"keys": keys if len({str(k[1:]) for k in keys}) > 1 else []})


def _ranges(rs: list, shift: int, n: int) -> list:
    """Slot-relative (start, end) ranges after the slot lost `shift` frames at its start and is n frames long."""
    out = []
    for r in rs:
        a, b = (r.start, r.end) if hasattr(r, "start") else r
        a, b = max(a - shift, 0), min(b - shift, n)
        if a < b:
            out.append(r.model_copy(update={"start": a, "end": b}) if hasattr(r, "start") else (a, b))
    return out


def _factor(speed: list, p: float, ramp: bool) -> float:
    pts = sorted(speed)
    before = [x for x in pts if x[0] <= p] or pts[:1]
    a = before[-1]
    after = [x for x in pts if x[0] > p]
    if not ramp or not after:
        return a[1]
    b = after[0]
    return a[1] + (b[1] - a[1]) * (p - a[0]) / (b[0] - a[0])


def _speed(speed: list, old: tuple[int, int], new: tuple[int, int], ramp: bool) -> list:
    """Speed points (position 0..1 of the slot) moved onto the clipped slot; the factor at the new start comes first."""
    (a, b), (a2, b2) = old, new
    if (a, b) == (a2, b2):
        return speed
    pos = lambda q: a + q * (b - a)  # noqa: E731
    rel = lambda f: round((f - a2) / (b2 - a2), 4)  # noqa: E731
    first = (0.0, round(_factor(speed, (a2 - a) / (b - a), ramp), 4))
    return [first] + [(rel(pos(q)), v) for q, v in sorted(speed) if a2 < pos(q) < b2]


def _motion(o, old: tuple[int, int], new: tuple[int, int]):
    """A slot's or tile's own timing (speed, freeze, shake windows, camera path) after the slot is clipped to `new`."""
    shift, n = new[0] - old[0], new[1] - new[0]
    up = {"speed": _speed(o.speed, old, new, getattr(o, "speed_ramp", False)), "freeze": _ranges(o.freeze, shift, n),
          "shake_windows": _ranges(o.shake_windows, shift, n), "camera_path": cut_keys(o.camera_path, *new)}
    return o.model_copy(update=up)


def _span(x, s: int, e: int):
    return x.model_copy(update={"start": max(x.start, s), "end": min(x.end, e)})


def _over(xs: list, s: int, e: int) -> list:
    return [x for x in xs if x.start < e and x.end > s]


def clip(t: ir.Template, s: int, e: int) -> ir.Template:
    """What the model should write for chunk [s, e) (docs/model-prompt.md: "Clip anything that crosses S or E to the chunk").
    Slots tile s..e; slot-relative timing follows the new slot start; ids are local to the chunk, numbered from 01."""
    slots, names = [], {}
    for x in _over(t.slots, s, e):
        new = (max(x.start, s), min(x.end, e))
        y = _motion(_span(x, s, e), (x.start, x.end), new)
        y = y.model_copy(update={"tiles": [_motion(tl, (x.start, x.end), new) for tl in x.tiles]})
        names[x.id] = f"s{len(slots) + 1:02d}"
        slots.append(y.model_copy(update={"id": names[x.id]}))
    inner = {x.id for x in t.slots if s < x.end < e}  # a boundary strictly inside the chunk has both its slots here
    trans = [tr.model_copy(update={"after_slot": names[tr.after_slot], "start": max(tr.start, s), "end": min(tr.end, e)})
             for tr in t.transitions if tr.after_slot in inner]
    texts = []
    for x in _over(t.texts, s, e):
        up = {"keys": cut_keys(x.keys, s, e), "words": [w for w in x.words if s <= w.start < e]}
        # shortcut: an animation cut by the seam is dropped, not shortened; F3's join keeps the copy that shows it whole
        if x.start < s:
            up |= {"anim_in": ir.F[ir.TextAnim](value="none"), "anim_in_frames": 0}
        if x.end > e:
            up |= {"anim_out": ir.F[ir.TextAnim](value="none"), "anim_out_frames": 0}
        texts.append(_span(x, s, e).model_copy(update=up))
    keyed = lambda xs: [_span(x, s, e).model_copy(update={"keys": cut_keys(x.keys, s, e), "masks": [cut_mask(m, s, e) for m in x.masks]})  # noqa: E731
                        for x in _over(xs, s, e)]
    caps = [c.model_copy(update={"captions": [_span(x, s, e) for x in _over(c.captions, s, e)]}) for c in t.captions]
    out = t.model_copy(update={
        "slots": slots, "transitions": trans,
        "effects": [_span(x, s, e) for x in _over(t.effects, s, e)], "texts": texts,
        "overlays": keyed(t.overlays), "layers": keyed(t.layers), "captions": [c for c in caps if c.captions],
        "narrative": t.narrative if (s, e) == (0, t.n_frames) else {}})
    for field, p in (("effects", "e"), ("texts", "t"), ("overlays", "o"), ("layers", "l"), ("captions", "c")):
        setattr(out, field, [x.model_copy(update={"id": f"{p}{i + 1:02d}"}) for i, x in enumerate(getattr(out, field))])
    return out
