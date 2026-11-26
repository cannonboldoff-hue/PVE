"""vocab_recall: exact hits, misses and false writes between two hand-built templates."""
from app import ir
from tools import synth_vocab as sv
from tools import vocab_recall as vr

ROWS = [{"engine": "fc", "field": "effect", "id": "vignette"}, {"engine": "fc", "field": "effect", "id": "tint"},
        {"engine": "fc", "field": "effect", "id": "invert", "drew": False}]


def reel(*effects: str) -> ir.Template:
    return ir.Template(v=1, key="x", n_frames=900, slots=[ir.Slot(id="s01", start=0, end=900)],
                       effects=[ir.Effect(id=f"e{i}", type=ir.F[ir.EffectType](value=e), start=0, end=45) for i, e in enumerate(effects)])


def test_score_counts_hits_misses_and_false_writes(monkeypatch):
    monkeypatch.setattr(sv, "rows", lambda: ROWS)
    truth = [reel("vignette", "invert"), reel("vignette")]
    pred = [reel("vignette", "tint"), reel("invert")]
    got = vr.score(truth, pred)
    assert got["effect:vignette"] == {"truth": 2, "hit": 1, "false": 0}
    assert got["effect:invert"] == {"truth": 1, "hit": 0, "false": 1}  # missed in reel 1, written with no truth in reel 2
    assert got["effect:tint"] == {"truth": 0, "hit": 0, "false": 1}
    assert vr.report(got) == {"effect": {"visible": {"rows": 2, "truth": 2, "recall": 0.5, "false": 1},
                                         "silent": {"rows": 1, "truth": 1, "recall": 0.0, "false": 1}}}
