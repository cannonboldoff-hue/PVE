# T0b: rebuild the training data to look like real reels, then continue Melies from checkpoint-350

Written 2026-11-30 for implementation by a Sonnet session. Read this whole file before editing anything. Every number marked "measured" was measured on 2026-11-30; every other number is an estimate to confirm.

## 0. Why this plan exists

The first gold run (checkpoint-350, about 20% of the T0 epoch) scored **macro F1 0.048** on the 13 gold reels (106 chunks). Cuts within 2 frames scored 0.297; every other track scored 0. The model writes valid JSON (103 of 106 gold chunks), so it has learned the format. It scores low because the synthetic training reels do not look like real reels, and because the gold targets hold things the model was never shown.

### 0.1 Measured gap: per 2 s chunk, 3,000 train chunks against the 106 gold chunks

| Track | Train | Gold | Model predicted |
|---|---|---|---|
| cuts | 0.67 | 2.14 | 0.78 |
| transitions (not hard cuts) | 0.50 | 0.52 | — |
| effects | 0 | 0.32 | 0 |
| texts | 0.84 | 1.75 | — |
| text animations | 0.16 | 0 | — |
| camera moves (not static) | 0.19 | 1.02 | — |
| layouts (not single) | 0.16 | 0.89 | — |
| speed changes | 0.11 | 0.08 | — |

### 0.2 Measured shape of the 13 gold reels (whole reels, `convert.rendered_label`)

- **Reel length:** 152 to 826 frames, median 342 (about 11 s). Every training reel is exactly 900 frames.
- **Slots (shots) a reel:** 1 to 44, median 13.
- **Slot length:** median 15 frames, mean 26, range 1 to 235. Training slots are 75 to 90 frames each (`synth_reels.LENGTHS`). This gap is the main reason for the low cut score.
- **Transitions:**
  - 148 of 199 boundaries are hard cuts (74%).
  - The others are `dip_to_black` 20, `glow` 14, `zoom_blur` 13, `radial_blur` 2, and `push`, `dip_to_white`, `whip` 1 each.
  - Window: median 8 frames, range 4 to 24.
  - Training deals every vocabulary transition evenly, with an 18-frame window.
- **Layout:**
  - `single` 157 of 213 slots, `blur_fill` 54 (25%), `collage` 1, `pip` 1.
  - Training puts exactly one collage-type slot in each reel.
- **Camera:**
  - 91 of 213 slots have a `camera_path`.
  - Labels: `static` 135, `other` 42, `zoom_in` 13, `zoom_out` 13, `tilt_up` 4, `tilt_down` 4, `pan_left` 1, `pan_right` 1.
- **Texts:**
  - 0 to 27 a reel, median 3.
  - Short: median 5 characters.
  - On screen for a median 43 frames.
  - All 83 have no `anim_in`.
  - Training texts always carry EffectCraft presets.
- **Overlays:**
  - 0 to 35 a reel, median 2; all 101 are floating pictures (`kind: other` with VN media in `raw`).
  - 33 of them are masked.
  - 47 of them move (2 to 5 keys).
  - On screen for a median 40 frames.
  - Training has no floating pictures at all.
- **Effects:**
  - 14 in all: `gaussian_blur`, `horizontal_flip`, `vertical_flip`, `proc_amp` and `rgb_split` 2 each; `black_white`, `brightness_contrast`, `vignette` and `light_leaks` 1 each.
  - Length is bimodal: median 6 frames, mean 77, up to 334.
  - Training has none (`synth_local.EFFECTS = False`), and the SYSTEM prompt says "NO EFFECTS".

### 0.3 Gold targets the model cannot write (measured)

- **Size:** gold chunk targets are median 4,861 characters, p95 13,406, max 19,565. Training targets are median 504 and max 1,275.
- **Raw VN data:** most of the gold bulk is `raw` dictionaries copied from VN, such as transforms, mask structs, `src_out_us`, crops and background blur. No model can see that data in frames.
- **With `raw`, `conf` and `source` stripped:** gold targets are still median 1,774, p95 4,433 and max 8,214 characters. That is 3.5 times the training median, and the longest is over `MAX_NEW_TOKENS = 2048`. Real reels are simply denser.

### 0.4 Known faults from the render logbook artifact

The artifact is https://claude.ai/artifact/YRWf6Z58ZzxmWCHuAGCCSK ("Making our render look like the real reel").

