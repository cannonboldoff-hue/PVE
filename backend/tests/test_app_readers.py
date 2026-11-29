import base64
import json

from app import ir
from tools import app_readers as ar


def blob(d: dict) -> str:
    s = json.dumps(d).encode("utf-16-le")
    return base64.b64encode(len(s).to_bytes(4, "little") + b"\0\0\0\0" + s).decode()


def test_kf_value_types():
    assert ar.kf_value("-914,100.,0,0") == 100.0
    assert ar.kf_value("-914,0.5:0.25") == [0.5, 0.25]
    assert ar.kf_value("-914,true,0") is True


def test_source_text_reads_text_font_fill():
    st = ar.source_text(blob({"mTextParam": {"mAlignment": 2, "mStyleSheet": {
        "mText": "HELLO", "mFontName": {"mParamValues": [[0, "Muli-Bold"], [5, "58724202-DD58-420B-A6F0-2FBBC812F7B5"]]},
        "mFontSize": {"mParamValues": [[0, 58]]}, "mFillColor": {"mParamValues": [[0, 0x0000FF]]}}}}))
    assert st["text"] == "HELLO" and st["font"] == "Muli-Bold" and st["size"] == 58
    assert st["fill"] == "#FF0000"  # Premiere stores 0xBBGGRR
    assert ar.source_text("not base64!") is None


def test_scene_to_valid_template_with_fade_in():
    samples = [{"t": t / 30, "opacity": min(1.0, t / 10), "box": [400, 900, 280, 60]} for t in range(0, 60, 2)]
    scene = {"app": "after_effects", "file": "x.aep", "name": "main", "width": 1080, "height": 1920, "src_fps": 30, "duration": 2.0,
             "unsupported": ["effectcraft import: effects: Fill"],
             "layers": [ar.layer("text", "title", 0.0, 2.0, text="HI", size_px=60, samples=samples),
                        ar.layer("solid", "bg", 0.0, 2.0, color="#112233",
                                 effects=[{"match": "ADBE Fill", "name": "Fill", "params": {}}])]}
    t = ar.to_template(scene, "k")
    t = ir.Template.model_validate(t.model_dump(mode="json"))
    assert [(s.start, s.end) for s in t.slots] == [(0, 60)]  # one slot tiles the whole template
    assert t.texts[0].anim_in.value == "fadeIn" and t.texts[0].anim_out.value == "none"
    assert t.texts[0].keys[0].box.x == 400 / 1080
    assert t.effects[0].type.value == "other" and t.effects[0].type.raw["match"] == "ADBE Fill"
    assert t.unsupported == ["effectcraft import: effects: Fill"]


def test_native_names():
    assert ar.effect_type("Gaussian Blur") == "gaussian_blur" and ar.effect_type("Glow") == "ec.stylize.glow"
    assert ar.effect_type("Fill") == "other" and ar.effect_type(None) == "other" and ar.effect_type("other") == "other"
    assert ar.native_anim("fade", True) == "fadeIn" and ar.native_anim("fade", False) == "fadeOut"
    assert ar.native_anim("slide_left", True) == "none" and ar.native_anim("pop", True) == "none"  # motion is in keys
    assert ar.native_anim("typewriter", True) == "typewriter" and ar.native_anim("typewriter", False) == "other"
    assert ar.native_anim("other", True) == "other"


def test_anim_samples_pop_and_slide():
    def k(f, x, w):
        return ir.Key(frame=f, box=ir.Box(x=x, y=0.5, w=w, h=w / 4))
    pop = [k(0, 0.45, 0.05), k(4, 0.4, 0.2), k(30, 0.4, 0.2), k(60, 0.4, 0.2)]
    assert ar.anim_samples(pop, True, 90)[0] == "pop"
    slide = [k(0, 0.0, 0.2), k(6, 0.4, 0.2), k(30, 0.4, 0.2), k(60, 0.4, 0.2)]
    assert ar.anim_samples(slide, True, 90)[0] == "slide_right"


kf = lambda t=0, **kw: {"timeOffsetUs": t, "alpha": 1, "centerX": 0.5, "centerY": 0.5, "scale": 1, **kw}  # noqa: E731
clip = lambda start, dur, media, **kw: {"startTimeUs": start, "displayDurationUs": dur, "beginUs": 0, "endUs": dur, "mSpeed": 1,  # noqa: E731
                                        "scaleMode": 1001, "mediaInfo": media, "keyframeContext": {"original": kf()}, **kw}


