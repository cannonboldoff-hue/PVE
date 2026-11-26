"""C11 Q5: an EffectCraft transition played over its window by keying its progress setting (the op list; the render proof is `-m render`)."""
import math

import pytest

from app import ec

W, H, N = 270, 480, 60


def ops_of(effect, tmp_path, **kw):
    return ec.filter_ops(effect, tmp_path / "a.mov", N, W, H, **kw)


def tail(ops):
    i = next(i for i, o in enumerate(ops) if o[0] == "effect.apply")
    return ops[i:]


def test_the_progress_table_covers_every_ec_transition_and_each_path_is_a_float_setting():
    cat = ec.catalogue()
    transitions = sorted(e for e in cat if e.startswith("ec.transition."))
    assert len(transitions) == 17  # the 17 hand-tagged ids of the C11 plan
    assert sorted(ec.PROGRESS) == transitions
    for e, (path, first, last) in ec.PROGRESS.items():
        assert cat[e][path]["type"] == "float" and first == 0.0, e  # a progress setting is a number that starts at 0
        assert last is None or last > first, e


def test_filter_ops_keys_the_progress_setting_from_the_first_frame_to_the_last(tmp_path):
    got = tail(ops_of("ec.transition.linearwipe", tmp_path))
    assert got == [("effect.apply", {"effect": "ec.transition.linearwipe"}),
                   ("prop.addKey", {"layer": 1, "path": "effects/#1/completion", "time": 0.0, "value": 0.0}),
                   ("prop.addKey", {"layer": 1, "path": "effects/#1/completion", "time": (N - 1) / ec.FPS, "value": 100.0}),  # the last frame is frame 59, not 60
                   ("layer.newSolid", {"color": "#000000"}), ("layer.arrange", {"to": "back"})]  # over black: the shot wipes away to black


def test_a_templates_completion_is_the_end_value_and_is_never_also_set_statically(tmp_path):
    got = tail(ops_of("ec.transition.linearwipe", tmp_path, params={"completion": 60.0}))
    assert [o for o in got if o[0] == "prop.set"] == []  # a static set on a keyed setting would fight the keys
    assert [o[1]["value"] for o in got if o[0] == "prop.addKey"] == [0.0, 60.0]


def test_an_iris_radius_ends_at_the_frames_half_diagonal(tmp_path):
    keys = [o[1] for o in tail(ops_of("ec.transition.iriswipe", tmp_path)) if o[0] == "prop.addKey"]
    assert [k["path"] for k in keys] == ["effects/#1/outerRadius"] * 2
    assert keys[1]["value"] == pytest.approx(math.hypot(W, H) / 2)  # 275.5 px: the radius that just covers the frame


def test_another_setting_of_a_transition_is_set_statically_beside_the_keys(tmp_path):
    got = tail(ops_of("ec.transition.linearwipe", tmp_path, extra=[("wipeAngle", 45.0)]))
    assert ("prop.set", {"layer": 1, "path": "effects/#1/wipeAngle", "value": 45.0}) in got
    assert sum(o[0] == "prop.addKey" for o in got) == 2


def test_the_progress_setting_of_a_transition_is_out_of_scope_and_its_other_settings_stay_in():
    from tools import ec_inventory as ei
    cat = ec.catalogue()["ec.transition.linearwipe"]
    assert ei.scope_of("ec.transition.linearwipe", cat["completion"], {}) == ei.PROGRESS_OUT  # keyed by the converter: no template field names it
    assert [p for p in cat if ei.scope_of("ec.transition.linearwipe", cat[p], {}) == "in"] == [p for p in cat if p != "completion"]
    assert ei.scope_of("ec.transition.linearwipe", cat["completion"], {"ec.transition.linearwipe": "out: x"}) == "out: x"  # an effect that is out keeps its own reason


def test_a_sweep_of_a_transition_runs_over_the_keyed_route_and_never_sweeps_the_progress_setting(monkeypatch, tmp_path):
    from tools import real_sweep as rs
    routes = rs.export_builders("ec.transition.linearwipe", tmp_path / "a.mov")
    assert [r for r, _ in routes] == ["through ec.filter_ops, the progress setting keyed over the window"]
    assert [o[1]["path"] for o in routes[0][1]([], 60) if o[0] == "prop.addKey"] == ["effects/#1/completion"] * 2
    monkeypatch.setitem(rs.ec.PROGRESS, "ec.fake.fx", ("radius", 0.0, 100.0))
    monkeypatch.setattr(rs.ec, "catalogue", lambda: {"ec.fake.fx": {"radius": {"id": "radius", "type": "float", "default": 5.0}}})
    monkeypatch.setattr(rs.ec, "_run", lambda ops, mov: True)
    assert rs.sweep_effect("ec.fake.fx", ["radius"], {}, tmp_path, tmp_path, tmp_path / "w", lambda s, n: [("comp", {})], "test route") == []


def test_a_filter_that_is_not_a_transition_gets_no_keys(tmp_path):
    effect = next(e for e in ec.FILTER_PARAMS if e not in ec.PROGRESS)
    assert not [o for o in ops_of(effect, tmp_path) if o[0] == "prop.addKey"]
    assert ec.progress_ops(effect, {"a": 1}, N, W, H) == ({"a": 1}, [])
