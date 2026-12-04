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

---

### T0-1 — First fine-tune on Kaggle (`T0-Kaggle.ipynb`)
- **Priority:** P0
- **Category:** Model
- **Description:** Run `backend/tools/t0_prep.py` over the D1 shards (`data/synth_d1/shards/*.tar`; reels without effects only), upload `training/t0` as a private Kaggle Dataset, and run `T0-Kaggle.ipynb` (Qwen3-VL-2B, QLoRA, 2x T4, 24k-token chunks, every chunk of every reel). Resume across sessions by attaching the previous output.
- **Why required:** T0 is the first model stage; G2 needs a checkpoint.
- **Dependencies:** F1 gate and F2 chunker (minimal versions done 2026-11-28), D1 reels. Gold scoring needs GOLD-1 and E1.
- **Suggested order:** now, in parallel with GOLD-1.
- **Complexity:** M (GPU time; about 24.5 chunks a reel at gate threshold 5, measured on 10 reels).
- **Success criteria:** an adapter in the notebook output, `eval.json` with the valid-JSON share on held-out synthetic chunks, and the cell 5 token estimate within 10%.
- **Open:** not run on Kaggle; whether 24k tokens fits a T4; the gate threshold is 5 (no cuts lost on 10 reels); the prompt line "Nothing starts or ends inside a gap" is still false for 41 of 152 transition boundaries.
- **Found via:** user request, 2026-11-28.

---

### T0c-EFFECTS — Teach effects and other hard-to-see edits from before / after clips
- **Priority:** P2
- **Category:** Model / Data
- **Description:** Build a per-feature training set: the same source photo or video rendered twice with FilmCraft / EffectCraft, once plain ("before") and once with one change ("after"). Each pair becomes training chunks whose target is that one entry (id, frames), so rare ids get isolated, clean examples instead of the 0.1 spread in the T0b reel sampler (`docs/T0b-Data-Plan.md` C1). Start with effects (the ids gold holds, 143 effects in the gold templates, and the ids the model gets wrong after T0b), then the other tracks that scored low in T0b session 4: overlays (floating picture on or off, size and place), speed (normal vs slowed or sped up), camera (static vs zoom, pan, shake, `other`), text and text animation (none vs one caption and preset), transitions (hard cut vs one type), layout (full frame vs `blur_fill` or collage) and masks. Plan and table: `docs/artifacts/melies-training-journey.html` section 7.
- **Why required:** T0b effect rows are sparse (40% of reels, 0.1 weight over the long tail); isolated pairs raise per-id coverage cheaply.
- **Dependencies:** T0b plateau on gold (stage rule); per-effect error list from the T0b gold run; converter draws the id (`pytest -m render`).
- **Suggested order:** after the T0b gold runs finish; decide from the per-track effect F1.
- **Complexity:** M.
- **Success criteria:** effect track F1 on gold rises over the T0b baseline without lowering the other tracks.
- **Open:** (1) the model sees only the "after" clip at run time, so the "before" clip is for building the label and for a contrast check, not a model input (a diff input would break the one prompt); (2) pairs must not use gold footage; (3) effects with `drew: false` in `docs/vocabulary.json` cannot be paired.
- **Found via:** user idea, 2026-12-03.

---

### D1-ZIP — One gated zip per 100 synthetic reels
- **Priority:** P0
- **Category:** Data
- **Description:** Make the synthetic dataset pipeline run in batches of 100: render 100 reels, pass them through the frame gate (`app/gate.py`) and chunker, pack that batch into one zip, then start the next batch. Today `tools/synth_local.py` stops at `shard_NNN.tar` and `tools/t0_prep.py` is run by hand into one `training/t0` folder. `shard_000` to `shard_009` already exist, so they only need gating and zipping, not re-rendering.
- **Why required:** the user asked for the dataset to be delivered as one zip per 100 reels.
- **Dependencies:** F1 gate and F2 chunker (done). Blocks nothing yet; it changes the input of T0-1.
- **Success criteria:** each batch of 100 reels ends as one zip without a manual step; `T0-Kaggle.ipynb` trains on all attached batches.
- **Open:** (1) where each zip goes, and whether the frames or tar can be deleted after it is made (asked, not answered); (2) disk: gated frames were 3.27 GB per 100 reels at threshold 5, more is expected at the current threshold 2 (not measured), and C: had 37 GB free on 2026-11-28; (3) `T0-Kaggle.ipynb` reads only the first `samples.jsonl` it finds.
- **Not started:** no design approved.
- **Found via:** user request, 2026-11-28.

---

### CORE-1 — Converter draws every part of the template (C1b to C1k)
- **Priority:** P0
- **Category:** Rendering
- **Description:** Grow `tools/filmcraft_bridge.py` into `app/convert.py` and replace markers with native FilmCraft fields, one part per session, each with a per-id render test (`pytest -m render`). Order: C1b loss report, rendered label, seeded colour per asset, slots-only switch (done); C1c transitions (done); C1d effects, speed, reverse, freeze, camera, shake (done); C1e collage boxes (done); C1f text presets, `ec.*` generators, overlays (done).
- **Why required:** the same converter feeds training data (D1), the product (B) and the round-trip check. Today transitions and effects are markers, so a rendered video disagrees with its template.
- **Dependencies:** C1a is done (`docs/capability.json`: 76 transitions, 39 FilmCraft effects and 4 motion fields draw natively).
- **Complexity:** L.
- **Success criteria:** `docs/capability.json` has no `renders: false` for a field the converter writes; the loss report lists only parts still marked not drawn.
- **Status 2026-11-22:** done through C1k. Left by decision: 6 `ec.*` filters, sticker / emoji / logo, rotation inside a collage box, collage reading for Premiere and After Effects. The five collage gaps are closed (C1g to C1k): cover crop for boxes, camera and shake inside a box, `blur_fill`, shot-to-collage transitions, VN collage slots. Not measured: a user's shot of another shape after replace-media in FilmCraft, the look of `blur_fill` against VN's own blur.
- **Status 2026-11-22 (C2):** the 6 `ec.*` filters are drawn at export by `app/export.py` (FilmCraft slots-only window, EffectCraft filter, final export). Left by decision now: sticker / emoji / logo, rotation inside a collage box, collage reading for Premiere and After Effects. Open for T4: export from a user's own edited `.fcproj`.
- **Found via:** `docs/artifacts/pve-pipelines.html`, goal set 2026-11-22.