1. **Floating pictures vanish.** The converter draws them only from VN data in `raw`, so a template the model writes loses all of them (181 drawn from gold, 0 from model-style templates).
2. **Training never shows floating pictures or masked overlays.**
3. **Effects are switched off in the prompt and the data.** The gold templates hold 143 effects.
4. **Camera moves in the synthetic reels are mistimed.** Every synthetic reel was rendered before the 2026-11-29 converter fix: FilmCraft times clip keyframes from the start of the footage, and the old converter timed them from the start of the clip. A moving shot that starts partway into its footage, or plays at speed ≠ 1, has its rendered camera out of step with its label. That was estimated at 60 of 72 moving shots on 24 local reels.
5. **Masks are too detailed to learn.** A mask can have up to 24 polygon points. The logbook's fix is shape + centre + size.

The logbook's fix order is:
1. simple floating-picture fields;
2. simple masks;
3. teach the generator;
4. render again;
5. train;
6. the user checks the labels.

This plan follows that order and adds the scorer, prompt, packing and notebook steps.

## 1. Rules (from `CLAUDE.md`, restated because they bind this work)

- **Gold is the test set only.** Never put a gold reel, frame, template, word or file into training data.
  - This plan uses **aggregate rates** from gold (section 0.2) to set generator priors. That is a mild leak, accepted by the user on 2026-11-30, with these limits:
    - draw wide random ranges around each rate;
    - never copy a gold template, text string, colour list or timing;
    - adjust the generator against gold scores at most once per training stage.
  - Record this in the decisions log.
- **One template schema:** `app/ir.py`.
  - New fields are optional with defaults, so older templates still load.
  - Model output goes through `ir.expand`.
- **Thresholds are named constants** at the top of their module, each with a one-line comment on the trade-off.
- **Every new module gets a test with exact ground truth.**
- **Run the suite before and after each phase:** `cd backend && .venv\Scripts\python -m pytest -q`. It shows 348 passed on 2026-11-30.
- **Do not commit or push** unless the user asks.
- **Do not touch** `filmcraft/`, `effectcraft/` or `tools-bin/`.
- **Kaggle:**
  - every dataset is **private**;
  - upload only data cleared in `docs/Security.md` 4.2;
  - no secrets in notebooks;
  - no user name or email in requests.
- **Record decisions:** add one dated line to section 9 of `docs/Implementation-Plan.md` per finished phase, and tick this file's checkboxes.
- **Never state an estimate as measured.**
- **Subagents** use the model one tier below the main agent (`CLAUDE.md` rule 5).

## 2. Decisions taken with the user (2026-11-30)

Confirm any you are unsure of with the user before the phase that depends on it.

| # | Decision | Default in this plan |
|---|---|---|
| U1 | Effects come back into the data and the prompt | Yes, but only the realistic set in section C1 (the gold set plus common reel effects), not all 302 ids |
| U2 | Floating pictures and simple masks become first-class template fields (logbook steps 1 and 2) | Yes (phase A) |
| U3 | Warm start from checkpoint-350 instead of training from scratch | Yes: load its LoRA adapter, start a fresh optimiser and schedule |
| U4 | The 900 old synthetic reels | Not used: unrealistic pacing and mistimed camera labels |
| U5 | New reels to render | 600 (the user, 2026-11-30; was 800). About 4,300 chunks (estimate) |
| U6 | Gold rates used as generator priors | Yes, with the limits in section 1 |

## 3. Phases

Run the phases in order. A phase is done when its "Done when" line is shown true.

---

### Phase A. Template fields the model can write (IR, VN reader, converter)

**Read first:**
- `backend/app/ir.py`;
- `backend/app/convert.py`: `media_overlays`, `rendered_label`, and the mask drawing;
- `backend/tools/app_readers.py`: the VN reader;
- the 2026-11-29 and 2026-11-30 decisions-log lines in `docs/Implementation-Plan.md`.

