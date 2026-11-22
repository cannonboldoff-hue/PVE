# PVE Implementation Plan

Forward plan, written 2026-11-18. `docs/mvp-plan.md` is the historical record of M0 to M12 (the old web MVP, removed 2026-11-18); this file covers what comes next: the gold labels, the evaluator, the frame gate, the model stages, the converter, and the data. Every threshold and cost here is an estimate to confirm by measurement. One milestone per session, in order, unless a dependency line says otherwise.

## 0. Rules for every milestone

1. Read the files listed under "Read first" before editing.
2. Run `cd backend && .venv\Scripts\python -m pytest -q` before and after. The suite must stay green.
3. Reuse before writing. The IR in `backend/app/ir.py` is the only template schema; the model emits it.
4. Thresholds are named constants at the top of their module, each with a one-line comment on the trade-off.
5. Every new module gets a test with exact ground truth (a synthetic clip or hand-built JSON).
6. A milestone is done when its "Done when" line is shown true, not when the code exists. Tick the box in this file and add one dated line to section 9.
7. If this plan is wrong, fix it in the same commit and say so in section 9.
8. Subagents follow `CLAUDE.md` rule 5 (model one tier below the main agent).
9. Do not reopen decisions listed in `docs/PRD.md` section 4 (audio, shots-only fidelity, no segmentation models).

## 1. Dependency map

```
G1 gold labels -> G2 baseline -> F1 gate -> F2 chunker -> F3 join
                               \                          |
                                -> D1 synthetic data ---> T0 trial -> T1 pilot -> T2 whole reel -> T3 largest -> T4 production
                                -> D2 real-reel readers --^
                                                    C1 converter (can start after F3; needed before T1 results are usable)
                                                    E1 evaluator (needed before T0)
```

## 2. Milestones

### G1. Hand-label the gold reels (TODO GOLD-1, P0)
- [ ] Reels `gold/reel01` to `gold/reel13`. The old detector-prefilled drafts and `gold/README.md` were removed from the tree; the `.mp4` files are gitignored and only `labels.json` is committed.
- [ ] Scrub each video frame by frame (mpv `.` / `,`) and write `labels.json` in the compact `ir.Template` form, with the vocabulary in `docs/model-prompt.md`. Include tiles, masks, match cuts, reverse and tilt on reels that show them.
- Done when: every reel has a `labels.json` that loads through `ir.expand`; no draft files are committed.
- Complexity: L (human time).

### G2. First model run (TODO GOLD-2, P0)
- [ ] After E1 and T0: score the first checkpoint on the gold reels; first line into `gold/history.jsonl`.
- [ ] Write `gold/targets.json` from that run (per-track F1). A later checkpoint that drops a track by more than 0.05 fails the check.
- Done when: history line exists, targets file exists.

### E1. Model evaluator
- [ ] `tools/score_model.py`: take a `Template` JSON per gold reel and the gold `labels.json`, and score per track: cuts (F1 at an exact frame and within 2 frames), transitions (type and window), text (exact words, start/end frames, animation id), effects (type and window), speed, camera, layout. Output one table and append to `gold/history.jsonl`.
- Done when: scoring the gold labels against themselves gives F1 1.0 on every track, and a copy with one cut moved 3 frames scores below 1.0 on cuts only (tested).

### F1. Frame gate
Read first: `app/ingest.py`, `app/clients/ff.py`.
- [ ] `app/gate.py: gate(proxy, threshold=12) -> Gated(kept: list[int], gaps: list[(start, end)], n_frames)`.
- [ ] Normalise to 30 fps, 544 x 960. Keep a frame if it differs from the previous frame or the last kept frame by more than `THRESHOLD`; always keep both sides of a change; keep at least one per `MAX_GAP_FRAMES = 15`. Absolute frame numbers go in the prompt as `f=<n>` text lines (`docs/model-prompt.md`); a corner stamp is only added if Qwen turns out to need it.
- [ ] Per-region variant: 4 x 4 grid, trigger if any cell exceeds the threshold, so a caption popping in is kept.
- [ ] Gap notes: "frames a to b unchanged, same as frame a".
- Done when: on the gold reels at 30 s or less, kept share near 40% and zero labelled cuts, flashes, transition windows or text start/end frames lost (the artifact only proved cuts and flashes; the other three are the new test); sweep 4, 8, 12 recorded in section 9.

