"""C11 Q4 and Q5: render proofs for the EffectCraft groups brought in (pytest -m render; they need EffectCraft and FFmpeg).

Numbers are what the first run measured (2026-11-26) on a 270x480 clip: the encoder's own noise is about 1.8 of 255 between a clip and its re-encode,
so "unchanged" means under 3 and "changed" means over rc.CHANGED (2.0) for the masked matte case, over 20 for a wipe."""
import pytest

from app import ec, ir
from tools import engine_structural as st
from tools import render_check as rc

pytestmark = [pytest.mark.render, pytest.mark.skipif(not ec.available(), reason="EffectCraft is not available")]

KEYERS = ("ec.key.colorrange", "ec.key.screen", "ec.keying.keylight", "ec.key.advancedspill")  # measured: green field to (0,0,0) or (0,1,1), red box kept
NOISE = 3.0


def frame(mov, n):
    return rc.decode_rgba(mov)[n].astype(int)


@pytest.mark.parametrize("effect", KEYERS)
def test_a_keyer_turns_the_key_colour_black_and_leaves_the_subject(effect, tmp_path):
    """The green clip is a #00FF00 field with a red box: a key must take the green out (flattened over black it becomes black) and leave the red."""
    green = st.green_clip(tmp_path / "g")
    out = ec.filter_clip(effect, green, 30, rc.W, rc.H, tmp_path / "k")
    assert out is not None
    f = frame(out, 5)
    field, box = f[10, 10], f[rc.H // 2, rc.W // 2]
    assert field[:3].max() < 8, (effect, field)  # no green left
    assert box[0] > 240 and box[1] < 8 and box[2] < 8, (effect, box)  # the subject is still red


# These four reveal a second picture. With no `under` (the reel's end) that picture is the shot itself (ec.filter_ops points every layer setting at it):
# they move across the window and end on the shot again. Measured peaks: cardwipe 43.2, cctwister 78.4, ccglasswipe 4.7, ccwarpomatic 5.5 (the last two are faint).
REVEALS_THE_SHOT = ("ec.transition.cardwipe", "ec.transition.ccglasswipe", "ec.transition.cctwister", "ec.transition.ccwarpomatic")


def curve(effect, tmp_path):
    """Mean change from the shot, per frame, of `effect` played over a 60-frame window."""
    fill = rc.fill_clip(tmp_path)  # fill_clip writes into the folder it is given
    out = ec.filter_clip(effect, fill, 60, rc.W, rc.H, tmp_path / "t")
    assert out is not None, effect
    return rc.diff(rc.decode_rgba(out)[:60], rc.decode_rgba(fill)[:60])


@pytest.mark.parametrize("effect", sorted(set(ec.PROGRESS) - set(REVEALS_THE_SHOT)))
def test_a_transition_effect_starts_unchanged_and_ends_wiped(effect, tmp_path):
    """The progress setting is keyed over the window: the first frame is the shot, the last is mostly gone (the shot wipes away to black)."""
    d = curve(effect, tmp_path)
    assert d[0] < NOISE, (effect, d[0])  # progress 0: nothing is wiped yet
    assert d[-1] > 20, (effect, d[-1])  # progress at its end: most of the shot is gone
    assert d[30] >= d[0], (effect, d[30], d[0])  # and it was on its way at the middle


@pytest.mark.parametrize("effect", REVEALS_THE_SHOT)
def test_a_transition_that_reveals_a_layer_moves_and_lands_back_on_the_shot(effect, tmp_path):
    """The revealed layer is the shot itself, so the window starts and ends on the shot and differs in between."""
    d = curve(effect, tmp_path)
    assert d[0] < NOISE and d[-1] < NOISE, (effect, d[0], d[-1])
    assert d.max() > d[0] + rc.CHANGED, (effect, float(d.max()), float(d[0]))


def change(effect, extra, tmp_path):
    """Largest per-frame change one setting makes over the effect at its measured defaults, on the moving test clip."""
    fill = rc.fill_clip(tmp_path)
    runs = []
    for name, sets in (("base", []), ("set", extra)):
        mov = tmp_path / f"{name}.mov"
        assert ec._run(ec.filter_ops(effect, fill, 30, rc.W, rc.H, extra=sets), mov)
        runs.append(rc.decode_rgba(mov))
    return float(rc.diff(runs[1], runs[0]).max())


def test_a_setting_the_resweep_found_drawing_still_draws(tmp_path):
    """D1: ec.blur.bilateral.colorize was `drew: false` before C11 and the re-sweep showed colorize=True changing the picture."""
    assert change("ec.blur.bilateral", [("colorize", True)], tmp_path) > rc.THIN


def test_a_dropdown_item_listed_in_drew_options_changes_the_picture(tmp_path):
    """D3: Add is in drew_options of ec.blur.cccross.transferMode (index 1; the default, Blend, is index 0)."""
    import json

    from tools import vocab_gen
    row = next(v for v in json.loads(vocab_gen.OUT.read_text(encoding="utf-8")) if v["id"] == "ec.blur.cccross.transferMode")
    assert "Add" in row["drew_options"]
    assert change("ec.blur.cccross", [("transferMode", row["spec"]["options"].index("Add"))], tmp_path) > rc.CHANGED


def test_a_matte_tool_that_needs_an_edge_draws_only_on_a_masked_clip(tmp_path):
    """ec.matte.refinesoft works on alpha edges: on the opaque clip it is the encoder's noise (1.8), with an ellipse mask it changes the picture (3.7)."""
    fill = rc.fill_clip(tmp_path)
    mask = ir.Mask(shape="ellipse", box=ir.Box(x=0.2, y=0.2, w=0.6, h=0.6))

    def peak(masks, name):
        on = ec._run(ec.filter_ops("ec.matte.refinesoft", fill, 30, rc.W, rc.H, masks=masks), tmp_path / f"on_{name}.mov")
        off = ec._run(ec.filter_ops("", fill, 30, rc.W, rc.H, masks=masks), tmp_path / f"off_{name}.mov")
        assert on and off
        a = rc.decode_rgba(tmp_path / f"on_{name}.mov")
        b = rc.decode_rgba(tmp_path / f"off_{name}.mov")
        return float(rc.diff(a, b).max())
    ops_on, ops_off = ec.filter_ops("ec.matte.refinesoft", fill, 30, rc.W, rc.H), ec.filter_ops("", fill, 30, rc.W, rc.H)
    assert ops_on != ops_off
    assert peak((), "plain") <= rc.CHANGED and peak((mask,), "masked") > rc.CHANGED


@pytest.mark.parametrize("effect", sorted(ec.PROGRESS))
def test_a_transition_with_a_next_picture_ends_on_it(effect, tmp_path):
    """`under` is what plays after the window: the clip starts as the shot and ends as that picture, for a plain wipe and for one with a layer picker."""
    from app.clients import ff
    fill, red = rc.fill_clip(tmp_path), tmp_path / "red.png"
    ff.run(["-f", "lavfi", "-i", f"color=c=red:size={rc.W}x{rc.H}", "-frames:v", "1", red])
    out = ec.filter_clip(effect, fill, 60, rc.W, rc.H, tmp_path / "t", under=red)
    assert out is not None
    frames = rc.decode_rgba(out)
    assert len(frames) == 60
    assert rc.diff(frames[:1], rc.decode_rgba(fill)[:1])[0] < NOISE
    last = frames[59][..., :3].reshape(-1, 3).mean(axis=0)
    assert last[0] > 200 and last[1] < 40 and last[2] < 40, (effect, last)


def test_an_exported_wipe_ends_on_the_slot_that_follows(tmp_path):
    """The whole route: two slots with their own pictures, a wipe ending at the cut, and the project beside the video holds the wiped clip."""
    from app import export
    from app.clients import ff
    clips = []
    for name, colour in (("a", "blue"), ("b", "red")):
        clips.append(tmp_path / f"{name}.mp4")
        ff.run(["-f", "lavfi", "-i", f"color=c={colour}:size={rc.W}x{rc.H}:rate=30", "-t", "3", "-pix_fmt", "yuv420p", clips[-1]])
    t = ir.Template(v=1, key="wipe", n_frames=60, narrative={"source": {"width": rc.W, "height": rc.H}},
                    slots=[ir.Slot(id="s01", start=0, end=30), ir.Slot(id="s02", start=30, end=60)],
                    effects=[ir.Effect(id="e01", type=ir.F[ir.EffectType](value="ec.transition.linearwipe"), start=0, end=30)])
    out = tmp_path / "out.mp4"
    report = export.export(t, out, fill=clips, effectcraft=tmp_path / "ec", work=tmp_path / "w")
    assert report == []
    means = [f[..., :3].reshape(-1, 3).mean(axis=0) for f in rc.decode_rgba(out)]
    assert means[0][2] > 200 and means[0][0] < 40, means[0]    # starts on slot 1, blue
    assert means[29][0] > 200 and means[29][2] < 40, means[29]  # the wipe has landed on slot 2, red
    assert means[40][0] > 200, means[40]
    assert "Fx e01" in out.with_suffix(".fcproj").read_text(encoding="utf-8")