- [x] **A1. Floating picture.**
  - Add `"picture"` to `OverlayKind`. An overlay of kind `picture` is a user shot shown in a box above the slots.
  - New optional fields on `Overlay`:
    - `media: Literal["photo", "video"] = "photo"`;
    - `fill: int = -1`, the index into the fill pool; -1 means the converter picks the next one, like a slot.
  - Its box path is the existing `keys`, its masks are the existing `masks`, and its blend is `blend`.
  - `convert.py` draws a `picture` overlay from these fields alone, with no `raw`:
    - one clip from the fill pool, placed and keyed along `keys`;
    - masked by `masks`;
    - fill order the same as for slots, so `export.export(..., fill=...)` works unchanged.
  - Keep the current raw-based path for VN extras (colour cards, locked art) that are not user shots.
- [x] **A2. VN reader writes floating pictures as `picture`.** Change `app_readers` so every VN floating photo or video layer that the user would replace becomes `kind: picture` with `keys`, `masks`, `media`. Keep the VN data in `kind.raw`, per the `F.raw` rule. Colour cards and locked art stay `other`.
- [x] **A3. Simple masks.** Add a parametric mask to `ir.Mask`, optional, defaults unchanged:
  - `shape` gains `"circle"`, `"rounded_rect"`, `"band"` and `"linear"`;
  - `center: tuple[float, float] | None`, `size: tuple[float, float] | None`, `rotation: float = 0.0` and `radius: float = 0.0` (corner, a share of the short side);
  - `keys` for a moving parametric mask: `list[tuple[int, center, size, rotation]]`, the same count of fields each.
  - The converter turns a parametric mask into the polygon it already draws (reuse the existing polygon and `Mask.keys` drawing; write one converter function, `mask_polygon(m, frame)`).
  - The VN reader writes the parametric form for codes 1 linear, 3 band, 5 circle, 7 rectangle (even codes inverted; draft codes 1 to 4 with `isForward`), as decoded on 2026-11-30. A shape the codes do not cover stays a polygon.
- [x] **A4. Rebuild the gold templates** with the changed reader. This is the existing gold rebuild path; see `tools/vn_gold.py` and `tools/render_gold.py`. Back up `gold/` first, as on 2026-11-29.
  - Re-render 3 gold reels: 3bbc, ac3a and wedding.
  - Compare them with `tools/compare_render.py` against their renders from before A1. The picture difference must not get worse.
- **Tests (exact ground truth):**
  - `test_ir`: a `picture` overlay and a parametric mask round-trip through `ir.compact` / `ir.expand`. An old template file without the new fields still loads.
  - `test_convert`: a hand-built template with one `picture` overlay (2 keys, a circle mask) gives a project whose overlay clip has those keys, and a mask polygon whose centre and size match within 0.001.
  - `test_app_readers`: one VN fixture page with a floating photo gives `kind: picture` with the right box.
- **Done when:**
  - the suite is green;
  - a gold template with every `raw` removed still renders its floating pictures (count them: about 181 across the gold set, as the logbook measured from gold);
  - the 3 re-rendered gold reels are no worse in `compare_render`.

---

### Phase B. Model-form targets, scorer and gold pack

**Read first:**
- `backend/tools/t0_prep.py`;
- `backend/tools/t0_gold.py`;
- `backend/tools/score_model.py`;
- `backend/tests/test_score_model.py`.

- [x] **B1. One function makes a model target from a template.**
  - Add `target_json(t: ir.Template) -> str` in `tools/t0_prep.py`. It returns `json.dumps(ir.compact(t))` with every `raw`, `conf` and `source` removed:
    - a labelled value becomes its bare value;
    - `other` stays `{"v": "other"}`.
  - Use it in `t0_prep.prep_reel` and `t0_gold.prep_reel`.
  - The template files on disk keep `raw`; only the training and eval target is the projection. Say so in the docstring, because `CLAUDE.md` says a label never travels without its raw value.
  - **Test:** a template whose fields carry `raw`, `conf` and `source` gives a target with none of them, which `ir.expand` reads back to equal labels.
- [x] **B2. Scorer: new tracks, old tracks unchanged.** The 0.048 baseline must stay comparable, so do not change how the existing tracks count. Add these to `score_model._tracks` and `add_counts`:
  - `overlay`: `(kind, start, end)` for every overlay, matched like transitions.
  - `text_norm`: `(text.strip().casefold(), start, end)`, so case and spacing differences do not fail a text.
  - `<track>_label` for `transition`, `effect`, `camera`, `layout` and `overlay`: the label alone, counted per chunk as a multiset (right label, any timing).
    - Implement it as `_match` over label lists with `==`.
    - Purpose: tell wrong labels apart from wrong timing.
  - Keep `macro_f1` over the original 8 tracks, so the baseline stays comparable. Add `macro_f1_all` over every track.
  - **Tests:**
    - identity scores 1.0 on every new track;
    - a transition moved 5 frames misses `transition` but hits `transition_label`;
    - `"Agar "` against `"agar"` hits `text_norm` and misses `text`.
