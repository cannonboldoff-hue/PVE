import json

import pytest

from app import ir
from tools import vn_gold as vg

# a filled page that the shared schema reads: one locked card, one swappable photo
PHOTO = {"type": 1002, "imageWidth": 1080, "imageHeight": 1920, "imagePath": "vnTargetDirectory:///Asset/a.png"}
KF = {"timeOffsetUs": 0, "alpha": 1, "centerX": 0.5, "centerY": 0.5, "scale": 1}


def slice_(start, dur, locked):
    return {"startTimeUs": start, "displayDurationUs": dur, "beginUs": 0, "endUs": dur, "mSpeed": 1, "scaleMode": 1001,
            "mediaInfo": PHOTO, "keyframeContext": {"original": KF}, "manualLocked": locked}


FILLED = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
          "mVideoSlices": [slice_(0, 1_000_000, True), slice_(1_000_000, 1_000_000, False)]}


def make_reel(root, name, data_files, mp4=True):
    """A reel folder holding a VN project under <name>/<sub>/Data and, optionally, a rendered .mp4 beside it."""
    data = root / name / "unpacked" / "Data"
    data.mkdir(parents=True)
    for fname, obj in data_files.items():
        (data / fname).write_text(json.dumps(obj))
    if mp4:
        (root / name / "unpacked" / "render.mp4").write_bytes(b"\0")
    return root / name


def test_gold_one_writes_reel_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(vg, "GOLD", tmp_path / "gold")
    reel = make_reel(tmp_path, "reelA", {"FilledTemplate.json": FILLED})
    row = vg.gold_one(reel)
    assert row["status"] == "ok" and row["slots"] == 2 and row["mp4"] == "unpacked/render.mp4"
    out = vg.GOLD / "reelA"  # one folder per reel, like the synth reels
    assert (out / "reel.mp4").exists() and (out / "reel.fcproj").exists() and (out / "record.json").exists()
    t = ir.Template.model_validate_json((out / "template.json").read_text(encoding="utf-8"))
    assert [(s.start, s.end, s.media.binding) for s in t.slots] == [(0, 30, "keep"), (30, 60, "swap")]
    assert json.loads((out / "record.json").read_text(encoding="utf-8"))["reel_id"] == "reelA"


def test_project_dir_finds_old_format_nested(tmp_path):
    brief = {"briefSteps": ["BriefSteps/1.json"]}
    pages = {"latestPageLocalID": "P", "pages": [{"localID": "P", "step": "/Steps/1.json"}]}
    data = tmp_path / "reelB" / "GUID" / "Data"
    (data / "BriefSteps").mkdir(parents=True)
    (data / "Steps").mkdir()
    (data / "brief.json").write_text(json.dumps(brief))
    (data / "BriefSteps" / "1.json").write_text(json.dumps(pages))
    (data / "Steps" / "1.json").write_text(json.dumps(FILLED))
    assert vg.project_dir(tmp_path / "reelB") == tmp_path / "reelB" / "GUID"


def test_draft_schema_is_skipped_not_crashed(tmp_path, monkeypatch):
    monkeypatch.setattr(vg, "GOLD", tmp_path / "gold")
    # the authoring schema uses begin/end/videoInfo, no mediaInfo: a reel saved mid-edit, not a filled template
    draft = {"renderRatioWidth": 1080, "renderRatioHeight": 1920, "mDurationMs": 2000,
             "mVideoSlices": [{"startTimeUs": 0, "begin": 0, "end": 1_000_000, "videoInfo": {}, "keyframeArray": []}]}
    reel = make_reel(tmp_path, "reelC", {"FilledTemplate.json": draft}, mp4=False)
    assert "draft schema" in vg.safe_gold(reel)["status"]


@pytest.mark.skipif(not vg.BKCRACK.exists(), reason="bkcrack binary not present")
def test_recovered_keys_decrypt_a_real_sealed_reel(tmp_path):
    """Integration: VN's global keys open a sealed .vnt and the extracted FilledTemplate.json parses as JSON."""
    sealed = vg.VN_DIR / "258a0c98d4874d10959bd53f877b6476"
    vnt = next(iter(sealed.glob("*.vnt")), None) if sealed.exists() else None
    if vnt is None:
        pytest.skip("sample sealed reel not present")
    vg.decrypt_vnt(vnt, tmp_path / "out")
    filled = tmp_path / "out" / "Data" / "FilledTemplate.json"
    assert filled.exists() and "mVideoSlices" in json.loads(filled.read_text(encoding="utf-8"))