### F2. Chunker
- [ ] `app/chunk.py`: estimate tokens per kept frame; if over `TOKEN_BUDGET` (about 240k, confirm), split at calm points (low frame-difference) with `OVERLAP_FRAMES = 30`.
- [ ] Chunk size for small models: about 16 to 24k tokens (2B on a 16 GB T4, about 30 to 45 kept frames); about 64 to 96k for the 4B on a 40 GB A100. Confirm by stepping down until it fits.
- Done when: chunks cover every kept frame, overlaps are exactly 1 s, and token estimates are within 10% of the tokenizer's real count on 5 reels.

### F3. Join
- [ ] `app/join.py`: merge chunk templates by absolute frame; dedupe the overlap (keep the version whose slot or event sits furthest from a chunk edge; edge flags set by the model); check slots tile `0..n`; on failure, report which seam and re-run that chunk once.
- [ ] Tests: synthetic chunked outputs with cuts, transitions and texts straddling a seam.
- Done when: seam tests pass and a reel run as 3 chunks joins to the same template as the same reel in one chunk on a stubbed model.

### D1. Synthetic data generator
Read first: `backend/tools/filmcraft_bridge.py`, `docs/model-prompt.md`.
- [ ] First check that `filmcraft-cli --project p.fcproj export out.mp4` renders a bridge-written project headlessly (PRD open item 9) and which template fields the bridge can write (C1 table). Fields it cannot write stay out of the sampler.
- [ ] Random template sampler over the closed vocabularies (cuts, transitions, speed, effects, text, camera, layout, overlays), written as a FilmCraft project over stock footage and rendered with `filmcraft-cli export`; label = the template used. Ground truth is exact by construction.
- [ ] Stock footage source with a licence that allows training (undecided; see `docs/Security.md` 4.2). Use plain generated footage (FFmpeg `testsrc2`) until decided.
- [ ] Output records `{reel_id, source: synthetic, frames, gap_notes, label}` under `training/`.
- Done when: 100 reels generate with no tiling error and labels reload through `ir.Template`; 800 for the trial (all synthetic at stage 0).

### D2. Real-reel labels (parallel, human + readers)
Read first: `backend/tools/app_readers.py`, `filmcraft_bridge.py`, `data/mixkit/STATUS.md`.
- [ ] Premiere Pro `.prproj` reader: ready. Alight Motion, VN, KineMaster: test on one real project each. CapCut: own edits only. InShot: skipped.
- [ ] Contributor process: paid about ₹200 to ₹500 per reel, signed IP assignment, per-reel record. Needs the user's decision on label source and rights (PRD open items 1 and 2) before any paid collection.
- [ ] Reader loss counts per app go in a table so the "floor" on reader gaps is tracked (Mixkit baseline: 531 unreadable items over 49 templates).
- Done when: 20 real reels with labels read from project files, converted to `ir.Template`, written as `.fcproj` by the bridge and checked against the video by eye.

### T0. Trial: Qwen3-VL-2B on Kaggle 2x T4
- [ ] About 800 reels, synthetic only (80/20 real/synthetic starts at T1), 1 to 2 epochs, about 40 h per epoch, chunked samples of 16 to 24k tokens, QLoRA.
- [ ] Training loop, prompt format and JSON-only output constraint; evaluate each epoch with E1 on the gold reels (test set only).
- Done when: the model returns valid `ir.Template` JSON on at least 95% of gold chunks and a per-track score table exists. Gate: a clear learning curve on the gold reels before T1.
- Cost: $0.

