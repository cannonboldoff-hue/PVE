"""Filters drawn at export (app/export.py): which effects are jobs, and how the converter places and reports them.

Hand-built templates with exact ground truth and no EffectCraft or FilmCraft. The pixels are measured in
test_render_ids.py (`pytest -m render`)."""
from typing import get_args

import pytest

from app import convert, ec, export, ir


def template(**extra) -> ir.Template:
    """Four 45-frame slots (a 180-frame reel)."""
    slots = [ir.Slot(id=f"s{i + 1:02d}", start=i * 45, end=(i + 1) * 45) for i in range(4)]
    return ir.Template(v=1, key="check", n_frames=180, slots=slots, **extra)


def fx(id_: str, type_: str, start: int, end: int, **kw) -> ir.Effect:
    return ir.Effect(id=id_, type=type_, start=start, end=end, **kw)


def names(p: dict) -> list[str]:
    seq = next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    return [x["name"] for x in seq["video_tracks"]]


def track(p: dict, name: str) -> dict:
    seq = next(v for v in p["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    return next(x for x in seq["video_tracks"] if x["name"] == name)["items"][0]


@pytest.fixture
def clip(tmp_path):
    f = tmp_path / "filtered.mov"
    f.write_bytes(b"x")
    return f


def test_every_ec_effect_is_a_generator_or_has_filter_settings():
    ec_ids = {i for i in get_args(ir.EffectType) if i.startswith("ec.")}
    assert set(ec.FILTERS) | set(ec.GENERATORS) == ec_ids and not set(ec.FILTERS) & set(ec.GENERATORS)


def test_filter_jobs_are_the_filters_that_have_a_window():
    t = template(effects=[fx("e01", "ec.stylize.glow", 10, 40), fx("e02", "ec.generate.lensflare", 10, 40),
                          fx("e03", "ec.time.echo", 170, 400),  # runs past the reel: clamped to 170..180
                          fx("e04", "ec.stylize.ccburnfilm", 200, 220),  # outside the reel: no window, no job
                          fx("e05", "gaussian_blur", 10, 40)])
    assert [(e.id, w) for e, w in export.filter_jobs(t)] == [("e01", (10, 40)), ("e03", (170, 180))]


def test_a_baked_filter_sits_over_the_slots_and_under_the_effects(clip):
    t = template(effects=[fx("e01", "gaussian_blur", 0, 60), fx("e02", "ec.stylize.cckaleida", 10, 40, strength=0.5),
                          fx("e03", "ec.time.echo", 60, 90, strength=5)])
    p, report = convert.to_project(t, filters={"e02": clip, "e03": clip})
    assert names(p)[:4] == ["Slots", "Fx e02", "Fx e03", "Fx e01"]  # filters first, then the FilmCraft effect over them
    c = track(p, "Fx e02")
    assert (c["start"], c["duration"]) == (convert.tk(10), convert.tk(30))
    assert c["effects"][1]["params"]["opacity"] == convert.P("Float", 50.0)  # strength is the clip's opacity: 0 shows the plain slots
    assert track(p, "Fx e03")["effects"][1]["params"]["opacity"] == convert.P("Float", 100.0)  # clamped
    assert report == []
    assert [e.id for e in convert.rendered_label(t, report).effects] == ["e01", "e02", "e03"]  # drawn, so the label keeps them


def test_a_clamped_filter_window_and_a_parameter_it_has_no_place_for_are_reported(clip):
    t = template(effects=[fx("e01", "ec.time.echo", 170, 400, params={"foo": 1})])
    _, report = convert.to_project(t, filters={"e01": clip})
    assert [(r["kind"], r["id"], r["start"], r["end"]) for r in report] == [
        ("effect_window", "e01", 170, 180), ("effect_param", "e01:foo", 170, 180)]


def test_filters_that_are_not_drawn_say_why_and_leave_the_label(tmp_path, monkeypatch):
    t = template(effects=[fx("e01", "ec.stylize.glow", 10, 40)])
    why = lambda **k: [r["reason"] for r in convert.to_project(t, **k)[1]]  # noqa: E731
    assert why() == [convert.LOSS_FILTER]  # the editable project: drawn at export, not here
    assert why(filters={}) == [convert.LOSS_NO_EC]  # an export was tried without EffectCraft
    monkeypatch.setattr(convert.ec, "available", lambda: True)
    assert why(filters={}, effectcraft=tmp_path) == [convert.LOSS_EC_FAILED]  # tried and failed
    monkeypatch.setattr(convert, "capability", lambda: {("effect", "ec.stylize.glow"): {"renders": False}})
    f = tmp_path / "f.mov"
    f.write_bytes(b"x")
    assert why(filters={"e01": f}, effectcraft=tmp_path) == [convert.LOSS_NOT_RENDERING]  # the table says it does not draw
    assert convert.rendered_label(t, convert.to_project(t)[1]).effects == []


def test_the_cache_name_follows_the_source_file(tmp_path):
    ops = [("effect.apply", {"effect": "x"})]
    assert ec._name(ops, 30, "1:1") == ec._name(ops, 30, "1:1")
    assert ec._name(ops, 30, "1:1") != ec._name(ops, 30, "2:1") != ec._name(ops, 30, "2:2")
    src = tmp_path / "shot.mp4"
    assert ec.filter_clip("ec.stylize.glow", src, 30, 270, 480, tmp_path) is None  # no such file
    src.write_bytes(b"x")
    assert ec.filter_clip("ec.generate.lensflare", src, 30, 270, 480, tmp_path) is None  # not a filter


class Calls:
    """Stands in for run_export and ec.filter_clip: records the calls and writes a file for each export."""

    def __init__(self, tmp_path, monkeypatch, *, fail_filter: str | None = None, fail_final: bool = False):
        self.exports: list[tuple[str, int | None, int | None]] = []
        self.clip = tmp_path / "f.mov"
        self.clip.write_bytes(b"x")

        def run_export(proj, out, *, start=None, end=None):
            self.exports.append((out.name, start, end))
            if fail_final and start is None:
                return False
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"x")
            return True

        monkeypatch.setattr(export, "run_export", run_export)
        monkeypatch.setattr(ec, "filter_clip", lambda eff, *a, **k: None if eff == fail_filter else self.clip)


def test_export_renders_each_filter_window_then_the_whole_video(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "available", lambda: True)
    calls = Calls(tmp_path, monkeypatch, fail_filter="ec.stylize.glow")
    t = template(effects=[fx("e01", "ec.stylize.glow", 10, 40), fx("e02", "ec.stylize.cckaleida", 50, 90)])
    report = export.export(t, tmp_path / "out.mp4", effectcraft=tmp_path, work=tmp_path / "w")
    assert calls.exports == [("shot_e01_10_40.mp4", 10, 40), ("shot_e02_50_90.mp4", 50, 90), ("out.mp4", None, None)]
    assert [(r["id"], r["reason"]) for r in report] == [("e01", convert.LOSS_EC_FAILED)]  # glow failed, the export went on


def test_export_without_effectcraft_only_exports_the_video(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "available", lambda: False)
    calls = Calls(tmp_path, monkeypatch)
    report = export.export(template(effects=[fx("e01", "ec.time.echo", 10, 40)]), tmp_path / "out.mp4", effectcraft=tmp_path, work=tmp_path / "w")
    assert calls.exports == [("out.mp4", None, None)]
    assert [r["reason"] for r in report] == [convert.LOSS_NO_EC]


def test_export_fails_when_the_final_video_cannot_be_made(tmp_path, monkeypatch):
    Calls(tmp_path, monkeypatch, fail_final=True)
    with pytest.raises(RuntimeError, match="out.mp4"):
        export.export(template(), tmp_path / "out.mp4", effectcraft=tmp_path, work=tmp_path / "w")


def test_template_settings_reach_an_ec_effect_as_prop_set_values():
    cat = ec.catalogue()
    assert "ec.stylize.glow" in cat and cat["ec.stylize.glow"]["colorA"]["type"] == "color"
    out, dropped = ec.valid("ec.stylize.glow", {"colorA": "#FF0000", "colorB": "bogus", "nope": 1}, 270, 480)
    assert out == {"colorA": [1.0, 0.0, 0.0, 1.0]} and sorted(dropped) == ["colorB", "nope"]
    assert ec.prop_value({"type": "point2"}, [0.5, 0.25], 270, 480) == [135.0, 120.0]
    assert ec.prop_value({"type": "choice", "options": ["a", "b"]}, "b", 1, 1) == 1 and ec.prop_value({"type": "bool"}, 1, 1, 1) is None
    assert ec.prop_value({"type": "float"}, True, 1, 1) is None


def test_a_transition_filter_is_given_the_picture_after_its_window_and_none_at_the_reel_end(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "available", lambda: True)
    calls = Calls(tmp_path, monkeypatch)
    monkeypatch.setattr(export.ff, "run", lambda args, cwd=None: args[-1].write_bytes(b"x"))
    got = {}
    monkeypatch.setattr(ec, "filter_clip", lambda eff, src, frames, w, h, out, params, masks, under: got.__setitem__(src.name, under) or calls.clip)
    t = template(effects=[fx("e01", "ec.transition.linearwipe", 10, 30), fx("e02", "ec.transition.linearwipe", 150, 180)])
    end = max(s.end for s in t.slots)
    assert end == 180  # the second window ends with the reel
    export.export(t, tmp_path / "out.mp4", effectcraft=tmp_path, work=tmp_path / "w")
    assert got["shot_e01_10_30.mp4"].name == "next_30.png" and got["shot_e02_150_180.mp4"] is None
    assert ("next_30.mp4", 30, 31) in calls.exports


def test_a_transition_whose_next_picture_cannot_be_made_stays_a_report_row(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "available", lambda: True)
    calls = Calls(tmp_path, monkeypatch)

    def broken(args, cwd=None):
        raise RuntimeError("decode failed")

    monkeypatch.setattr(export.ff, "run", broken)
    report = export.export(template(effects=[fx("e01", "ec.transition.linearwipe", 10, 30)]), tmp_path / "out.mp4", effectcraft=tmp_path, work=tmp_path / "w")
    assert [(r["id"], r["reason"]) for r in report] == [("e01", convert.LOSS_EC_FAILED)] and calls.exports[-1] == ("out.mp4", None, None)
