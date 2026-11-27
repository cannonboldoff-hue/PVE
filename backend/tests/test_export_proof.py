"""tools/export_proof.py: one baseline per companion set, one render per setting, an engine failure is a row (the renders are stubbed)."""
import numpy as np

from tools import export_proof as ep
from tools import synth_vocab as sv

FLOAT = {"id": "size", "type": "float", "min": 0.0, "max": 100.0, "default": 0.0}


def stub(monkeypatch, peaks: dict[str, float], fail: set[str] = frozenset()):
    """render() returns a flat frame whose level encodes the setting asked for, so diff() of it and the baseline is known."""
    calls = []

    def render(effect, params, fill, work):
        calls.append(dict(params))
        name = next((k for k in params if k in peaks or k in fail), None)
        if name in fail:
            raise RuntimeError("EffectCraft could not render it")
        return np.full((2, 4, 4, 3), peaks.get(name, 0.0) + params.get("mode", 0) * 0, dtype=np.float32)

    monkeypatch.setattr(ep, "render", render)
    return calls


def row(sid):
    return (sid, FLOAT, {"engine": "ec", "field": "param", "id": f"ec.x.{sid}", "spec": FLOAT | {"id": sid}})


def test_a_setting_that_changes_the_picture_has_its_peak_and_a_flat_one_has_zero(monkeypatch, tmp_path):
    calls = stub(monkeypatch, {"a": 30.0})
    monkeypatch.setattr(sv, "companions", lambda: {})
    got = ep.prove_effect("ec.x", [row("a"), row("b")], tmp_path, tmp_path, {})
    assert got["ec.x.a"]["peak"] == 30.0 and got["ec.x.b"]["peak"] == 0.0
    assert calls.count({}) == 1  # one baseline for the effect, not one per setting


def test_a_companion_is_the_baseline_and_a_done_setting_is_skipped(monkeypatch, tmp_path):
    calls = stub(monkeypatch, {"a": 5.0})
    monkeypatch.setattr(sv, "companions", lambda: {"ec.x.a": {"with": {"mode": 1}}})
    got = ep.prove_effect("ec.x", [row("a"), row("b")], tmp_path, tmp_path, {"ec.x.b": {"peak": 9}})
    assert list(got) == ["ec.x.a"] and {"mode": 1} in calls and {"mode": 1, "a": 25.0} in calls  # the companion alone, then with the setting


def test_an_engine_failure_is_a_row_not_a_stop(monkeypatch, tmp_path):
    stub(monkeypatch, {}, fail={"a"})
    monkeypatch.setattr(sv, "companions", lambda: {})
    got = ep.prove_effect("ec.x", [row("a"), row("b")], tmp_path, tmp_path, {})
    assert got["ec.x.a"]["peak"] is None and "could not render" in got["ec.x.a"]["error"] and got["ec.x.b"]["peak"] == 0.0