- [x] **B3. Rebuild and re-upload the gold pack.**
  - Run `tools.t0_gold --out ..\training\gold_pack_v2`. Targets now come from `target_json` and the phase A gold templates.
  - Measure the target sizes in tokens with the Qwen3-VL-2B tokenizer (p50, p95, max), and write them in the decisions log.
  - Upload a new version of the existing private dataset: `kaggle datasets version -p . --dir-mode zip -m "model-form targets"` from inside the folder.
- [x] **B4. Re-score the baseline with the new scorer.**
  - **Ask the user first:** this downloads a file. `gold_preds.jsonl` is under 1 MB, from `kaggle kernels output kirannandi123/t0-kaggle`. Put it into a new empty folder, `training/kaggle_out_350/`.
  - Re-score it locally against the gold_pack_v2 targets:
    - join on `(reel_id, S)`;
    - the chunk plan is unchanged if `chunk.budget()` is unchanged, so check that first; if the plan changed, say so and skip the re-score.
  - Append the report to `gold/history.jsonl` (`score_model --out`).
  - This gives the baseline on every new track.
- **Done when:**
  - the suite is green;
  - pve-gold has a new ready version;
  - `gold/history.jsonl` holds the 350 baseline with the new tracks.

---

### Phase C. A realistic reel generator

**Read first:**
- `backend/tools/synth_reels.py`: `build` is a coverage dealer, not a realistic sampler; keep it unchanged;
- `backend/tools/synth_local.py`;
- `backend/tools/synth_vocab.py`;
- `backend/app/export.py`.

- [x] **C1. `tools/synth_real.py`: `build_real(r: int, fills: list[Path]) -> ir.Template`.**
  - It samples one reel from the priors below with `random.Random(r)`, so the same `r` always gives the same reel.
  - Reuse `synth_reels` helpers: `box`, `move`, `transition_params`, `jitter`, `is_photo`, `normalise`.
  - Every prior is a named constant at the top, with its trade-off comment. The numbers are deliberately wider than gold.

  | Item | Prior |
  |---|---|
  | Reel length | 150 to 900 frames, log-uniform (median about 370) |
  | Pacing | 70% of reels "fast": slot lengths log-normal, median 15 frames, clipped to 3 to 120. 30% "calm": median 45, clipped to 10 to 240 |
  | Transitions | 75% hard cuts. The other 25% are weighted: `dip_to_black` 0.3, `glow` 0.2, `zoom_blur` 0.2, `radial_blur` 0.05, `dip_to_white` 0.05, `push` 0.05, `whip` 0.05, and 0.1 spread over the rest of the converter's transitions. Window 4 to 24 frames, median 8 |
  | Layout | `blur_fill` on 25% of slots (more likely on photos); `collage`, `pip`, `split_h`, `split_v` together 3%; the rest `single` |
  | Camera | 40% of slots move. Of those: `zoom_in` 30%, `zoom_out` 30%, `other` (a keyed `camera_path`: slow push, drift, punch-in) 30%, `tilt_*` / `pan_*` 10% |
  | Speed | 3% of slots: one speed change or reverse |
  | Texts | Per reel 0 to 30, geometric, median 3. 20% of reels are "word captions": one short text per 6 to 20 frames over a stretch. Words come from a new generic word list (not from gold), 1 to 3 words. Duration median 40 frames. Style from a small set: Inter / sans, yellow / white / black fills, size 0.035 to 0.07. `anim_in` none on 85%, an EffectCraft preset on 15% |
  | Floating pictures (A1) | In 50% of reels: 1 to 35, geometric, median 2. Duration median 40 frames. 35% masked with a parametric mask (circle 40%, rounded_rect 40%, band / linear 20%). 45% move with 2 to 5 keys |
  | Effects (U1) | In 40% of reels. Ids: `black_white`, `proc_amp`, `vignette`, `gaussian_blur`, `brightness_contrast`, `horizontal_flip`, `vertical_flip`, `rgb_split`, `light_leaks`, plus 0.1 weight spread over the rest of the converter's effect catalogue. Length bimodal: 50% flashes of 1 to 10 frames, 50% long, 60 to 330 frames. At most 3 at once |
  | Photos | 30% of fills are stills (as `N_PHOTO_SLOTS` now) |

  - Media comes from the existing OpenVid fill pool in `data/synth_d1/media` (the same accepted-risk licence as T0).
  - **Tests:**
    - `test_synth_real`: the same `r` gives the same template;
    - 200 built reels all pass `ir.expand` and tile their slots;
    - the sampled rates over 200 reels fall inside the prior's range (for example, the share of hard cuts is between 0.70 and 0.80);
    - every reel ends at its own `n_frames`, and no item starts at or after `n_frames`.
