import json

from app import chunk, gate, ir
from app.clients import ff
from tools import t0_prep


def test_prep_reel_writes_a_jpeg_per_image_and_a_reloadable_target_per_chunk(tmp_path, monkeypatch):
    mp4 = tmp_path / "reel.mp4"
    ff.run(["-f", "lavfi", "-i", "testsrc2=size=544x960:rate=30", "-frames:v", "120", "-pix_fmt", "yuv420p", mp4])
    # room for 12 images (more than the 11 a 10-frame overlap can hold), so this clip needs several chunks
    monkeypatch.setattr(chunk, "CHUNK_TOKENS", chunk.SYSTEM_TOKENS + chunk.HEADER_TOKENS + chunk.TARGET_RESERVE + 12 * chunk.FRAME_TOKENS)
    template = {"v": 1, "key": "synth_x", "n_frames": 120, "slots": [{"id": "s01", "start": 0, "end": 30}, {"id": "s02", "start": 30, "end": 120}],
                "transitions": [{"after_slot": "s01", "type": "cut", "start": 30, "end": 30}]}
    samples, stats = t0_prep.prep_reel(mp4, template, {"gap_notes": []}, tmp_path / "frames")
    assert [(x["S"], x["E"]) for x in samples] == chunk.plan(gate.gate(mp4))
    assert len(samples) == stats["chunks"] > 1
    for x in samples:
        assert x["items"][0] == ["f", x["S"]]
        assert all((tmp_path / "frames" / f"{i[1]}.jpg").exists() for i in x["items"] if i[0] == "f")
        t = ir.expand(json.loads(x["target"]))
        assert t.slots[0].start == x["S"] and t.slots[-1].end == x["E"]
        assert all(a.end == b.start for a, b in zip(t.slots, t.slots[1:]))
    assert stats["boundaries"]["cut"] == 1 and stats["unseen"]["cut"] == int(not any(i == ["f", 30] for x in samples for i in x["items"]))


def test_split_is_stable_and_holds_out_about_one_in_twenty():
    ids = [f"synth_{i}" for i in range(2000)]
    val = [i for i in ids if t0_prep.split_of(i) == "val"]
    assert t0_prep.split_of("synth_7") == t0_prep.split_of("synth_7")
    assert 60 <= len(val) <= 140


def test_a_model_target_carries_no_raw_conf_or_source_and_reads_back_to_the_same_labels():
    vn = {"app": "vn", "code": 7}
    t = ir.Template(v=1, key="k", n_frames=60, narrative={"source": {"app": "vn", "width": 1080}},
                    slots=[ir.Slot(id="s01", start=0, end=30, camera=ir.F[ir.CameraMove](value="other", raw="drift", conf=0.5, source="vn"),
                                   media=ir.F[ir.Media](value="photo", raw=vn, source="vn", binding="swap")),
                           ir.Slot(id="s02", start=30, end=60)],
                    transitions=[ir.Transition(after_slot="s01", type=ir.F[ir.TransitionType](value="glow", raw=vn, conf=0.6), start=26, end=34)],
                    effects=[ir.Effect(id="e01", start=0, end=9, type=ir.F[ir.EffectType](value="other", raw={"app": "vn", "name": "x"}))],
                    texts=[ir.TextEvent(id="t01", start=0, end=20, text=ir.F[str](value="hi", raw="hi", source="vn", binding="swap"))],
                    overlays=[ir.Overlay(id="o01", start=0, end=30, kind=ir.F[ir.OverlayKind](value="picture", raw=vn, source="vn"))])
    s = t0_prep.target_json(t)
    assert not [word for word in ('"raw"', '"conf"', '"source"', '"binding"', '"app"') if word in s]
    got = ir.expand(json.loads(s))
    assert (got.slots[0].camera.value, got.slots[0].media.value, got.transitions[0].type.value) == ("other", "photo", "glow")
    assert (got.effects[0].type.value, got.texts[0].text.value, got.overlays[0].kind.value) == ("other", "hi", "picture")
    assert json.loads(s)["slots"][0]["camera"] == {"v": "other"}


def test_real_reels_are_used_with_their_effects_and_old_effect_reels_are_not():
    assert t0_prep.usable({"source": "synthetic_real", "effects": True})
    assert t0_prep.usable({"source": "synthetic", "effects": False})
    assert not t0_prep.usable({"source": "synthetic", "effects": True}) and not t0_prep.usable({"source": "synthetic"})
