"""VN reader: fill mode, keyframed and preset camera, collage pan, grade, fx and transition codes (hand-built pages)."""
import pytest

from tools import app_readers as ar

PHOTO = {"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "originalFileName": "p.jpg"}
WIDE = {"type": 1002, "imageWidth": 1080, "imageHeight": 607, "originalFileName": "w.jpg"}


def kf(t=0, **kw):
    return {"timeOffsetUs": t, "alpha": 1, "centerX": 0.5, "centerY": 0.5, "scale": 1, **kw}


def clip(start, dur=1_000_000, media=PHOTO, keys=(), original=None, **kw):
    return {"startTimeUs": start, "displayDurationUs": dur, "beginUs": 0, "endUs": dur, "mSpeed": 1, "scaleMode": 1001,
            "mediaInfo": media, "keyframeContext": {"original": original or kf(), "keyframeArray": list(keys)}, **kw}


def template(*slices, stickers=(), ms=None):
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": ms or len(slices) * 1000,
            "mVideoSlices": list(slices), "mStickerItems": list(stickers)}
    return ar.to_template(ar.vn_scene(page, "r", "f.json", 30.0, None, None), "r")


def view(k):
    return round(1 / k.box.w, 3), round(k.box.x + k.box.w / 2, 3), round(k.box.y + k.box.h / 2, 3)


def test_scale_mode_1002_fills_the_frame():
    assert ar.vn_fit({"mediaInfo": WIDE, "scaleMode": 1001}, 1080, 1920) == pytest.approx((1080, 607))
    assert ar.vn_fit({"mediaInfo": WIDE, "scaleMode": 1002}, 1080, 1920) == pytest.approx((1920 * 1080 / 607, 1920))


def test_keyframes_become_a_camera_path():
    s = template(clip(0, keys=[kf(0, scale=1.5), kf(500_000, scale=2.0, centerX=0.7)])).slots[0]
    assert [(k.frame, view(k)) for k in s.camera_path] == [(0, (1.5, 0.5, 0.5)), (15, (2.0, 0.4, 0.5))]


@pytest.mark.parametrize("code,name,start,end", [
    (1001, "zoom_out", (1.2, 0.5, 0.5), (1.0, 0.5, 0.5)),
    (1002, "zoom_in", (1.0, 0.5, 0.5), (1.2, 0.5, 0.5)),
    (1003, "pan_left", (1.2, 0.583, 0.5), (1.2, 0.417, 0.5)),
    (1004, "pan_right", (1.2, 0.417, 0.5), (1.2, 0.583, 0.5)),
    (1005, "tilt_down", (1.2, 0.5, 0.417), (1.2, 0.5, 0.583)),
    (1006, "tilt_up", (1.2, 0.5, 0.583), (1.2, 0.5, 0.417)),
])
def test_zoom_preset_codes(code, name, start, end):
    s = template(clip(0, mZoomType=code)).slots[0]
    assert (s.camera.value, s.camera.raw) == (name, {"zoom_type": code})
    assert [(k.frame, view(k)) for k in s.camera_path] == [(0, start), (30, end)]


def test_a_still_clip_has_no_camera_path():
    s = template(clip(0, mZoomType=1000)).slots[0]
    assert (s.camera.value, s.camera_path) == ("static", [])


def test_grade_and_fx_become_effects_and_merge():
    grade = lambda **kw: {"id": 0, "adjustArray": [{"name": k, "value": v} for k, v in kw.items()]}  # noqa: E731
    t = template(clip(0, filter=grade(Saturation=-1.0, Vignette=0.5, Brightness=-0.2)),
                 clip(1_000_000, filter=grade(Vignette=0.5), fxParametersArray=[{"uniqueKey": "snow", "localStart": 0.0, "length": 0.5}]))
    got = [(e.type.value, e.start, e.end) for e in t.effects]
    assert ("black_white", 0, 30) in got and ("brightness_contrast", 0, 30) in got
    assert ("vignette", 0, 60) in got  # the same strength on both slots is one effect
    assert ("ec.sim.ccsnowfall", 30, 45) in got
    assert next(e for e in t.effects if e.type.value == "vignette").params["amount"] < 0


