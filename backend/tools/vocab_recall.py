"""Per-row eval of a template model on held-out synthetic reels (C10): which rows of docs/vocabulary.json did it learn?

    from tools import vocab_recall; vocab_recall.report(vocab_recall.score(truth_templates, predicted_templates))

truth and predicted are lists of `ir.Template`, the same reels in the same order. For each vocabulary key (`field:id`) the score is the
reels that carry it in the truth, the ones where the prediction carries it too (recall), and the reels where the prediction wrote it with
no truth (a false write: the failure a `drew: false` row risks). The report groups keys by field and by `visible` / `silent` (`drew: false`:
no picture shows it, so a miss there is a data-coverage problem, not a vision problem). The gold reels are not used here."""
from collections import Counter

from app import ir
from tools import synth_vocab as sv


def score(truth: list[ir.Template], pred: list[ir.Template]) -> dict[str, dict[str, int]]:
    assert len(truth) == len(pred), "truth and prediction are different reels"
    out: dict[str, Counter] = {}
    for t, p in zip(truth, pred, strict=True):
        a, b = sv.all_covers(t), sv.all_covers(p)
        for k in a | b:
            c = out.setdefault(k, Counter())
            c["truth"] += k in a
            c["hit"] += k in a and k in b
            c["false"] += k in b and k not in a
    return {k: dict(c) for k, c in out.items()}


def report(per_key: dict[str, dict[str, int]]) -> dict[str, dict]:
    """field -> {"visible" | "silent": {"rows", "truth", "recall", "false"}}; recall is hits over truth reels, None when no reel carried the row."""
    silent = {sv.key(r) for r in sv.rows() if r.get("drew") is False}
    acc: dict[tuple[str, str], Counter] = {}
    for k, c in per_key.items():
        g = acc.setdefault((k.split(":", 1)[0], "silent" if k in silent else "visible"), Counter())
        g["rows"] += 1
        g["truth"] += c.get("truth", 0)
        g["hit"] += c.get("hit", 0)
        g["false"] += c.get("false", 0)
    out: dict[str, dict] = {}
    for (field, kind), g in sorted(acc.items()):
        out.setdefault(field, {})[kind] = {"rows": g["rows"], "truth": g["truth"], "recall": round(g["hit"] / g["truth"], 4) if g["truth"] else None, "false": g["false"]}
    return out
