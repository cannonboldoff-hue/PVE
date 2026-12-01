"""tools/data_stats.py: per-chunk item rates and label counts of a samples file, exact on two hand-built rows."""
import json

from tools import data_stats


def test_rates_and_labels_of_two_chunks(tmp_path):
    a = {"v": 1, "key": "a", "n_frames": 60,
         "slots": [{"id": "s01", "start": 0, "end": 30, "camera": "zoom_in"}, {"id": "s02", "start": 30, "end": 40, "layout": "blur_fill"},
                   {"id": "s03", "start": 40, "end": 60}],
         "transitions": [{"after_slot": "s01", "type": "glow", "start": 26, "end": 34}, {"after_slot": "s02", "type": "cut", "start": 40, "end": 40}],
         "texts": [{"id": "t01", "start": 0, "end": 20, "text": "hi"}]}
    b = {"v": 1, "key": "b", "n_frames": 60, "slots": [{"id": "s01", "start": 0, "end": 60}],
         "overlays": [{"id": "o01", "kind": "picture", "start": 0, "end": 30}], "effects": [{"id": "e01", "type": "vignette", "start": 0, "end": 6}]}
    p = tmp_path / "samples.jsonl"
    p.write_text("".join(json.dumps({"target": json.dumps(t)}) + "\n" for t in (a, b)), encoding="utf-8")
    s = data_stats.stats(p)
    assert s["chunks"] == 2
    assert {k: s["per_chunk"][k] for k in ("cut", "transition", "effect", "text", "text_anim", "camera", "layout", "speed", "overlay")} == {
        "cut": 1.0, "transition": 0.5, "effect": 0.5, "text": 0.5, "text_anim": 0.0, "camera": 0.5, "layout": 0.5, "speed": 0.0, "overlay": 0.5}
    assert s["labels"]["transition"] == {"glow": 1} and s["labels"]["layout"] == {"blur_fill": 1} and s["labels"]["overlay"] == {"picture": 1}
    assert data_stats.stats(p, n=1)["chunks"] == 1