- [x] **C2. `tools/data_stats.py <samples.jsonl> [--n 3000]`.**
  - It prints the per-chunk item rates and label counts of section 0.1 for any samples file.
  - It is the script used to measure section 0.1. Its logic: `score_model._tracks` over `ir.expand(json.loads(target))`, averaged per chunk.
  - **Test:** on a two-row hand-built samples file, the rates are exact.
- [x] **C3. Render with `synth_local`, real mode.**
  - Add `--mode real` to `tools/synth_local.py`:
    - `build_reel` calls `synth_real.build_real`;
    - output goes to `data/synth_d2` (a new folder; do not touch `data/synth_d1`);
    - `EFFECTS` is true for this mode only.
  - The frame check in `render_reel` must use `t.n_frames`, not `sr.N`, because reels are no longer all 900 frames.
  - Smoke test 5 reels first and time them. Then render 800 (U5). The 2026-11-28 measurement was about 28 s a 900-frame reel with four jobs, so expect about 4 to 6 h for shorter reels (an estimate).
  - The renders use today's converter, so the camera-timing fault (section 0.4 item 4) is gone. Prove it in C4.
- [x] **C4. Label check (logbook step 6).**
  - Run `tools/compare_render.py` on 10 rendered reels, against their own templates rendered a second time. Its frame difference must be near 0, which shows the render is deterministic.
  - Make a contact sheet of 10 reels (frames at each cut, with the label beside it) for the user to review by eye.
  - **Stop and ask the user to look** before phase E.
- **Done when:**
  - 800 reels are rendered with no failure rate above 2%;
  - `data_stats` on the new samples (after E1) shows every rate in section 0.1 within ±30% of the prior's target;
  - the user has approved the contact sheet.

---

### Phase D. SYSTEM prompt

**Read first:** `docs/model-prompt.md` and `backend/app/chunk.py`.

- [x] **D1. Edit the SYSTEM prompt.**
  - Replace the line "NO EFFECTS: leave out grades, filters, blurs, glows, glitches and keys." with: "Effects (grades, filters, blurs, flips, glows) go in "effects" with their frames."
  - Add nothing else; the targets teach the rest.
  - Measure the new SYSTEM's tokens with the Qwen3-VL-2B tokenizer.
  - Set `chunk.SYSTEM_TOKENS` to the measured value. Change `CHUNK_TOKENS` by the same difference, so `budget()` is unchanged and the gold chunk plan from B3 stays valid. Write both in one line in the decisions log.
- [x] **D2. Raise the answer room.**
  - Real-like targets are longer (section 0.3, max about 8,200 characters before tokenising).
  - From B3's token measurement, set:
    - `chunk.TARGET_RESERVE` to the gold p99 plus a 20% margin;
    - the notebook's `MAX_NEW_TOKENS` to the gold max plus a 20% margin.
  - If `TARGET_RESERVE` changes, `budget()` changes. Then rebuild the gold pack (B3) with the new budget so training and eval chunk the same way, and skip B4's join.
  - Update `docs/model-prompt.md` (SYSTEM block and Notes) and `training/.../system.txt`.
- **Tests:**
  - `test_chunk`: the budget equals the constants.
  - `test_t0_notebook`: the notebook's SYSTEM equals `docs/model-prompt.md`'s (the existing check).
- **Done when:** the suite is green and the decisions-log line states the measured tokens.

---

### Phase E. Build and upload the datasets

**Read first:**
- `backend/tools/t0_prep.py`;
- `backend/tools/t0_pack.py`;
- the 2026-11-28 decisions-log line on I/O priority, because zipping is slow at low priority.

