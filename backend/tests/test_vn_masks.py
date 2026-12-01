"""VN mask codes -> keyed polygons, static framing of main clips, and the black and white filter (hand-built pages)."""
import pytest

from app import convert
from tools import app_readers as ar


def key(t=0, **kw):
    return {"timeOffsetUs": t, "centerX": 0.5, "centerY": 0.5, "scale": 1.0, "alpha": 1.0, **kw}


def clip(keys=(), original=None, **kw):
    return {"startTimeUs": 0, "displayDurationUs": 1_000_000, "scaleMode": 1001, "mediaInfo": {"type": 1000, "imageWidth": 1080, "imageHeight": 1920},
            "keyframeContext": {"original": original or key(), "keyframeArray": list(keys)}, **kw}


def template(*stickers, main=None):
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 1000, "mVideoSlices": [main or clip()],
            "mStickerItems": [{"mZOrder": i, "stickerVideoSlice": s} for i, s in enumerate(stickers)]}
    return ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")


def mask(code, **kw):
    return {"type": code, "centerX": 0.5, "centerY": 0.5, "radius": 0.25, "rotation": 0.0, "areaWidth": 0.5, "areaHight": 0.5, **kw}


def inside(points, x, y):
    hit = False
    for (x0, y0), (x1, y1) in zip(points, [*points[1:], points[0]]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def shown(code, x, y, **kw):
    m = template(clip(original=key(mask=mask(code, **kw)))).overlays[0].masks[0]
    return inside(convert.mask_polygon(m, 0, 1080, 1920), x, y) != m.inverted


@pytest.mark.parametrize("code,yes,no", [
    (1, (0.5, 0.2), (0.5, 0.8)),       # linear: above the line at rotation 0
    (3, (0.9, 0.5), (0.5, 0.2)),       # band: a horizontal strip, radius 0.25 of the width each side
    (4, (0.5, 0.2), (0.9, 0.5)),       # the same inverted
    (5, (0.5, 0.5), (0.9, 0.9)),       # circle
    (7, (0.5, 0.5), (0.1, 0.5)),       # rectangle
    (8, (0.1, 0.5), (0.5, 0.5)),       # the same inverted
])
def test_filled_mask_codes(code, yes, no):
    assert shown(code, *yes) and not shown(code, *no)


def test_a_linear_mask_turns_with_its_rotation():
    assert shown(1, 0.2, 0.5, rotation=-1.5708) and not shown(1, 0.8, 0.5, rotation=-1.5708)  # the left side


def test_draft_codes_use_is_forward_for_inversion():
    assert ar.vn_shape(mask(2), True) == ("band", False)
    assert ar.vn_shape(mask(4, isForward=True), True) == ("rect", True)
    assert ar.vn_shape(mask(0), False) == (None, False)


def test_mask_keys_animate_the_polygon():
    grow = clip(keys=[key(0, mask=mask(3, radius=0.0)), key(500_000, mask=mask(3, radius=0.5))])
    t = template(grow)
    m = t.overlays[0].masks[0]
    assert [k[0] for k in m.keys] == [0, 15]
    ys = [p[1] for p in convert.mask_polygon(m, 15, 1080, 1920)]
    assert max(ys) - min(ys) > 0.4
    proj, _ = convert.to_project(t)
    track = next(tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", []) if tr["name"] == "Overlay o01")
    path = track["items"][0]["effects"][1]["masks"][0]["path"]
    assert [k["time"] for k in path["keyframes"]] == [0, convert.tk(15)]


def test_a_main_clip_keeps_its_static_zoom():
    s = template(main=clip(original=key(scale=2.0))).slots[0]
    assert len(s.camera_path) == 1 and s.camera_path[0].box.w == pytest.approx(0.5) and s.camera.value == "static"
    assert template(main=clip()).slots[0].camera_path == []


def test_a_masked_main_clip_keeps_the_mask():
    s = template(main=clip(original=key(mask=mask(7)))).slots[0]
    assert s.masks and s.masks[0].shape == "rounded_rect"


def test_filter_2002_is_black_and_white_on_clips_and_layers():
    bw = {"id": 2002, "name": "F5", "adjustArray": []}
    t = template(clip(filter=bw), main=clip(filter=bw))
    assert "black_white" in [e.type.value for e in t.effects]
    assert t.overlays[0].kind.raw["grade"] == "black_white"
    proj, _ = convert.to_project(t)
    track = next(tr for v in proj["items"].values() for tr in v.get("kind", {}).get("Sequence", {}).get("video_tracks", []) if tr["name"] == "Overlay o01")
    assert "black_white" in [fx.get("effect") for fx in track["items"][0]["effects"]]


@pytest.mark.parametrize("code,name", [(1002, "dip_to_white"), (1009, "push"), (1015, "zoom_blur"), (1016, "zoom_blur"),
                                       (2022, "glow"), (2032, "dip_to_black"), (2034, "whip"), (2041, "zoom_blur")])
def test_more_transition_codes(code, name):
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
            "mVideoSlices": [clip(), clip(startTimeUs=1_000_000, transition={"type": code, "intervalUs": 200_000})]}
    t = ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")
    assert t.transitions[0].type.value == name and t.transitions[0].end - t.transitions[0].start == 6


def test_a_layer_effect_is_timed_from_the_layer():
    layer = clip(startTimeUs=200_000, fxParametersArray=[{"uniqueKey": "V0002JRJ0FJ1V0RWUTMJUJZZKXW8LEMF", "localStart": 0.3, "length": 0.1}])
    t = template(layer)
    assert [(e.type.value, e.start, e.end) for e in t.effects] == [("rgb_split", 15, 18)]


def test_locked_template_art_gets_no_framing_zoom():
    assert template(main=clip(original=key(scale=40.0), manualLocked=True)).slots[0].camera_path == []


def test_a_floating_photo_is_a_picture_with_its_box():
    photo = clip(original=key(scale=0.5), displayDurationUs=500_000, mediaInfo={"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "imagePath": "a/p.jpg"})
    o = template(photo).overlays[0]
    assert (o.kind.value, o.media, o.fill) == ("picture", "photo", -1)
    assert [round(v, 4) for v in (o.keys[0].box.x, o.keys[0].box.y, o.keys[0].box.w, o.keys[0].box.h)] == [0.25, 0.25, 0.5, 0.5]
    assert o.kind.raw["media"] == "photo"
    locked = template(clip(manualLocked=True)).overlays[0]
    assert locked.kind.value == "other"  # locked art is not the user's shot


@pytest.mark.parametrize("code,shape,inverted", [(1, "linear", False), (3, "band", False), (5, "circle", False), (7, "rounded_rect", False),
                                                 (8, "rounded_rect", True)])
def test_the_reader_writes_parametric_masks(code, shape, inverted):
    m = template(clip(original=key(mask=mask(code)))).overlays[0].masks[0]
    assert (m.shape, m.inverted, m.center, m.points) == (shape, inverted, (0.5, 0.5), [])
