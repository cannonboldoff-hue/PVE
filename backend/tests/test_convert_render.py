"""Exact checks of what the converter's speed, reverse, freeze and camera writers draw (`pytest -m render`).

The source is FFmpeg testsrc2, which moves, so every rendered frame can be matched to the one source frame it shows.
A rendered frame is matched to the nearest decoded source frame; the match error of a re-encode is below 1, the gap to
the next source frame is far larger, so the matched index is exact."""
import subprocess

import numpy as np
import pytest

from app import convert, ec, ir
from tools import render_check as rc

pytestmark = pytest.mark.render
SPAN = rc.CUT  # slot 1 is 30 frames
MATCH = 2.0  # a rendered frame is "source frame i" when its mean abs diff to it is below this


@pytest.fixture(scope="module")
def fill(tmp_path_factory):
    work = tmp_path_factory.mktemp("fill")
    f = rc.fill_clip(work)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return f, np.frombuffer(raw, np.uint8).reshape(-1, rc.H, rc.W, 3).astype(np.int16), work


def shows(fill, t: ir.Template, tag: str) -> list[int]:
    """Which source frame slot 1 shows at each of its frames."""
    f, src, work = fill
    frames = rc.render(rc.project(t, f), work / tag)
    out = []
    for fr in frames[:SPAN]:
        d = np.abs(src - fr.astype(np.int16)).mean(axis=(1, 2, 3))
        assert d.min() < MATCH, f"{tag}: a rendered frame matches no source frame (best {d.min():.1f})"
        out.append(int(d.argmin()))
    return out


def with_slot(**kw) -> ir.Template:
    t = rc.template()
    for k, v in kw.items():
        setattr(t.slots[0], k, v)
    return t


def test_plain_slot_plays_the_source_from_its_start(fill):
    assert shows(fill, with_slot(), "plain") == list(range(30))


def test_speed(fill):
    assert shows(fill, with_slot(speed=[(0.0, 2.0)]), "speed2") == [2 * k for k in range(30)]
    assert shows(fill, with_slot(speed=[(0.0, 0.5)]), "speedhalf") == [k // 2 for k in range(30)]


def test_piecewise_speed_is_continuous_in_the_source(fill):
    got = shows(fill, with_slot(speed=[(0.0, 1.0), (0.5, 2.0)]), "ramp")
    assert got == list(range(15)) + [15 + 2 * k for k in range(15)]


def test_reverse_plays_the_same_span_backwards(fill):
    assert shows(fill, with_slot(reverse=True), "rev") == [29 - k for k in range(30)]


def test_freeze_holds_one_frame_and_then_resumes_from_it(fill):
    got = shows(fill, with_slot(freeze=[(5, 25)]), "freeze")
    assert got == list(range(5)) + [5] * 20 + [5 + k for k in range(5)]


def test_speed_and_reverse_together(fill):
    got = shows(fill, with_slot(speed=[(0.0, 2.0)], reverse=True), "revspeed")
    assert got == [59 - 2 * k for k in range(30)]


def test_camera_zoom_shows_the_cropped_source(fill):
    f, src, work = fill
    box = ir.Box(x=0.25, y=0.25, w=0.5, h=0.5)
    t = with_slot(camera_path=[ir.Key(frame=0, box=ir.Box(x=0, y=0, w=1, h=1)), ir.Key(frame=29, box=box)])
    got = rc.render(rc.project(t, f), work / "zoom")
    # the source frame 29 cropped to the box and scaled back to full size, made by FFmpeg
    want = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-vf", "select=eq(n\\,29),crop=iw/2:ih/2:iw/4:ih/4,scale=%d:%d:flags=bilinear" % (rc.W, rc.H),
                           "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    want = np.frombuffer(want, np.uint8).reshape(rc.H, rc.W, 3).astype(np.int16)
    zoomed = float(np.abs(got[29].astype(np.int16) - want).mean())
    plain = float(np.abs(got[29].astype(np.int16) - src[29]).mean())
    first = float(np.abs(got[0].astype(np.int16) - src[0]).mean())
    assert first < MATCH  # the path starts on the full frame
    assert zoomed < 12 and zoomed < plain / 3, (zoomed, plain)  # and ends on the crop, not on the full frame


def test_collage_boxes_show_their_colour_on_their_rectangle(tmp_path):
    t = rc.collage_template()
    bad = rc.collage_failures(rc.render(rc.project(t), tmp_path), t)
    assert not bad, bad


needs_ec = pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")


@needs_ec
def test_an_effectcraft_text_preset_composites_over_the_slots(tmp_path):
    t = rc.template()
    base = rc.render(convert.to_project(t)[0], tmp_path / "base")
    t.texts = [ir.TextEvent(id="t01", start=10, end=50, text="HELLO", keys=[ir.Key(frame=10, box=ir.Box(x=0.1, y=0.4, w=0.8, h=0.2))],
                            style=ir.TextStyle(size=0.1), anim_in="typewriter")]
    p, report = convert.to_project(t, effectcraft=tmp_path / "ec")
    assert [r["kind"] for r in report] == ["text_preset_timing"]  # the typewriter runs its own length
    got = rc.render(p, tmp_path / "got")
    d = rc.diff(got, base)
    assert d[:10].max() < rc.SAME  # nothing before the text starts
    assert d[12] < d[48] and d[48] > rc.THIN  # the typewriter reveals: more text at the end than near the start
    assert np.abs(got[48][5, 5].astype(int) - base[48][5, 5].astype(int)).max() < 8  # alpha: the slot colour shows around the text


@needs_ec
def test_a_generated_look_is_screened_over_the_slots(tmp_path):
    t = rc.template()
    base = rc.render(convert.to_project(t)[0], tmp_path / "base")
    t.effects = [ir.Effect(id="e01", type="ec.generate.lensflare", start=10, end=40)]
    p, report = convert.to_project(t, effectcraft=tmp_path / "ec")
    assert report == []
    got = rc.render(p, tmp_path / "got")
    ok, note = rc.judge(rc.diff(got, base), 10, 40, outside=True)
    assert ok, note
    assert got[20].mean() > base[20].mean() + 2  # screened: it only adds light