def vn_write(tmp_path, steps: dict, clips: int):
    (tmp_path / "Data" / "P" / "Steps").mkdir(parents=True)
    (tmp_path / "Data" / "BriefSteps").mkdir()
    (tmp_path / "Data" / "P" / "Steps" / "1.json").write_text(json.dumps(steps))
    (tmp_path / "Data" / "BriefSteps" / "1.json").write_text(json.dumps({"latestPageLocalID": "P", "pages": [{"localID": "P", "step": "/P/Steps/1.json"}]}))
    (tmp_path / "Data" / "brief.json").write_text(json.dumps({"briefSteps": ["BriefSteps/1.json"]}))
    (tmp_path / "template.json").write_text(json.dumps({"title": "T", "clips": clips, "video_filename": "p.mp4"}))
    return tmp_path


def vn_folder(tmp_path):
    """A two-clip VN template folder: black card, then a clip that fades in; one layer clip, one title."""
    video = {"type": 1000, "imageWidth": 1080, "imageHeight": 1920, "videoPath": "vnTargetDirectory:///Asset/a.mov",
             "location": {"latitude": 1.5, "longitude": 2.5}}
    steps = {
        "renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000, "tailTransition": {"type": 1001, "intervalUs": 200000},
        "mVideoSlices": [clip(0, 1000000, {"type": 1002, "imagePath": "vnTargetDirectory:///Asset/000000FF.svg"}, manualLocked=True),
                         clip(1000000, 500000, video, transition={"type": 1001, "intervalUs": 200000}, speedCurve=[1, 2]),
                         clip(1500000, 500000, video)],
        "mStickerItems": [{"mZOrder": 2, "stickerVideoSlice": clip(
            500000, 1000000, video, mCropRectF={"left": 0, "right": 1, "top": 0.25, "bottom": 0.75},
            keyframeContext={"original": kf(), "keyframeArray": [kf(-9000000, scale=0.5), kf(-8000000, scale=0.5), kf(500000, scale=1)]})}],
        "mSubtitleItems": [{"startUs": 0, "lengthUs": 1000000, "textArray": ["hello"], "fontName": "Love", "fontPointSize": 36, "alignment": 2,
                            "animatorParameters": {"inItem": {"type": 0, "interval": 0.6}, "outItem": {"type": 100, "interval": 0.5}},
                            "keyframeContext": {"original": kf(color=-907021313, centerY=0.25)}}],
        "mFlowFrames": [{}]}
    return vn_write(tmp_path, steps, 3)


def test_vn_folder_to_template(tmp_path):
    scene = ar.read(vn_folder(tmp_path))
    assert "latitude" not in json.dumps(scene)  # GPS never leaves the reader
    t = ir.Template.model_validate(ar.to_template(scene, "k").model_dump(mode="json"))
    assert [(s.start, s.end, s.media.value, s.media.binding) for s in t.slots] == [
        (0, 30, "other", "keep"), (30, 45, "video", "swap"), (45, 60, "video", "swap")]
    assert t.slots[0].media.raw["colour"] == "#000000"
    join, cut = t.transitions  # one per boundary: a clip's transition is centred on its first frame, a hard cut has no width
    assert (join.after_slot, join.type.value, join.start, join.end) == ("s01", "dip_to_black", 27, 33)
    assert (cut.after_slot, cut.type.value, cut.start, cut.end) == ("s02", "cut", 45, 45)
    assert t.narrative["source"]["tail"] == {"code": 1001, "type": "dip_to_black", "frames": 6}  # the reel-end fade joins no two slots
    o = t.overlays[0]  # cropped to half height, so half the frame tall; the parent clip's old keys clamp to its start
    assert (o.start, o.end, o.binding) == (15, 45, "swap")
    assert [(k.frame, k.box.w, k.box.h) for k in o.keys] == [(15, 0.5, 0.25), (30, 1.0, 0.5)]
    x = t.texts[0]
    assert (x.text.value, x.style.fill, x.anim_in.value, x.anim_out.value, x.anim_out_frames) == ("hello", "#C9EFF3", "none", "fadeOut", 15)
    assert abs(x.keys[0].box.y + x.keys[0].box.h / 2 - 0.25) < 1e-6  # VN positions are centres, y down
    assert t.narrative["source"]["swappable"] == t.narrative["source"]["declared_clips"] == 3
    assert any("speedCurve" in u for u in t.unsupported) and any("mFlowFrames" in u for u in t.unsupported)  # unread fields are named


