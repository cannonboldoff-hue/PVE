"""tools.synth_local: media picks are fixed per reel, the structure hash ignores the key, and a shard holds every ok reel's 3 files."""
import json
import tarfile
from pathlib import Path

from app import ir
from tools import synth_local as L, synth_vocab as sv


VIDEOS = [{"id": f"v{k}", "kind": "video"} for k in range(4)]
PHOTOS = [{"id": f"ph{k}", "kind": "photo"} for k in range(2)]


def test_pick_media_is_fixed_per_reel_with_three_stills():
    a = L.pick_media(7, VIDEOS, PHOTOS)
    assert a == L.pick_media(7, VIDEOS, PHOTOS) and len(a) == 11  # 11 fills from 6 media: clips repeat
    assert sum(e["kind"] == "photo" for e in a) == L.N_PHOTO_SLOTS


def test_with_effects_off_a_reel_has_none_and_keeps_the_rest():
    assert L.EFFECTS is False
    t = L.build_reel(25, [Path(f"x{i}_vid.mp4") for i in range(11)])
    assert t.effects == [] and t.transitions and t.texts and t.overlays and len(t.slots) == 11
    rows = {sv.key(r): r for r in sv.rows()}
    assert not L.taught(rows["effect:vignette"]) and not L.taught(rows["mask:on_effect"]) and L.taught(rows[next(k for k in rows if k.startswith("transition:"))])


def test_every_job_shares_the_warm_effectcraft_cache(monkeypatch):
    for pref, job in (("low", "0"), ("high", "1"), ("low", "2")):
        monkeypatch.setenv("WGPU_POWER_PREF", pref)
        monkeypatch.setenv("PVE_JOB", job)
        assert L.ec_dir() == L.OUT / "ec" / "low"


def test_the_runs_batches_skip_the_extra_shard_number():
    assert [L.shard_no(k) for k in (0, 8, 9, 10)] == [0, 8, 10, 11]  # shard_009 holds training/synthetic
    assert [L.reel_name(i) for i in (0, 299, 300, 899, 900, 999)] == ["reel_00001", "reel_00300", "reel_00301", "reel_00900", "reel_01001", "reel_01100"]


def test_structure_hash_ignores_the_key():
    t = ir.Template(v=1, key="a", n_frames=30, slots=[ir.Slot(id="s01", start=0, end=30)])
    assert L.structure_hash(t) == L.structure_hash(t.model_copy(update={"key": "b"}))
    assert L.structure_hash(t) != L.structure_hash(t.model_copy(update={"n_frames": 31, "slots": [ir.Slot(id="s01", start=0, end=31)]}))


def test_a_finished_reel_is_kept_not_rendered_again(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "OUT", tmp_path)
    d = tmp_path / "out" / "reel_00004"
    d.mkdir(parents=True)
    (d / "reel.mp4").write_text("x")
    (d / "record.json").write_text(json.dumps({"gpu": "low"}))
    assert L.render_reel({"i": 3, "r": 3, "media": ["missing"], "sha1": "s"}, {}) == {"i": 3, "status": "ok", "resumed": True, "gpu": "low"}
    assert (d / "reel.mp4").read_text() == "x"  # untouched; an unknown media id would have failed a real render


def test_write_shard_tars_ok_reels_and_records_all(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "OUT", tmp_path)
    for i in (0, 1):
        d = tmp_path / "out" / f"reel_{i + 1:05d}"
        d.mkdir(parents=True)
        for f in ("reel.mp4", "template.json", "record.json", "reel.fcproj"):  # FilmCraft leaves its project beside the video
            (d / f).write_text("x")
    L.write_shard(0, [{"i": 0, "status": "ok"}, {"i": 1, "status": "ok"}, {"i": 2, "status": "failed", "error": "E"}])
    with tarfile.open(tmp_path / "shards" / "shard_000.tar") as tf:
        assert sorted(tf.getnames()) == sorted([f"reel_{i:05d}/{f}" for i in (1, 2) for f in ("reel.mp4", "template.json", "record.json", "reel.fcproj")] + ["reel_00001", "reel_00002"])
    assert [json.loads(x)["i"] for x in (tmp_path / "manifest.jsonl").read_text().splitlines()] == [0, 1, 2]
    assert not (tmp_path / "out" / "reel_00001").exists()  # an ok reel's folder goes once its shard is written


def test_a_later_real_batch_has_its_own_folder_and_reel_numbers(monkeypatch, tmp_path):
    """T0c batch 2: --out keeps T0b's synth_d2 untouched, --first starts the reel numbers after T0b's, so no reel_id repeats."""
    before = (L.MODE, L.OUT, L.EFFECTS, L.FIRST)
    monkeypatch.setenv("PVE_SYNTH_MODE", "d1")
    monkeypatch.setenv("PVE_SYNTH_OUT", "")
    try:
        L.use_mode("real", out="synth_d4")
        assert L.OUT.name == "synth_d4" and L.EFFECTS
        monkeypatch.setattr(L, "OUT", tmp_path)
        monkeypatch.setattr(L, "FIRST", 600)
        index = [{"id": f"v{k}", "kind": "video", "path": f"v{k}_vid.mp4"} for k in range(6)] + [{"id": f"p{k}", "kind": "photo", "path": f"p{k}_photo.mp4"} for k in range(3)]
        rows = L.plan(3, index)
        assert [r["r"] for r in rows] == [600, 601, 602] and [r["i"] for r in rows] == [0, 1, 2]
    finally:
        L.MODE, L.OUT, L.EFFECTS, L.FIRST = before