def test_transition_codes_and_light_sticker():
    light = {"mZOrder": 2, "stickerVideoSlice": clip(1_000_000, 400_000, {"type": 1000, "imageWidth": 1080, "imageHeight": 1920}, blendMode=5,
                                                     manualLocked=True)}
    t = template(clip(0), clip(1_000_000, transition={"type": 2051, "intervalUs": 200_000}), stickers=[light])
    join = t.transitions[0]
    assert join.type.value == "glow" and join.type.raw == {"app": "vn", "code": 2051} and join.type.conf < 1
    assert [(e.type.value, e.start, e.end) for e in t.effects] == [("light_leaks", 36, 42)] and not t.overlays


def test_a_moving_collage_box_pans():
    box = {"mZOrder": 0, "stickerVideoSlice": clip(0, media=WIDE, keys=[kf(0, scale=1.25, centerX=0.4, centerY=0.15),
                                                                        kf(999_000, scale=1.25, centerX=0.6, centerY=0.15)])}
    s = template(clip(0), stickers=[box]).slots[0]
    path = next(x for x in s.tiles if x.box == 1).camera_path
    assert len(path) == 2 and view(path[0])[1] > 0.5 > view(path[1])[1]  # the picture moves right, so the view moves left


def test_mirror_and_flip_become_flip_effects_and_code_1000_is_a_cut():
    t = template(clip(0, isMirror=True), clip(1_000_000, isFlip=True, transition={"type": 1000, "intervalUs": 800_000}))
    assert [(e.type.value, e.start, e.end) for e in t.effects] == [("horizontal_flip", 0, 30), ("vertical_flip", 30, 60)]
    join = t.transitions[0]
    assert (join.type.value, join.start, join.end) == ("cut", 30, 30)


def test_a_collage_box_keeps_its_off_centre_crop():
    sticker = clip(0, original=kf(centerY=0.15, scale=1.25), mCropRectF={"left": 0.0, "right": 1.0, "top": 0.2, "bottom": 0.5})
    s = template(clip(0), stickers=[{"mZOrder": 0, "stickerVideoSlice": sticker}]).slots[0]
    path = next(x for x in s.tiles if x.box == 1).camera_path
    assert path and view(path[0])[2] < 0.5  # the crop sits above the middle of the photo, so does the view


def test_each_box_knows_the_media_it_shows():
    from tools import render_gold as rg
    named = lambda n: {**PHOTO, "imagePath": f"vnTargetDirectory:///Asset/{n}"}  # noqa: E731
    sticker = {"mZOrder": 0, "stickerVideoSlice": clip(0, media=named("b.jpg"), original=kf(scale=0.5, centerY=0.25))}
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 1000,
            "mVideoSlices": [clip(0, media=named("a.jpg"))], "mStickerItems": [sticker]}
    scene = ar.vn_scene(page, "r", "f.json", 30.0, None, None)
    ar.to_template(scene, "r")
    assert {k: v["path"] for k, v in rg.sources(scene).items()} == {("s01", 0): "a.jpg", ("s01", 1): "b.jpg"}


def test_pool_files_are_taken_in_turn_by_kind():
    from pathlib import Path

    from tools import render_gold as rg
    folder, used = [Path("1.jpg"), Path("2.mp4"), Path("3.jpg")], {}
    assert [rg.pool_pick(folder, p, used).name for p in (True, False, True, True)] == ["1.jpg", "2.mp4", "3.jpg", "1.jpg"]
    assert rg.pool_pick([Path("a.mp4")], True, {}).name == "a.mp4"


def test_a_one_colour_picture_is_template_art(tmp_path):
    import cv2
    import numpy as np

    from tools import render_gold as rg
    black, noisy = tmp_path / "b.jpg", tmp_path / "n.jpg"
    cv2.imwrite(str(black), np.zeros((8, 8, 3), np.uint8))
    cv2.imwrite(str(noisy), (np.arange(192).reshape(8, 8, 3) % 251).astype(np.uint8))
    assert rg.flat(black) and not rg.flat(noisy) and not rg.flat(None)