PHOTO = {"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "imagePath": "vnTargetDirectory:///Asset/a.png"}
FRAME = {"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "imagePath": "vnTargetDirectory:///Asset/b.png"}


def photo_box(cx, cy, scale=0.5, start=0, dur=2_000_000, z=0, **kw):
    """A swappable photo above the main track: a 1080 x 1920 photo at `scale` is a half-frame box in a 1080 x 1920 canvas."""
    ctx = {"original": kf(centerX=cx, centerY=cy, scale=scale)}
    return {"mZOrder": z, "stickerVideoSlice": clip(start, dur, PHOTO, keyframeContext=ctx, **kw)}


def test_vn_photos_over_a_whole_slot_are_its_collage_boxes(tmp_path):
    steps = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
             "mVideoSlices": [clip(0, 2_000_000, FRAME, manualLocked=True)],  # a locked frame image under the photos
             "mStickerItems": [photo_box(0.25, 0.25, z=0), photo_box(0.75, 0.75, z=1, mSpeed=2),
                               photo_box(0.5, 0.5, start=500_000, dur=1_000_000, z=2)]}  # the third covers only part of the slot
    t = ir.Template.model_validate(ar.to_template(ar.read(vn_write(tmp_path, steps, 3)), "k").model_dump(mode="json"))
    s = t.slots[0]
    assert (s.layout.value, s.start, s.end) == ("pip", 0, 60)
    assert [(b.x, b.y, b.w, b.h) for b in s.layout_boxes] == [(0, 0, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)]  # in layer order
    assert [(x.box, x.speed, x.continues) for x in s.tiles] == [(0, [(0.0, 1.0)], False), (1, [(0.0, 2.0)], False)]
    assert [(o.start, o.end) for o in t.overlays] == [(15, 45)]  # the part-slot photo stays an overlay
    assert t.narrative["source"]["swappable"] == 3 == t.narrative["source"]["declared_clips"]  # two boxes and the overlay


def test_vn_main_clip_is_box_zero_when_it_is_swappable_too(tmp_path):
    steps = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
             "mVideoSlices": [clip(0, 2_000_000, PHOTO, keyframeContext={"original": kf(scale=0.5)}, mSpeed=0.5)],
             "mStickerItems": [photo_box(0.75, 0.75, z=0)]}
    s = ar.to_template(ar.read(vn_write(tmp_path, steps, 2)), "k").slots[0]
    assert [(b.x, b.y, b.w, b.h) for b in s.layout_boxes] == [(0.25, 0.25, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)]  # centred, then bottom right
    assert [x.speed for x in s.tiles] == [[(0.0, 0.5)], [(0.0, 1.0)]] and s.speed == [(0.0, 1.0)]  # the main clip's speed moved to its tile


def test_vn_blurred_background_round_a_smaller_shot_is_blur_fill(tmp_path):
    wide = {"type": 1000, "imageWidth": 1920, "imageHeight": 1080, "videoPath": "vnTargetDirectory:///Asset/w.mov"}  # fits 1080 wide: 608 tall
    blurred = lambda media: clip(0, 2_000_000, media, backgroundModel={"blurRadius": 60, "color": -1, "type": 0})  # noqa: E731
    t = ar.to_template(ar.read(vn_write(tmp_path, {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000, "mVideoSlices": [blurred(wide)]}, 1)), "k")
    s = t.slots[0]
    assert s.layout.value == "blur_fill" and s.layout.raw == {"blur": 60}
    (b,) = s.layout_boxes
    assert (b.x, b.w) == (0, 1) and abs(b.h - 607.5 / 1920) < 1e-9 and abs(b.y - (1 - 607.5 / 1920) / 2) < 1e-9  # centred, full width
    full = {"type": 1000, "imageWidth": 1080, "imageHeight": 1920, "videoPath": "vnTargetDirectory:///Asset/f.mov"}  # fills the frame: nothing to blur
    t = ar.to_template(ar.read(vn_write(tmp_path / "b", {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000, "mVideoSlices": [blurred(full)]}, 1)), "k")
    assert t.slots[0].layout.value == "single" and not t.slots[0].layout_boxes


def test_a_vn_collage_slot_draws_through_the_converter(tmp_path):
    from app import convert
    steps = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000, "mVideoSlices": [clip(0, 2_000_000, FRAME, manualLocked=True)],
             "mStickerItems": [photo_box(0.25, 0.25, z=0), photo_box(0.75, 0.75, z=1)]}
    t = ar.to_template(ar.read(vn_write(tmp_path, steps, 2)), "k")
    p, report = convert.to_project(t)
    assert report == []  # the reader's collage is something the converter draws whole
    assert [x["name"] for x in next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]["video_tracks"]] == ["Slots", "Box 0", "Box 1"]


