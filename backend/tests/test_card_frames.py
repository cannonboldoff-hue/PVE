"""A black card with a mask is a frame: the picture shows through its window (rounded rectangle or horizontal band)."""
import pytest

from app import convert
from tools import app_readers as ar


def card(mask, **kw):
    return {"startTimeUs": 0, "displayDurationUs": 1_000_000, "manualLocked": True, "scaleMode": 1001,
            "mediaInfo": {"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "imagePath": "a/000000FF.svg"},
            "keyframeContext": {"original": {"timeOffsetUs": 0, "centerX": 0.5, "centerY": 0.5, "scale": 1.0, "alpha": 1,
                                             "mask": {"centerX": 0.5, "centerY": 0.5, **mask}}}, **kw}


def template(sticker):
    main = {"startTimeUs": 0, "displayDurationUs": 1_000_000, "scaleMode": 1001, "mediaInfo": {"type": 1002, "imageWidth": 1080, "imageHeight": 1920},
            "keyframeContext": {"original": {"timeOffsetUs": 0, "centerX": 0.5, "centerY": 0.5, "scale": 1.0}}}
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 1000, "mVideoSlices": [main],
            "mStickerItems": [{"mZOrder": 0, "stickerVideoSlice": sticker}]}
    return ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")


def corners(m):
    return convert.mask_polygon(m, 0, 1080, 1920)


def extent(points):
    xs, ys = zip(*points)
    return pytest.approx((min(xs), min(ys), max(xs), max(ys)), abs=0.002)


def test_a_rounded_rect_card_is_an_inverted_polygon_over_the_whole_frame():
    o = template(card({"type": 8, "areaWidth": 0.8, "areaHight": 0.5, "cornerRadius": 0.2})).overlays[0]
    m = o.masks[0]
    assert (m.shape, m.inverted) == ("rounded_rect", True) and len(corners(m)) > 8
    assert extent(corners(m)) == (0.1, 0.25, 0.9, 0.75)
    assert [(k.box.x, k.box.y, k.box.w, k.box.h) for k in o.keys] == [(0, 0, 1, 1)]


def test_a_band_card_keeps_a_full_width_window():
    m = template(card({"type": 4, "radius": 0.5})).overlays[0].masks[0]
    ys = [y for _, y in corners(m)]
    assert (min(ys), max(ys)) == pytest.approx((0.5 - 540 / 1920, 0.5 + 540 / 1920), abs=0.002)


def test_the_draft_codes_and_scale():
    # draft: rounded rect is type 4 and the card's size is backgroundScale on top of covering the frame
    draft = card({"type": 4, "areaWidth": 0.4, "areaHeight": 0.5, "cornerRadius": 0.0}, _draft=True, backgroundScale=1.1,
                 mediaInfo={"type": None, "imageWidth": 1000, "imageHeight": 1000, "imagePath": "a/000000FF.svg"})
    side = 1920 * 1.1
    assert extent(corners(template(draft).overlays[0].masks[0])) == ((1080 - 0.4 * side) / 2160, (1920 - 0.5 * side) / 3840,
                                                                    (1080 + 0.4 * side) / 2160, (1920 + 0.5 * side) / 3840)


def test_the_frame_is_drawn_with_its_mask():
    t = template(card({"type": 8, "areaWidth": 0.8, "areaHight": 0.5, "cornerRadius": 0.2}))
    proj, _ = convert.to_project(t)
    track = next(tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", []) if tr["name"] == "Overlay o01")
    assert track["items"][0]["effects"][1]["masks"][0]["inverted"] is True
