"""E1: score a model's template JSON against the gold labels, per track.

    cd backend && .venv\\Scripts\\python -m tools.score_model <preds.jsonl> [--out gold/history.jsonl] [--by-id]

Each track is scored by F1 over matched items: a predicted item counts as a hit when a gold item of the same kind
lies within TOL frames (cuts are scored both exactly and within TOL). The core works on tp/fp/fn counts, so the
caller can score whole reels (one (pred, gold) pair a reel) or single chunks (one pair a chunk, counts summed): the
notebook does the latter, since F3's whole-reel join does not exist yet. Scoring the gold labels against themselves
gives F1 1.0 on every track; moving one cut by more than TOL drops only the cut track (tests/test_score_model.py).

preds.jsonl: one JSON object a chunk, {"reel_id","S","E","pred","target"} (the notebook's eval writes it). `pred`
and `target` are compact ir.Template JSON for [S, E); a `pred` that does not parse or expand scores as an empty
template (every gold item in that chunk is a miss), which is the honest cost of an unusable answer."""
import argparse
import json
import time
from pathlib import Path

from app import ir

TOL = 2  # frames: a predicted boundary within this many frames of a gold one is the same edit
BASELINE = ("cut", "cut@2", "transition", "effect", "text", "text_anim", "speed", "camera", "layout")  # macro_f1's tracks: fixed, so runs compare
LABELLED = ("transition", "effect", "camera", "layout", "overlay")  # also scored by label alone: wrong label and wrong timing told apart
BY_ID = LABELLED + ("text_anim",)  # tracks --by-id breaks down per label


def _cuts(t):
    return [s.start for s in t.slots[1:]]  # slot starts after the first; the chunk start S is not a cut


def _windows(xs):
    return [(x.type.value, x.start, x.end) for x in xs]


def _tracks(t):
    """Each track as a list of comparable items. Cuts are bare frames (matched within TOL); every other item is a
    tuple whose first field is the label (matched exactly) and whose remaining fields are frames (within TOL)."""
    return {
        "cut": _cuts(t),
        "transition": _windows([x for x in t.transitions if x.start != x.end]),
        "effect": _windows(t.effects),
        "text": [(x.text, x.start, x.end) for x in t.texts],
        "text_anim": [(x.anim_in.value, x.start) for x in t.texts if x.anim_in.value != "none"],
        "speed": [(tuple(map(tuple, s.speed)), s.start) for s in t.slots if s.speed != [(0.0, 1.0)]],
        "camera": [(s.camera.value, s.start) for s in t.slots if s.camera.value != "static"],
        "layout": [(s.layout.value, s.start) for s in t.slots if s.layout.value != "single"],
        "overlay": [(o.kind.value, o.start, o.end) for o in t.overlays],
        "text_norm": [(x.text.value.strip().casefold(), x.start, x.end) for x in t.texts],
    }


def _match(pred, gold, within):
    """Greedy tp/fp/fn between two item lists: each gold item pairs with at most one still-free pred item for
    which within(pred_item, gold_item) is true. Order-independent; ties go to the earliest free pred item."""
    free = list(pred)
    tp = 0
    for g in gold:
        for i, p in enumerate(free):
            if within(p, g):
                del free[i]
                tp += 1
                break
    return tp, len(free), len(gold) - tp  # tp, fp (pred left over), fn (gold left over)


def _near_tuple(a, b):
    return a[0] == b[0] and all(abs(x - y) <= TOL for x, y in zip(a[1:], b[1:]))


def _within_for(track):
    return (lambda a, b: a == b) if track == "cut" else _near_tuple  # the "cut" track is exact; "cut@TOL" is within TOL


def f1(tp, fp, fn):
    if tp + fp + fn == 0:
        return 1.0  # nothing to find and nothing wrongly found
    if tp == 0:
        return 0.0
    p, r = tp / (tp + fp), tp / (tp + fn)
    return round(2 * p * r / (p + r), 4)


