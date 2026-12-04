"""tools/t0_pack.py on a hand-built t0_prep output: the drawn train reels and every val reel; frames in parts, linked not
copied, in one dataset folder; samples, prompt and code in the other."""
import json

from tools import t0_pack


def _src(tmp_path):
    src = tmp_path / "t0"
    rows = []
    for r in range(1, 8):
        rid, split = f"synth_{r}", "val" if r == 7 else "train"
        (src / "frames" / rid).mkdir(parents=True)
        for n in (0, 5):
            (src / "frames" / rid / f"{n}.jpg").write_bytes(f"{rid}/{n}".encode())
        (src / "frames" / rid / "done.json").write_text("{}")
        rows += [{"reel_id": rid, "split": split, "S": s, "E": s + 10} for s in (0, 10)]
    (src / "samples.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
    (src / "system.txt").write_text("SYSTEM", encoding="utf-8")
    (src / "code" / "app").mkdir(parents=True)
    (src / "code" / "app" / "chunk.py").write_text("# code")
    return src


def test_pack_splits_frames_and_chunks_into_two_datasets(tmp_path):
    src, dst = _src(tmp_path), tmp_path / "up"
    meta = {"title": "pve-t0", "id": "someone/pve-t0", "licenses": [{"name": "other"}]}
    got = t0_pack.pack(src, dst, meta, train_reels=4, part_reels=3)
    assert got == {"train_reels": 4, "val_reels": 1, "chunks": 10, "parts": {"frames_01": 3, "frames_02": 1, "frames_val": 1}}
    frames, chunks = dst / "frames", dst / "chunks"
    kept = {json.loads(x)["reel_id"] for x in (chunks / "samples.jsonl").read_text(encoding="utf-8").splitlines()}
    dirs = {d.name: d for d in frames.glob("frames*/*")}
    assert set(dirs) == kept and "synth_7" in kept and len(kept) == 5  # the notebook's frame index finds every packed reel
    assert sorted(f.name for f in dirs["synth_7"].iterdir()) == ["0.jpg", "5.jpg"]  # frames only, no done.json
    assert (dirs["synth_7"] / "5.jpg").stat().st_nlink == 2  # a hard link, not a copy
    assert not (frames / "samples.jsonl").exists() and not (chunks / "frames_01").exists()
    assert (chunks / "system.txt").read_text(encoding="utf-8") == "SYSTEM" and (chunks / "code" / "app" / "chunk.py").exists()
    f, m = (json.loads((d / "dataset-metadata.json").read_text()) for d in (frames, chunks))
    assert (f["id"], f["title"]) == ("someone/pve-t0b", "pve-t0b")  # the T0b datasets, whatever the --meta file named
    assert (m["id"], m["title"], m["licenses"]) == ("someone/pve-t0b-chunks", "pve-t0b-chunks", [{"name": "other"}])
    assert all(20 <= len(x["subtitle"]) <= 80 for x in (f, m))  # Kaggle refuses a version otherwise
    assert t0_pack.pack(src, tmp_path / "up2", train_reels=4, part_reels=3) == got  # the same draw every time


def test_pack_on_a_base_ships_only_the_missing_frames(tmp_path):
    src, dst = _src(tmp_path), tmp_path / "up"
    base = tmp_path / "base"
    for r in range(1, 8):  # the base has frame 0 of every reel and frame 5 of synth_1 only
        (base / f"synth_{r}").mkdir(parents=True)
        (base / f"synth_{r}" / "0.jpg").write_bytes(b"old")
    (base / "synth_1" / "5.jpg").write_bytes(b"old")
    got = t0_pack.pack(src, dst, base=base, train_reels=4)
    assert got["extra_frames"] == 4 and "parts" not in got and not (dst / "frames").exists()
    extra = sorted(str(p.relative_to(dst / "chunks" / "frames_extra")).replace("\\", "/") for p in (dst / "chunks" / "frames_extra").rglob("*.jpg"))
    kept = {json.loads(x)["reel_id"] for x in (dst / "chunks" / "samples.jsonl").read_text(encoding="utf-8").splitlines()}
    assert extra == sorted(f"{r}/5.jpg" for r in kept - {"synth_1"})  # synth_1/5.jpg is already in the base


def test_extra_as_frames_gives_the_new_reels_a_frames_dataset_and_the_replayed_none(tmp_path):
    """T0c: reels synth_1 to synth_4 are replayed (the base holds all their frames); synth_5 to synth_7 are new (the base holds none)."""
    src, dst = _src(tmp_path), tmp_path / "up"
    base = tmp_path / "base"
    for r in range(1, 5):
        for n in (0, 5):
            (base / f"synth_{r}").mkdir(parents=True, exist_ok=True)
            (base / f"synth_{r}" / f"{n}.jpg").write_bytes(b"old")
    meta = {"title": "pve-t0", "id": "someone/pve-t0", "licenses": [{"name": "other"}]}
    got = t0_pack.pack(src, dst, meta, base=[base], train_reels=100, part_reels=2, extra_as_frames=True, frames_id="pve-t0c", chunks_id="pve-t0c-chunks")
    assert got["parts"] == {"frames_01": 2, "frames_val": 1} and got["extra_frames"] == 6 and got["train_reels"] == 6
    frames, chunks = dst / "frames", dst / "chunks"
    assert sorted(d.name for d in frames.glob("frames*/*")) == ["synth_5", "synth_6", "synth_7"] and not (chunks / "frames_extra").exists()
    kept = {json.loads(x)["reel_id"] for x in (chunks / "samples.jsonl").read_text(encoding="utf-8").splitlines()}
    assert kept == {f"synth_{r}" for r in range(1, 8)}  # every chunk is still packed: the replayed ones read the base's frames on Kaggle
    f, m = (json.loads((d / "dataset-metadata.json").read_text()) for d in (frames, chunks))
    assert (f["id"], m["id"]) == ("someone/pve-t0c", "someone/pve-t0c-chunks") and all(20 <= len(x["subtitle"]) <= 80 for x in (f, m))