### T1. Pilot: Qwen3-VL-4B on Colab A100
- [ ] 80% real, 20% synthetic. Chunks 64 to 96k tokens (about 125 to 190 frames, 10 to 15 s). About $200 to $300 per epoch.
- Done when: the 4B beats the 2B on the gold reels; plateau curve recorded.

### T2. Whole reel: Qwen3-VL-30B-A3B on 8x H100
- [ ] Whole-reel context (256k window) with sequence parallel; chunking only when a reel exceeds the budget. About $5k to $7k. Only if T1 plateaus.
- Done when: it beats T1 on the gold reels.

### T3. Largest: Qwen3-VL-235B-A22B on 16 to 32 H100
- [ ] About $26k to $40k. Only if T2 plateaus on a capacity ceiling (not a data ceiling: check data first).
- Done when: it beats T2.

### C1. Converter to FilmCraft / EffectCraft
Goal (2026-11-22): the converter draws every part of the template; markers are a stage, not the end state. Parts are built one at a time, each with a per-id render test (`pytest -m render`).
- [x] C1a measure: a full headless `filmcraft-cli --project p.fcproj export` works; `tools/render_check.py` writes `docs/capability.json` (2026-11-22: 76 of 76 transitions, 39 of 39 FilmCraft effects, speed, reverse, freeze and camera keys render when written natively; `ec.*` effects, 31 text presets, overlays and tiles not measured).
- [x] C1b `app/convert.py` from the bridge: loss report, rendered label, seeded colour per asset, slots-only switch (2026-11-22; 9 tests in `tests/test_convert.py`; no native writers yet, so every transition, effect and overlay is still a marker and a report row).
- [x] C1c transitions: native `Transition` per non-cut boundary with handles, window clamped to the two slots, direction / orientation / corner / colour mapped (2026-11-22; 76 of 76 ids and 33 parameter cases pass `pytest -m render` through the converter).
- [x] C1d effects (adjustment layer per effect, `strength` mapped per effect; `posterize_time` and `spin` on split slot clips), speed (split clips), reverse, freeze, camera path and shake keys, layer rotation (2026-11-22; 39 of 39 effects and 7 exact frame tests pass through the converter).
- [x] C1e collage boxes: a track per box, tile canvases squeezed onto their boxes, `continues` picks the source up, per-box transitions (2026-11-22; pixel test passes).
- [x] C1f text presets (EffectCraft clips with alpha), 3 generated `ec.*` looks, shape / frame / progress-bar overlays (2026-11-22; 31 of 31 presets, 3 of 3 generators and 3 of 3 overlays pass; 6 `ec.*` filters and sticker / emoji / logo stay in the report by decision).
Read first: `backend/tools/filmcraft_bridge.py`, `docs/model-prompt.md`.
- [ ] `app/convert.py: to_project(template) -> (.fcproj, report)`: validate against `ir.Template`; each slot becomes a solid-colour canvas; transitions, text, effects mapped where FilmCraft / EffectCraft can write them; everything else listed in the report with its reason.
- [ ] Measure per-field FilmCraft / EffectCraft capability (currently unmeasured) and record it in a table; the report must match the table.
- [ ] `.fcproj` is schema-1; FilmCraft migrates it.
- Done when: a gold reel's template opens in FilmCraft with the right slot count and lengths, and the report lists every dropped field.

### T4. Production serving
- [ ] Best checkpoint on 1x H100 per worker, about $0.05 to $0.15 per reel. Worker queue behind the project statuses (`awaiting_model` to `ready`).
- Done when: a reel uploaded in the UI produces a template via the model, passes the `ir.Template` check and the tiling check, and the UI offers the converted `.fcproj`.

## 3. Cross-cutting work

| Item | Source | When |
|---|---|---|
| Security gaps: upload limits, subprocess timeouts, secret scan | `docs/Security.md` | before any hosted use; timeouts and limits soon |
| Front end gaps: report view for converter losses, chunk progress | `docs/UI-UX-Brief.md` | with C1 and T0 |
| Extend the vocabulary only for ids that show up in real reels and that C1 shows the converter can write | `docs/model-prompt.md` | after C1 |