- [x] **E1. Build the samples.**
  - `t0_prep --shards <data/synth_d2 shards> --out ..\training\t0b`, with the same gate threshold (2), split rule (`split_of`, 1 in 20 val) and JPEG quality.
  - Report chunks, frames and size.
  - Run `data_stats` on it (C2) and paste the table into the decisions log next to section 0.1.
- [x] **E2. Two new private Kaggle datasets.**
  - Use `t0_pack`, with the same two-dataset pattern as T0:
    - `pve-t0b`: frames;
    - `pve-t0b-chunks`: `samples.jsonl`, `system.txt`, `stats.json`, `code/`.
  - Size estimate: about 15 to 20 GB of frames for 800 shorter reels (T0 was about 39 MB a 900-frame reel). Check the account's Kaggle private-storage quota first.
  - Run the upload at normal CPU and I/O priority.
  - Wait until both show `ready` in `kaggle datasets list --mine` (`datasets status` returns 403 with this CLI).
- **Done when:** both datasets are ready, and a `kaggle datasets files` listing shows every frames part.

---

### Phase F. Notebook: warm start from checkpoint-350 on the new data

**Read first:**
- `T0-Kaggle.ipynb`: cells 1 to 4 and section 8; the `t0.py` cell holds `run_key`, `resume_problems`, `train`, `load_model`;
- `backend/tests/test_t0_notebook.py`.

Edit the notebook with a script that keeps its JSON layout byte-identical except for your edits (CRLF, `indent=1`, `ensure_ascii=True`). See how the 2026-11-30 edits were done: they asserted the layout round-trip before writing.

- [x] **F1. A warm-start setting.** Add `INIT_FROM = True` to section 1, next to `TRAIN` and `RESUME`, with this comment: "True for the first T0b session: start a new run from the LoRA weights of an attached older checkpoint".
- [x] **F2. Section 3 tells an init checkpoint from a resume checkpoint by its `pve_run.json`.**
  - Compute the new run's key (it needs the plan, so do the split after `prep`).
  - An attached checkpoint whose key differs goes to `WORK/init/` and never to `CKPT`.
  - A checkpoint whose key matches goes to `CKPT`, as now.
  - `RESUME = True` with only an init checkpoint attached fails with a clear message.