def vn_component_write(tmp_path, page: dict):
    """A newer VN export (decrypted .vnt): Data/FilledTemplate.json under <reel>/_decrypted, the .mp4 beside it."""
    data = tmp_path / "reelX" / "_decrypted" / "Data"
    data.mkdir(parents=True)
    (data / "FilledTemplate.json").write_text(json.dumps(page))
    (tmp_path / "reelX" / "render.mp4").write_bytes(b"\0")
    return tmp_path / "reelX" / "_decrypted"


def test_vn_component_reads_filled_template(tmp_path):
    """The newer export uses the same slice schema; the reel name and preview come from the folder, not template.json."""
    page = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
            "tailTransition": {"type": 1000, "intervalUs": 0},  # 1000 = no reel-end transition
            "mVideoSlices": [clip(0, 1_000_000, PHOTO, scaleMode=1002, manualLocked=True),
                             clip(1_000_000, 1_000_000, PHOTO, scaleMode=1002,
                                  transition={"type": 2099, "intervalUs": 200_000})]}
    scene = ar.read(vn_component_write(tmp_path, page))
    assert scene["name"] == "reelX" and scene["preview"] == "render.mp4"  # from the id folder, not a template.json
    t = ir.Template.model_validate(ar.to_template(scene, "reelX").model_dump(mode="json"))
    assert [(s.start, s.end, s.media.value, s.media.binding) for s in t.slots] == [
        (0, 30, "photo", "keep"), (30, 60, "photo", "swap")]
    join = next(x for x in t.transitions if x.type.value != "cut")  # a code added after the vocabulary froze
    assert join.type.value == "other" and join.type.raw == {"app": "vn", "code": 2099} and (join.start, join.end) == (27, 33)
    assert not any("scaleMode 1002" in u for u in scene["unsupported"])  # the fill mode is read (a filled page covers the frame)


def draft_slice(start, begin, end, **kw):
    """A VN draft/authoring slice: begin/end + a flat transform (scaleX, mTranslation, renderRotation), no mediaInfo."""
    return {"startTimeUs": start, "begin": begin, "end": end, "durationUsWithSpeed": end - begin, "scaleX": 1.0,
            "mTranslationX": 0.0, "mTranslationY": 0.0, "opacity": 1.0, "renderRotation": 0.0, "manualLocked": False,
            "videoInfo": {"previewVideoPath": "/x.mp4"}, "imageWidth": 1080, "imageHeight": 1920,
            "transition": {"showType": 1000, "durationUs": 0}, **kw}


def test_vn_draft_schema_translates_to_filled(tmp_path):
    """The oldest export stores the page in the draft schema; read_vn translates it so one body reads both."""
    sub = {"mZOrder": 0, "videoSubtitleDrawable": {"type": "TemplateSubtitle", "data": {
        "normalizedCenterX": 0.5, "normalizedCenterY": 0.25, "scale": 1.0, "mStartTimeUs": 0, "mDurationUs": 1_000_000,
        "mTextInputResult": ["HELLO", ""], "textDrawable": {"text": "HELLO", "fontName": "Love", "fontSize": 40,
        "alignment": "ALIGN_CENTER", "textColor": -1, "strokeColor": 0, "strokeWidthFraction": 0.0}}}}
    steps = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
             "mVideoSlices": [draft_slice(0, 0, 1_000_000, manualLocked=True),
                              draft_slice(1_000_000, 0, 1_000_000, mTranslationY=0.1,
                                          transition={"showType": 1001, "durationUs": 200_000})],
             "mSubtitleItems": [sub]}
    scene = ar.read(vn_write(tmp_path, steps, 2))
    t = ir.Template.model_validate(ar.to_template(scene, "k").model_dump(mode="json"))
    assert [(s.start, s.end, s.media.binding) for s in t.slots] == [(0, 30, "keep"), (30, 60, "swap")]
    join = next(x for x in t.transitions if x.type.value != "cut")  # the draft code is its showType; 1001 is named
    assert join.type.value == "dip_to_black" and (join.start, join.end) == (27, 33)
    assert t.texts[0].text.value == "HELLO" and t.texts[0].style.fill == "#FFFFFF"  # recovered from the drawable blob
