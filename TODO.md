# TODO

Sorted by priority (P0 first). Each item follows the same fields. The detector, video-AI and renderer tasks were removed on 2026-11-18 with the old pipeline; the forward milestones are in `docs/Implementation-Plan.md`.

---

### GOLD-1 — Hand-label the gold reels as template JSON (`gold/reel01` … `gold/reel13`)
- **Priority:** P0
- **Category:** Accuracy & Testing
- **Description:** Each gold reel gets a `labels.json` in the compact `ir.Template` form (`ir.compact` / `ir.expand`), written with the vocabulary in `docs/model-prompt.md`. Open each video in a frame-stepping player (mpv `.` / `,`, VLC `e`) and write the template by watching it. Times are integer frames at 30 fps (`frame = round(seconds * 30)`). The `.mp4` files stay gitignored; commit only `labels.json`.
- **Why required:** the gold set is the only measure of real model accuracy and the model's test set. It is never used for training.
- **Business value:** lets us say how accurate reel analysis is, with numbers, before users see it.
- **Technical value:** gives the evaluator (E1) a ground truth, so model checkpoints can be compared run to run in `gold/history.jsonl`.
- **Dependencies:** none. The old per-reel drafts and `gold/README.md` format were removed; restore the reels from git history only as video sources.
- **Suggested order:** immediate.
- **Complexity:** L — about 13 reels, frame-level checking by a human.
- **Success criteria:** every `gold/reelNN/` has a `labels.json` that loads through `ir.expand`; no draft files are committed.
- **Found via:** direct instruction (2026-11-13), reworked 2026-11-18.

---

### GOLD-2 — Record the first model run
- **Priority:** P0
- **Category:** Accuracy & Testing
- **Description:** Once E1 exists and a checkpoint (T0) returns templates, score it against the gold labels and save the result as the first line of `gold/history.jsonl`. Set per-track targets from it.
- **Why required:** without a baseline, later model work cannot be shown to help or hurt.
- **Dependencies:** GOLD-1, E1, T0.
- **Suggested order:** right after T0.
- **Complexity:** S.
- **Success criteria:** `gold/history.jsonl` has a first line; `gold/targets.json` exists.
- **Found via:** reworked 2026-11-18 (the pipeline baseline was dropped with the pipeline).
