"""Floating photo / video layers (a collage that slides in and out): the draft reader keeps their keys, the converter draws them."""
from app import convert, ir
from tools import app_readers as ar


def key(t, cx, cy, scale=0.5, **kw):
    return {"timeOffsetUs": t, "centerX": cx, "centerY": cy, "scale": scale, "alpha": 1.0, **kw}


def draft_slice(start, dur, keys, **kw):
    return {"startTimeUs": start, "durationUsWithSpeed": dur, "begin": 0, "end": dur, "scaleX": 1.0, "imageWidth": 1080, "imageHeight": 1920,
            "videoInfo": {"previewVideoPath": "a/v.mp4", "width": 720, "height": 1280}, "keyframeArray": keys, **kw}


def template(stickers, main=None):
    main = main or draft_slice(0, 1_000_000, [], imagePath="x/Asset/FFFFFFFF.svg")
    page = ar.vn_draft_to_filled({"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 1000, "mVideoSlices": [main],
                                  "mStickerItems": [{"mZOrder": i, "stickerVideoSlice": s} for i, s in enumerate(stickers)]})
    return ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")


def corner(k):
    return round(k.frame), round(k.box.x, 3), round(k.box.y, 3), round(k.box.w, 3), round(k.box.h, 3)


SLIDE = [key(0, 0.25, -0.25), key(200_000, 0.25, 0.25), key(600_000, 0.25, 0.25), key(1_000_000, 0.25, -0.25)]


def test_draft_keys_keep_position_scale_and_holds():
    t = template([draft_slice(0, 1_000_000, SLIDE)])
    assert [corner(k) for k in t.overlays[0].keys] == [(0, 0.0, -0.5, 0.5, 0.5), (6, 0.0, 0.0, 0.5, 0.5),
                                                       (18, 0.0, 0.0, 0.5, 0.5), (30, 0.0, -0.5, 0.5, 0.5)]


def test_a_draft_colour_card_is_a_colour():
    assert template([]).slots[0].media.raw["colour"] == "#FFFFFF"


def spread(points):
    xs, ys = zip(*points)
    return max(xs) - min(xs), max(ys) - min(ys)


def test_a_growing_circle_is_a_window_that_grows():
    circle = lambda r: {"type": 3, "radius": r, "centerX": 0.5, "centerY": 0.5}  # noqa: E731
    t = template([draft_slice(0, 1_000_000, [key(0, 0.5, 0.5, 1.0, mask=circle(0.05)), key(500_000, 0.5, 0.5, 1.0, mask=circle(0.25))])])
    m = t.overlays[0].masks[0]
    assert [k[0] for k in m.keys] == [0, 15]
    wide, tall = spread(convert.mask_polygon(m, 15, 1080, 1920))
    assert (round(wide, 3), round(tall * 1920 / 1080, 3)) == (0.5, 0.5)  # a circle: half the layer's width across


def test_media_layers_are_drawn_under_the_texts():
    t = template([draft_slice(0, 1_000_000, SLIDE)])
    t.texts = [ir.TextEvent(id="t01", start=0, end=30, text=ir.F[str](value="hi"), keys=[ir.Key(frame=0, box=ir.Box(x=0.3, y=0.5, w=0.4, h=0.1))])]
    assert [o.id for o in convert.media_overlays(t)] == ["o01"]
    proj, report = convert.to_project(t)
    tracks = [tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", [])]
    names = [tr["name"] for tr in tracks]
    assert names.index("Overlay o01") < names.index("Text t01") and not [r for r in report if r["kind"] == "overlay"]
    clip = tracks[names.index("Overlay o01")]["items"][0]
    assert len(clip["effects"][0]["params"]["position"]["keyframes"]) == 4


def test_vector_art_is_not_drawn_as_a_shot():
    art = draft_slice(0, 1_000_000, [key(0, 0.5, 0.5)], imagePath="x/Asset/ab12.svg", manualLocked=True)
    del art["videoInfo"]
    t = template([art])
    assert t.overlays and convert.media_overlays(t) == []


def test_mask_code_3_is_a_circle_on_a_draft_page_and_a_strip_on_a_filled_one():
    sticker = {"startTimeUs": 0, "displayDurationUs": 1_000_000, "scaleMode": 1001, "mediaInfo": {"type": 1002, "imageWidth": 720, "imageHeight": 1280},
               "keyframeContext": {"original": key(0, 0.5, 0.5, 1.0, mask={"type": 3, "radius": 0.2})}}
    main = {**sticker, "keyframeContext": {"original": key(0, 0.5, 0.5, 1.0)}}
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 1000, "mVideoSlices": [main],
            "mStickerItems": [{"mZOrder": 0, "stickerVideoSlice": sticker}]}
    t = ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")
    assert t.overlays[0].masks[0].shape == "band"  # the strip, not a circle


def test_a_swappable_svg_placeholder_is_still_the_users_shot():
    slot = draft_slice(0, 1_000_000, SLIDE, imagePath="x/Asset/placeholder.svg")
    del slot["videoInfo"]
    assert [o.id for o in convert.media_overlays(template([slot]))] == ["o01"]


def test_a_circle_that_starts_at_nothing_stays_round():
    circle = lambda r: {"type": 3, "radius": r, "centerX": 0.5, "centerY": 0.5}  # noqa: E731
    t = template([draft_slice(0, 1_000_000, [key(0, 0.5, 0.5, 1.0, mask=circle(1e-8)), key(500_000, 0.5, 0.5, 1.0, mask=circle(0.4))])])
    proj, _ = convert.to_project(t)
    track = next(tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", []) if tr["name"] == "Overlay o01")
    path = track["items"][0]["effects"][1]["masks"][0]["path"]["keyframes"][-1]["value"]["Path"]
    wide, tall = spread([(v["p"]["x"], v["p"]["y"]) for v in path["vertices"]])
    assert wide > 0 and abs(wide - tall) < 0.01 * wide