- [x] **F3. `train()`.**
  - If `CKPT` has no checkpoint and `WORK/init` holds one:
    - load the base model with `load_model(..., train=False)`, then `PeftModel.from_pretrained(base, init, is_trainable=True)` instead of `get_peft_model`;
    - keep the same gradient-checkpointing and dtype setup `load_model` applies for training.
  - Assert the init adapter's LoRA r, alpha, dropout and target modules equal the notebook's.
  - Optimizer, scheduler and step count start fresh.
  - `pve_run.json` gains `init_from` (the source checkpoint's path and its `pve_run.json` key) and `data` (the sha256 of `samples.jsonl`, first 12 characters).
  - `run_key` gains `data`, so a later resume can never mix datasets.
  - **Test:** in `test_t0_notebook`, `resume_problems` refuses a checkpoint whose `data` differs.
- [x] **F4. Datasets and settings.**
  - Point the notebook's dataset lookup at `pve-t0b` and `pve-t0b-chunks`.
  - Detach `pve-t0` / `pve-t0-chunks` in the instructions, and fail if both chunk datasets are attached (`chunks_samples` already expects one).
  - Set `TRAIN_REELS` to at least the new train reel count.
  - Keep LR 1e-4, warmup 3% and `GRAD_ACCUM` 4 unless the user says otherwise.
  - `MAX_NEW_TOKENS` comes from D2.
- [x] **F5. Gold eval each session.**
  - Section 8 (both GPUs, `evalgold K N` + `goldscore`, added 2026-11-30) runs at the end of every session with `GOLD = True`.
  - Its estimate is about 50 min on two T4s at 55 s a chunk. With longer answers (D2) it will be slower, so time the first one.
  - Lower `STOP_AFTER_H` so training, synthetic eval and gold eval fit in 12 h:
    - measure setup + eval in session 1;
    - set `STOP_AFTER_H = 12 - setup - eval - 0.3`.
- [x] **F6. Instructions cell at the top**, step by step:
  - session 1: attach the checkpoint-350 output + `pve-t0b` + `pve-t0b-chunks` + `pve-gold`, with `TRAIN = True`, `RESUME = False`, `INIT_FROM = True`;
  - sessions 2 and later: attach the previous T0b session's output instead of checkpoint-350, with `RESUME = True`, `INIT_FROM = False`.
- **Done when:**
  - the suite is green, including the new `test_t0_notebook` cases;
  - every code cell parses;
  - the `t0.py` cell's functions `run_key`, `resume_problems` and the section 3 split logic are exercised by tests without torch.

---

### Phase G. Train and measure (the user runs Kaggle; Sonnet reads the logs)

- [ ] **G1. Session 1.**
  - Before training, check in the log:
    - "earlier checkpoint" names checkpoint-350 as **init**, not resume;
    - the cell 5 memory check passes on the longest new sample (answers are longer, so this matters);
    - the time per update is printed.
  - At the end, the gold report is printed. Append it to `gold/history.jsonl` together with the step count.
- [ ] **G2. Compare with the 350 baseline (B4) per track**, in a short table in the decisions log.
- [ ] **G3. Continue while gold improves.**
  - Stop when two gold evals in a row change `macro_f1_all` by less than 0.01 (the project's plateau rule).
  - Do not re-tune the generator against gold more than once in this stage (section 1).
- **Expected results (estimates, not targets):**
  - `cut@2` above 0.5;
  - `transition_label` and `layout_label` above 0.3;
  - unusable JSON at most 3%.
  - The real targets come from this stage's own first gold run, per the G2 rule in `docs/Implementation-Plan.md`.

## 4. Budget and timing (estimates)

| Step | Time |
|---|---|
| Phase A (IR, reader, converter, gold rebuild) | 1 to 2 Claude sessions + about 1 h of gold renders |
| Phase B | half a session; the pack upload is about 10 min |
| Phase C | 1 session + 4 to 6 h render on the laptop (overnight) |
| Phases D and E | half a session + 2 to 3 h upload |
| Phase F | half a session |
| Training | About 115 updates (920 chunks) an 11 h session at the measured 345 s an update; 800 reels at about 8 chunks each is about 6,500 chunks, about 7 sessions for one epoch. Kaggle gives 30 GPU hours a week an account |

Chunks are shuffled, so a partial epoch still sees every kind of reel. Stop at the plateau, not at the epoch end.

## 5. Risks

- **Overfitting the generator to 13 reels.** Mitigated by wide priors and the once-per-stage rule. The cleaner fix is more real reels outside gold (D2 in `docs/Implementation-Plan.md`).
- **Longer answers mean slower decoding and more memory.** If cell 5 runs out of memory, lower `MAX_LEN` or `CHUNK_TOKENS` and rebuild (the gold pack too).
- **Warm start carries old habits** (about 0.8 cuts a chunk). Fresh data should overwrite them within one session. If session 1's gold cut rate is still near 0.8 predicted cuts a chunk, consider a fresh start (`INIT_FROM = False`).
- **The A2 reader change alters gold.** Gold labels change, so the 350 baseline must be re-scored on the new gold (B4) before comparing.
- **Kaggle storage quota** for a new 15 to 20 GB frames dataset. Check before E2. If it is short, delete `pve-t0` (38 GB) only with the user's yes.
- **The render can stall when started from a scheduled task** (low I/O priority; see the 2026-11-28 log lines). Start it as a background job at normal priority.

## 6. Files this plan touches

- `backend/app/ir.py`: A1, A3.
- `backend/app/convert.py`: A1, A3.
- `backend/tools/app_readers.py`: A2, A3.
- `backend/tools/t0_prep.py`: B1.
- `backend/tools/t0_gold.py`: B1.
- `backend/tools/score_model.py`: B2.
- `backend/tools/synth_real.py` (new): C1.
- `backend/tools/data_stats.py` (new): C2.
- `backend/tools/synth_local.py`: C3.
- `backend/app/chunk.py`: D1, D2.
- `docs/model-prompt.md`: D1.
- `T0-Kaggle.ipynb`: D2, F.
- Tests:
  - `test_ir`, `test_convert`, `test_app_readers`, `test_score_model`, `test_chunk`, `test_t0_notebook` (extended);
  - `test_synth_real`, `test_data_stats` (new).
- `docs/Implementation-Plan.md`: one decisions-log line per phase, and a T0b entry under T0.