## 4. Order of work (recommended)

1. G1, G2 (nothing else can be judged without them).
2. E1, F1 (gate test on the 3 untested properties).
3. F2, F3, D1 in parallel.
4. T0, C1.
5. D2 once the user decides label source and rights.
6. T1 onward, each stage only when the previous plateaus.

## 5. Risks

1. **Gate loses small changes.** A caption popping in may not move a whole-frame average. Mitigation: per-region 4 x 4 test (F1). Check text start/end frames explicitly.
2. **Token estimates are guesses.** Step down until it fits; measure with the real tokenizer.
3. **Join bugs create silent tiling errors.** The tiling check is mandatory and unit-tested.
4. **Real-reel rights undecided.** Do not collect paid data until decided.
5. **Overfitting to synthetic data.** Real share is 80% from the pilot on; gold reels never train.
6. **Costs scale 100x between stages.** Gates are score-driven, never calendar-driven.
7. **FilmCraft capability unknown per field.** Converter report is the safety net; measure first.
8. **Hand-label bias.** Labels are written from the video, not from a model's draft; a model-prefilled draft would score the model against itself.

## 6. Environment facts

Windows 11, Python 3.12 in `backend/.venv`, FFmpeg 9.0.2 full build, Node 24, RTX 2050 (4 GB) for local work, FFmpeg for decode only, no Rust toolchain (`tools-bin/` holds FilmCraft and EffectCraft release binaries, SHA256-checked). Training runs off-machine (Kaggle, Colab, rented H100).

## 7. Acceptance for the whole programme

The model path ships when: a fine-tuned checkpoint meets the per-track targets in `gold/targets.json` on the gold reels; the converter produces an openable FilmCraft project with a loss report; per-reel cost is inside the stated range.

## 8. Tracking

Tick boxes here. Failed or reshaped items stay listed with a dated note.

## 9. Decisions log

