import pytest

from app import chunk, gate, ir


def _gated(n=900, step=3, calm=None) -> gate.Gated:
    kept = list(range(0, n, step))
    diff = [5.0] * n
    if calm is not None:
        diff[calm] = 0.0
    return gate.Gated(kept=kept, gaps=gate.gaps_of(kept, n), n_frames=n, diff=diff)


def test_items_lists_images_and_gaps_in_order_and_always_shows_the_first_frame():
    g = gate.Gated(kept=[0, 9, 10, 25], gaps=gate.gaps_of([0, 9, 10, 25], 40), n_frames=40, diff=[0.0] * 40)
    assert chunk.items(g, 5, 30) == [["f", 5], ["gap", 6, 9], ["f", 9], ["f", 10], ["gap", 11, 25], ["f", 25], ["gap", 26, 30]]


def test_plan_ends_on_the_calmest_frame_and_overlaps_exactly_one_second():
    # every 3rd frame kept: an image and a gap line cost 528, so 37 images fit (budget 19,954, as training/t0 was chunked) and the 38th (frame 111) does not
    assert chunk.budget() == 19_954
    assert chunk.plan(_gated(calm=90))[0] == (0, 90)  # frame 90 is the calm one in 84..111
    assert chunk.plan(_gated())[0] == (0, 111)  # all equal: the latest frame
    cs = chunk.plan(_gated())
    assert cs[0][0] == 0 and cs[-1][1] == 900
    assert all(b[0] == a[1] - chunk.OVERLAP_FRAMES for a, b in zip(cs, cs[1:]))
    g = _gated()
    assert all(chunk.cost(chunk.items(g, s, e)) <= chunk.budget() for s, e in cs)


def test_user_content_follows_the_prompt_lines():
    parts = chunk.user_content("k1", 900, 0, 20, [["f", 0], ["gap", 1, 15], ["f", 15]], lambda n: f"img{n}")
    assert parts[0] == {"type": "text", "text": "key=k1\nreel n_frames=900\nchunk 0-20"}
    assert [p.get("image", p.get("text")) for p in parts[1:]] == ["\nf=0\n", "img0", "\ngap 1-15", "\nf=15\n", "img15"]


def test_system_prompt_is_the_fenced_block():
    p = chunk.system_prompt()
    assert p.startswith("You are a video-edit decoder.") and p.endswith("Never skip a shot, a cut or a text.")
    assert "```" not in p
    assert "Nothing starts or ends inside a gap" not in p and "key=K" in p and "NO EFFECTS" in p  # 2026-11-28: the rule was false for 1 boundary in 10
    assert not any(f in p for f in ("shot_size", "shake_windows", "clip_params", "highlight", "conf"))  # fields no T0 target holds
    assert len(p) < 1000 and all(r in p for r in ('"f=<n>"', '"gap a-b"', "chunk S-E", "Slots tile", '"other"'))  # 2026-11-29: the short form keeps only these rules


def _template() -> ir.Template:
    return ir.expand({
        "v": 1, "key": "k", "n_frames": 300, "narrative": {"hook": "x"},
        "slots": [{"id": "s01", "start": 0, "end": 100},
                  {"id": "s02", "start": 100, "end": 200, "freeze": [[50, 70]], "speed": [[0.0, 1.0], [0.5, 2.0]],
                   "camera_path": [[100, 0, 0, 1, 1], [199, 0, 0.3, 1, 0.7]]},
                  {"id": "s03", "start": 200, "end": 300}],
        "transitions": [{"after_slot": "s01", "type": "cut", "start": 100, "end": 100},
                        {"after_slot": "s02", "type": "push", "start": 190, "end": 210}],
        "texts": [{"id": "t01", "start": 140, "end": 260, "text": {"v": "hi", "binding": "swap"}, "anim_in": "blurIn", "anim_out": "fadeOut",
                   "keys": [[140, 0.1, 0.1, 0.5, 0.1], [260, 0.1, 0.5, 0.5, 0.1]]}],
        "captions": [{"id": "c01", "captions": [{"start": 10, "end": 60, "text": "a"}, {"start": 150, "end": 250, "text": "b"}]}]})


def test_clip_tiles_the_chunk_and_moves_slot_timing_to_the_new_start():
    c = chunk.clip(_template(), 150, 250)
    assert [(s.id, s.start, s.end) for s in c.slots] == [("s01", 150, 200), ("s02", 200, 250)]
    s = c.slots[0]
    assert s.freeze == [(0, 20)]  # 50..70 of the old slot is 0..20 of the clipped one
    assert s.speed == [(0.0, 2.0)]  # the 2x half is all that is left
    assert [k.frame for k in s.camera_path] == [150, 199]
    assert s.camera_path[0].box.y == pytest.approx(0.3 * 50 / 99)  # interpolated at the chunk start
    assert [(t.after_slot, t.type.value, t.start, t.end) for t in c.transitions] == [("s01", "push", 190, 210)]  # the cut at 100 is outside
    t = c.texts[0]
    assert (t.id, t.start, t.end, t.anim_in.value, t.anim_out.value) == ("t01", 150, 250, "none", "none")
    assert [k.frame for k in t.keys] == [150, 249]
    assert t.keys[0].box.y == pytest.approx(0.1 + 0.4 * 10 / 120) and t.keys[1].box.y == pytest.approx(0.1 + 0.4 * 109 / 120)
    assert [(x.start, x.end, x.text) for x in c.captions[0].captions] == [(150, 250, "b")]
    assert c.narrative == {}
    assert ir.expand(ir.compact(c)).slots[0].freeze == [(0, 20)]  # round-trips through the model's form


def test_clip_of_the_whole_reel_changes_nothing_but_ids():
    t = _template()
    assert ir.compact(chunk.clip(t, 0, 300)) == ir.compact(t)


def test_clip_keeps_a_speed_change_inside_the_chunk_at_its_new_position():
    c = chunk.clip(_template(), 120, 300)
    assert c.slots[0].speed == [(0.0, 1.0), (0.375, 2.0)]  # 150 is 30 of 80 frames into 120..200
