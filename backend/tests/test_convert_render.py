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


def ffmpeg_frame(src, vf: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).astype(np.int16)


def test_a_box_covers_itself_with_a_shot_of_another_shape_instead_of_squeezing_it(tmp_path):
    """A 400 x 250 shot in the left box (half the frame wide, all of it tall): even scale, crop the sides, no stretch."""
    src = tmp_path / "wide.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=400x250:rate=30", "-t", "2", "-pix_fmt", "yuv420p", str(src)], check=True)
    t = rc.collage_template()
    got = rc.render(rc.project(t, src), tmp_path / "r")[29][:, : rc.W // 2].astype(np.int16)  # frame 29, the left box
    cover = ffmpeg_frame(src, "select=eq(n\\,29),crop=70:250:165:0,scale=%d:%d:flags=bilinear" % (rc.W // 2, rc.H)).reshape(got.shape)
    squeeze = ffmpeg_frame(src, "select=eq(n\\,29),scale=%d:%d:flags=bilinear" % (rc.W // 2, rc.H)).reshape(got.shape)
    covered, squeezed = float(np.abs(got - cover).mean()), float(np.abs(got - squeeze).mean())
    assert covered < 12 and covered < squeezed / 2, (covered, squeezed)


def test_a_camera_zoom_inside_a_box_shows_the_cropped_source(fill):
    f, src, work = fill
    t = rc.collage_template()
    full, tight = ir.Box(x=0, y=0, w=1, h=1), ir.Box(x=0.25, y=0.25, w=0.5, h=0.5)
    t.slots[0].tiles = [ir.Tile(box=0, camera="zoom_in", camera_path=[ir.Key(frame=0, box=full), ir.Key(frame=29, box=tight)]), ir.Tile(box=1)]
    t.slots[1].tiles = [ir.Tile(box=0), ir.Tile(box=1)]
    got = rc.render(rc.project(t, f), work / "boxzoom")
    half = rc.W // 2  # box 0 is the left half of the frame, all of its height
    # at frame 29 the window is half the resting one, centred on it: source x 101..169, y 120..360, scaled by 2
    want = ffmpeg_frame(f, "select=eq(n\\,29),crop=68:240:101:120,scale=%d:%d:flags=bilinear" % (half, rc.H)).reshape(rc.H, half, 3)
    strip = lambda n: ffmpeg_frame(f, "select=eq(n\\,%d),crop=134:%d:67:0" % (n, rc.H)).reshape(rc.H, 134, 3)  # noqa: E731  the resting window: the middle of the frame (even width for FFmpeg)
    zoomed = float(np.abs(got[29][:, :half].astype(np.int16) - want).mean())
    plain = float(np.abs(got[29][:, :134].astype(np.int16) - strip(29)).mean())
    first = float(np.abs(got[0][:, :134].astype(np.int16) - strip(0)).mean())
    assert first < 8  # the path starts on the resting view (half a pixel off the FFmpeg crop)
    assert zoomed < 12 and zoomed < plain / 3, (zoomed, plain)  # and ends on the closer window


def sharpness(img: np.ndarray) -> float:
    """Mean absolute difference between neighbouring pixels: high for testsrc2's lines and text, low once blurred."""
    g = img.astype(np.int16).mean(axis=2)
    return float(np.abs(np.diff(g, axis=1)).mean() + np.abs(np.diff(g, axis=0)).mean())


def test_blur_fill_draws_a_blurred_background_and_leaves_the_box_sharp(tmp_path):
    src = tmp_path / "wide.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=400x250:rate=30", "-t", "2", "-pix_fmt", "yuv420p", str(src)], check=True)
    y, h = round(rc.H * 0.3242), round(rc.H * 0.3516)  # the box fits the 1.6 : 1 shot across the frame width
    box = ir.Box(x=0, y=y / rc.H, w=1, h=h / rc.H)

    def draw(layout: str) -> np.ndarray:
        t = rc.template()
        for s in t.slots:
            s.layout, s.layout_boxes, s.tiles = ir.F[ir.Layout](value=layout), [box], [ir.Tile(box=0)]
        return rc.render(rc.project(t, src), tmp_path / layout)[10]

    blurred, plain = draw("blur_fill"), draw("collage")
    assert np.abs(blurred[y + 4: y + h - 4].astype(int) - plain[y + 4: y + h - 4]).mean() < 1.0  # the box is the same sharp picture
    above = blurred[: y - 4]
    assert plain[: y - 4].max() == 0 and above.mean() > 20  # a collage leaves black around the box, blur_fill fills it
    assert sharpness(above) < sharpness(blurred[y: y + h]) / 3  # and what it fills with is blurred


def test_a_shot_dissolves_into_a_collage_and_the_boxes_below_show_through(tmp_path):
    t = rc.collage_template()
    t.slots[0].layout, t.slots[0].layout_boxes = ir.F[ir.Layout](value="single"), []
    cut = rc.render(rc.project(t), tmp_path / "cut")  # no transition: the shot ends at 30, the collage starts
    t.transitions = [rc.transition("cross_dissolve")]  # window 21 to 39
    got = rc.render(rc.project(t), tmp_path / "dissolve")
    ok, note = rc.judge(rc.diff(got, cut), rc.CUT - rc.HALF, rc.CUT + rc.HALF, outside=True)
    assert ok, note
    shot, left = (np.array(convert.asset_colour(t.key, a)) * 255 for a in (0, 1))  # the shot and the left box
    at = lambda f: got[f, rc.H // 2, rc.W // 4].astype(float)  # noqa: E731  a point inside the left box
    assert np.abs(at(10) - shot).max() < rc.COLOUR_TOL  # before the window only the shot shows: the boxes wait under it
    assert np.abs(at(38) - left).max() < 2 * rc.COLOUR_TOL  # by the window's end the shot has gone and the left box shows
    assert np.abs(at(25) - shot).max() > rc.COLOUR_TOL and np.abs(at(25) - left).max() > rc.COLOUR_TOL  # in between it is a mix


def test_a_collage_dissolves_into_a_shot_and_the_boxes_below_stay_until_it_has_arrived(tmp_path):
    t = rc.collage_template()
    t.slots[1].layout, t.slots[1].layout_boxes = ir.F[ir.Layout](value="single"), []
    cut = rc.render(rc.project(t), tmp_path / "cut")
    t.transitions = [rc.transition("cross_dissolve")]
    got = rc.render(rc.project(t), tmp_path / "dissolve")
    ok, note = rc.judge(rc.diff(got, cut), rc.CUT - rc.HALF, rc.CUT + rc.HALF, outside=True)
    assert ok, note
    left = np.array(convert.asset_colour(t.key, 0)) * 255
    point = (rc.H // 2, rc.W // 4)
    assert np.abs(got[32][point].astype(float) - left).max() < np.abs(cut[32][point].astype(float) - left).max()  # the left box still shows after the cut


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