- 2026-11-18: plan written from the architecture page, `mvp-plan.md` and the memory notes. Nothing in sections 2 to 7 has been run.
- 2026-11-22: C1 moves ahead of the section 4 order (D1 and every pipeline wait on the converter) and splits into C1a to C1f. C1a done: headless export works and 76 transitions, 39 FilmCraft effects, speed, reverse, freeze and camera keys all draw when written into the `.fcproj` natively (`docs/capability.json`, 120 render tests, 1.5 min at 270x480). The tests use strong params where the default does nothing (blur 0, contrast 0). Measured only on flat mattes and on FFmpeg `testsrc2`, one case per id; params, direction and window variants are not swept. The old bridge still writes markers for all of these.
- 2026-11-22: C1b done. `tools/filmcraft_bridge.py` is now a batch CLI over `app/convert.py` (it also writes `labels/report.json`). A part counts as drawn when it is in `WRITERS` and `capability.json` does not say `renders: false`, so a part with `renders: null` that has a writer (the text fades keyed in `text_effect`) counts as drawn although it is not measured; Phase 5 measures them. Slot fields (speed, reverse, freeze, camera, tiles) have no marker, only a report row. Guards added while moving the code: a text or layer with no box keys no longer raises, it goes in the report. The 4 repeating greys are gone; asset colours are seeded per template.
- 2026-11-22: C1c done. A transition whose window does not fit its two slots is clamped and reported (`transition_window`); one with no room (empty window, last slot, unknown slot) stays a marker and a report row; a template param the transition has no place for is reported (`transition_param`) and dropped from the rendered label; `match_cut` is ignored without a row. `tests/test_render_ids.py` now measures every case once, three at a time, so `pytest -m render` takes 2 minutes (it took 27 sequentially); it also fails when `docs/capability.json` is out of date. The Mixkit templates carry no transitions, so the batch shows no change; only the render tests exercise the native path. Looks are not checked against the named effect.
- 2026-11-22: C1d done. Measured semantics: FilmCraft `speed` and `source_in` are in source frames, `reverse` plays `[source_in, source_in + length x speed)` backwards, `frame_hold` is an absolute source frame, `time_remap` speed keys are ignored headlessly (so piecewise speed is split clips), an adjustment layer applies only inside its clip and only to instantaneous effects (`posterize_time` and `spin` draw nothing there, so they sit on the slot clips). A freeze does not advance the source cursor; a reversed slot keeps the speed and freeze schedule in timeline time over the mirrored source span. `strength` 0..1 moves the primary parameter(s) of `EFFECT_PRIMARY` between a neutral end and the visible value measured in Phase 0; `brush_strokes` and the flips have no neutral end and ignore it. Camera and shake keys are written in timeline frames; a slot with both a speed change and a camera path is not measured. `to_project` gained `fill` (one moving clip under every slot, for training data; per-asset colour stripes are left to D1). `render_check` now measures with the converter's capability table switched off so a case never depends on an earlier run. `pytest -m render`: 197 cases, about 8 minutes.
- 2026-11-22: C1e done. A slot is drawn as a collage only when its boxes are usable (layout not single, boxes inside the frame, tiles one per box); otherwise it is drawn as one shot and reported as `tiles`, and the rendered label goes back to a single layout. A collage slot has nothing on V1 (the frame outside the boxes is black); box j is track `Box j`, so a higher box covers a lower one. A tile's canvas is the full-frame canvas with `uniform_scale` off, `scale` = box height and `scale_width` = box width, both in percent (measured: matches the box rectangle). A `continues` tile reuses the canvas and its source cursor (it is several clips, not one longer clip). Not drawn, and reported: camera or shake inside a box (needs a crop), motion set on the slot of a collage instead of its tiles, `blur_fill` background blur (the label says layout `other`, boxes kept), and a transition between a single shot and a collage (the label says cut). Canvas colours squeezed onto a box are right for colour canvases; real footage would need a cover crop. `app_readers` do not produce collage slots yet.
- 2026-11-22: C1f done. The EffectCraft helper is `app/ec.py` (not `tools/ec_render.py` as planned: the converter in `app/` calls it). Measured: `effectcraft-cli run --empty --save-as p.ecproj comp.new layer.newText layer.applyTextPreset|anim.applyBuiltinPreset ...` builds a project headlessly, `render --format prores --prores 4444 --channels rgba` exports it with alpha in under a second, and FilmCraft composites that file over the slots (the slot colour shows around the text; `has_alpha` in the media info makes no difference). Decisions: text presets other than the keyed fades go through EffectCraft and run for their own length (`anim_in_frames` is not honoured: the report row is `text_preset_timing`, the label takes the real length; `jitter` loops for the whole event); text that also moves along a path keeps FilmCraft's text and reports the preset. `ec.*` generators (lens flare, light sweep, add grain) are light on black and are screened over the shots with strength as opacity; the six `ec.*` filters need the shot under them, which for a user's footage no baked clip can read, so they stay in the report permanently (decision, not a gap to close). Overlays: shape, frame and progress bar are FilmCraft shape layers; sticker, emoji and logo have no licensed picture and stay in the report. The measures for lossless EffectCraft output and thin overlays use a change threshold of 0.5 instead of 2.0 (`THIN`): the compared renders are identical outside the change. Without `tools-bin/effectcraft` or the preset files, `to_project(..., effectcraft=dir)` reports these parts as `needs EffectCraft`. `pytest -m render`: 238 cases, about 5 minutes. Remaining outside this list: readers that fill in collage slots, a cover crop for real footage in boxes, camera inside a box, shot-to-collage transitions, `blur_fill`.
- 2026-11-18: the old pipeline (detectors, video-AI prompting, fusion, extraction, FFmpeg/HyperFrames renderer, chat and matching) was removed; FFmpeg stays for decode only. The promotion rule "beat Pegasus prompting" was dropped with it: the model ships on per-track gold targets set from its own first run (G2). Synthetic reels render through `filmcraft-cli` (D1). The model vocabulary is FilmCraft / EffectCraft ids (`docs/model-prompt.md`).