---

### CORE-2 — Promote measured engine capabilities into the vocabulary (C4)
- **Priority:** P1
- **Category:** Rendering
- **Description:** C3 measured what FilmCraft and EffectCraft draw beyond the model's vocabulary (the `via: raw` rows of `docs/capability.json`: 78 of 78 in-scope transitions, 70 of 77 effects, 206 of 230 structural cases, 113 of 233 EffectCraft effects at defaults). Rank the in-scope ids that draw by how often the readers meet them in templates that are not gold reels, then add them in batches: an optional `ir.py` field, a `convert.py` writer, a `docs/capability.json` row and the `docs/model-prompt.md` vocabulary. Structural features need new IR fields (blend on overlays and layers, masks, a grade on effects, text style additions, caption tracks).
- **Why required:** the model can only name what the converter can draw, and real reels use colour grades, blend modes, masks and styled text that the vocabulary lacks.
- **Dependencies:** C3 (done), a corpus of non-gold templates from the readers. Do not rank on gold reels.
- **Complexity:** L.
- **Success criteria:** every promoted id has a writer, a `renders: true` row and a per-id render test; the loss report shrinks for templates that use it.
- **Status 2026-11-24 (C4):** done except the EffectCraft filters: a template can ask for colour grade and 17 more FilmCraft effects (params in FilmCraft's units), blend modes, masks, text style, keyframe easing, keying and 18 EffectCraft generators and particles. 390 converter rows, 532 raw rows. See `docs/Implementation-Plan.md` C4.
- **Status 2026-11-24 (C5):** the prompt settings are generated from the table (`tools/prompt_gen.py`), the D1 sampler deals the C4 ids, 127 EffectCraft filters are promoted (the measure baseline was the problem, now fixed), points, wheels and curves have a template form, text and shape styling, slow motion and EffectCraft settings (2,464 as spec rows) are in. See `docs/Implementation-Plan.md` C5.
- **Status 2026-11-25 (C6):** captions, `fit`, masks on effects, fonts, LUT files, cutouts (Roto Brush), text behaviours and the talking-head guidance are in; see `docs/Implementation-Plan.md` C6. SYSTEM is 9,606 tokens. Open: classical Roto Brush on real footage, a real reel from the sampler with captions and cutouts, a talking-head D1 family and gold reel, the full `pytest -m render` after C6.
- **Open:** (1) SYSTEM prompt: settled by C10 (2026-11-26), now 1,780 tokens (was 11,475), rules only; the vocabulary is learned from the training data, so the open work is the coverage gate on the real plan and the per-row eval after T0 (`docs/Implementation-Plan.md` C10); (2) captions with `burnCaptions`, `scale_to_frame`, masks on effects; (3) effects that draw nothing at defaults or with 6 probes stay raw; (4) a real reel render from the widened D1 sampler was not run.
- **Status 2026-11-26 (C9 P5):** stale flags cleared, 12 rows added, EffectCraft layer settings fed the shot (`app/ec.filter_ops`), 28 more settings seen drawing, every `drew: false` row (589) carries a `why`. Open: the full `pytest -m render` result (P4), the sampler dealing masks to alpha-edge effects.
- **Status 2026-11-26 (menu pruned):** vocabulary 3,068 rows (175 `drew: false`, all with a `with` companion); rows that draw nothing are only in `docs/capability.json`. Transition filters reveal the next picture as a still. Open: full `pytest -m render`; no way yet to re-draw filters from the user's edited `.fcproj` (export takes the template and the shots); the re-test tools (`real_sweep --flat`, `real_check`, `real_recipes`) now see only rows still on the menu. This replaces open items (1) and (4) below.
- **Status 2026-11-26 (C11):** vocabulary 3,630 rows, drift 0, three-way test in the default suite. Open: (1) 744 `drew: false` rows (577 of them old ones the fixed sweep could not wake; 157+ need their `with` companion); (2) render proof of the new settings through `app/export.py`; (3) the sampler does not deal masks to alpha-edge effects; (4) transitions reveal only the shot (no second slot as the revealed layer).
- **Found via:** user question 2026-11-23, why colour grading, keyframes, masks and styled text were not in the capability table.

---

### D1-SCALE — Run `Syntatic.ipynb` on Colab (10,000 synthetic reels)
- **Priority:** P1
- **Category:** Data
- **Description:** Make `pve_code.zip` (`python -m tools.colab_zip`), upload it to `MyDrive/pve_synth/`, run the notebook cell by cell. Cell 5 (smoke render) is the gate: Linux FilmCraft / EffectCraft headless on Colab is untried.
- **Dependencies:** Drive with 100 GB free; a Linux build of FilmCraft 0.20.1 and EffectCraft 0.24.1 (the notebook looks for a release, then builds from source); the OpenVid-1M licence risk in `docs/Security.md` 4.2.
- **Not verified:** the notebook has not been run; the render time per reel is unmeasured.