def add_counts(total, pred_t, gold_t):
    """Add one (pred, gold) pair's tp/fp/fn into `total` (a dict track -> [tp, fp, fn]); cuts also as cut@TOL."""
    pt, gt = _tracks(pred_t), _tracks(gold_t)
    rows = [(k, pt[k], gt[k], _within_for(k)) for k in gt] + [("cut@%d" % TOL, pt["cut"], gt["cut"], lambda a, b: abs(a - b) <= TOL)]
    rows += [(f"{k}_label", [x[0] for x in pt[k]], [x[0] for x in gt[k]], lambda a, b: a == b) for k in LABELLED]
    for track, pred, gold, within in rows:
        tp, fp, fn = _match(pred, gold, within)
        c = total.setdefault(track, [0, 0, 0])
        c[0] += tp; c[1] += fp; c[2] += fn


def add_by_id(total, pred_t, gold_t):
    """Add one (pred, gold) pair's tp/fp/fn per label into `total` (track -> label -> [tp, fp, fn]), timing within TOL as in the
    track scores. Shows which ids the model misses (fn), invents (fp) or gets (tp): the T0c plan's priority effect ids."""
    pt, gt = _tracks(pred_t), _tracks(gold_t)
    for track in BY_ID:
        for label in {x[0] for x in pt[track]} | {x[0] for x in gt[track]}:
            tp, fp, fn = _match([x for x in pt[track] if x[0] == label], [x for x in gt[track] if x[0] == label], _near_tuple)
            c = total.setdefault(track, {}).setdefault(label, [0, 0, 0])
            c[0] += tp; c[1] += fp; c[2] += fn


def report_by_id(total):
    """total (track -> label -> counts) -> the same with f1, each track's labels sorted by most misses plus false alarms first."""
    return {t: {k: {"tp": tp, "fp": fp, "fn": fn, "f1": f1(tp, fp, fn)}
                for k, (tp, fp, fn) in sorted(ls.items(), key=lambda kv: (-(kv[1][1] + kv[1][2]), kv[0]))} for t, ls in total.items()}


def report(total):
    """total (track -> [tp, fp, fn]) -> track -> {tp, fp, fn, f1}, plus macro_f1 (the BASELINE tracks) and macro_f1_all (every
    track), each over the tracks that have any gold item."""
    out = {t: {"tp": tp, "fp": fp, "fn": fn, "f1": f1(tp, fp, fn)} for t, (tp, fp, fn) in total.items()}

    def macro(tracks) -> float:
        seen = [out[t]["f1"] for t in tracks if t in total and total[t][0] + total[t][2] > 0]
        return round(sum(seen) / len(seen), 4) if seen else 1.0
    out["macro_f1"], out["macro_f1_all"] = macro(BASELINE), macro(total)
    return out


def _expand(s):
    try:
        return ir.expand(json.loads(s))
    except Exception:
        return None


def score_chunks(rows):
    """rows: dicts with `pred` and `target` (compact chunk templates). A pred that will not expand scores empty."""
    total, unusable = {}, 0
    empty = ir.expand({"v": 1, "key": "_", "n_frames": 1, "slots": []})  # an unusable answer sees no edits at all
    for r in rows:
        gold = _expand(r["target"])
        pred = _expand(r["pred"])
        if pred is None:
            unusable += 1
            pred = empty
        add_counts(total, pred, gold)
    rep = report(total)
    rep["chunks"] = len(rows)
    rep["unusable_json"] = unusable
    return rep


def score_by_id(rows):
    """rows as score_chunks: track -> label -> {tp, fp, fn, f1}. An unusable pred counts as empty (all its gold labels are misses)."""
    total = {}
    empty = ir.expand({"v": 1, "key": "_", "n_frames": 1, "slots": []})
    for r in rows:
        add_by_id(total, _expand(r["pred"]) or empty, _expand(r["target"]))
    return report_by_id(total)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("preds", type=Path, help="preds.jsonl from the notebook's eval (pred + target a chunk)")
    ap.add_argument("--out", type=Path, help="append the report as one line to this history file")
    ap.add_argument("--by-id", action="store_true", help="print tp/fp/fn per effect, transition, camera, layout, overlay and text_anim id instead")
    a = ap.parse_args()
    rows = [json.loads(line) for line in a.preds.read_text(encoding="utf-8").splitlines() if line.strip()]
    if a.by_id:
        print(json.dumps(score_by_id(rows), indent=1))
        return
    rep = score_chunks(rows)
    print(json.dumps(rep, indent=1))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **rep}) + "\n")
        print("appended to", a.out)


if __name__ == "__main__":
    main()
