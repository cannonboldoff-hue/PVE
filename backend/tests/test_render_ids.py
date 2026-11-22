"""Capability table (docs/capability.json) and the per-id render tests behind it.

The fast test checks the table's shape and that it covers the whole vocabulary. The `render` tests export one tiny
project per id with filmcraft-cli and need tools-bin; run them with `pytest -m render`."""
import json
import tempfile
from pathlib import Path

import pytest

from app import ir
from tools import render_check as rc

ROWS = json.loads(rc.CAPABILITY.read_text(encoding="utf-8"))
KEYS = {"field", "id", "writes", "renders", "note"}


def ids(field: str) -> set[str]:
    return {r["id"] for r in ROWS if r["field"] == field}


def test_capability_rows_have_one_shape():
    assert all(set(r) == KEYS for r in ROWS)
    assert len({(r["field"], r["id"]) for r in ROWS}) == len(ROWS)  # no id twice in a field
    assert all(r["renders"] in (True, False, None) for r in ROWS)
    assert all(not r["renders"] or r["writes"] for r in ROWS)  # drawn implies written


def test_capability_covers_the_vocabulary():
    assert ids("transition") == set(rc.real(ir.TransitionType))
    assert ids("effect") == set(rc.real(ir.EffectType))
    assert ids("text_preset") == {i for i in rc.real(ir.TextAnim) if i != "none"}
    assert ids("overlay") == set(rc.real(ir.OverlayKind))
    assert set(rc.MOTION) <= ids("speed") | ids("reverse") | ids("freeze") | ids("camera")


@pytest.fixture(scope="module")
def work():
    root = Path(tempfile.mkdtemp(prefix="render_ids_"))
    return root, rc.fill_clip(root)


@pytest.fixture(scope="module")
def base_transition(work):
    return rc.render(rc.project(rc.template()), work[0] / "base_t")


@pytest.fixture(scope="module")
def base_effect(work):
    return rc.render(rc.project(rc.template(), work[1]), work[0] / "base_e")


@pytest.mark.render
@pytest.mark.parametrize("id_", rc.real(ir.TransitionType))
def test_transition_renders(id_, work, base_transition):
    row = rc.case_transition(id_, work[0] / f"t_{id_}", base_transition)
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("id_", [i for i in rc.real(ir.EffectType) if not i.startswith("ec.")])
def test_effect_renders(id_, work, base_effect):
    row = rc.case_effect(id_, work[0] / f"e_{id_}", base_effect, work[1])
    assert row["renders"], row["note"]


@pytest.mark.render
@pytest.mark.parametrize("field", list(rc.MOTION))
def test_motion_renders(field, work):
    row = rc.case_motion(field, work[0] / f"m_{field}", work[1])
    assert row["renders"], row["note"]


@pytest.mark.render
def test_unknown_effect_id_is_caught(work, base_effect):
    """The check itself works: an id FilmCraft does not know loads but changes no pixel."""
    row = rc.case_effect("not_an_effect", work[0] / "e_bad", base_effect, work[1])
    assert row["writes"] and not row["renders"]
