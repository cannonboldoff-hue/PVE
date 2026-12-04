# T0c: teach the edits the model cannot see well, with before / after pair clips, then continue Melies from checkpoint-425

Written 2026-12-03. Status: generator, mixer and packer built and tested; batch 1 rendering (section 3A). All counts, hours and score targets below are estimates unless a line says "measured". Section 3A supersedes the counts in sections 3.1 to 3.3.

## 0. Why this plan exists

T0b (realistic reels) lifted the gold score from 0.052 to about 0.30, then stopped. Loss is flat at about 0.22 and the gold score moved 0.285, 0.309, 0.299 over sessions 2 to 4 (noise on 106 chunks is about ±0.02). The tracks that stay low are the ones that are hard to read from a busy reel:

| Track | F1 after T0b session 4 | Measured misses |
|---|---|---|
| effect | 0.128 | 68 false, 27 missed |
| overlay | 0.187 | 184 of 209 missed |
| camera | 0.085 | 95 false, 99 missed |
| text | 0.171 | 158 of 185 missed |
| speed | 0.000 | 8 of 8 missed |

In the reel data these edits are rare (overlays 0.48 a chunk against 1.97 in gold; speed 0.044 against 0.075) or buried under other edits. A before / after pair clip shows one change on one plain clip, with a label that is certain because we made the change.

## 1. The idea, and what does not change

- **Pair clip:** one source clip or photo, rendered plain ("before") and again with exactly one change ("after").
- **Model input is unchanged.** Melies still gets a short reel (frames plus the one SYSTEM prompt) and writes the compact `ir.Template`. Only the "after" clip is a training sample. The "before" clip is used to check the label and to make "no edit" samples.
- **Never feed before and after together as input.** At run time the user has only the reference reel.
- **No SYSTEM prompt change, no new template field.** Effects, overlays, speed, camera, text, transitions, layout and masks are already in the T0b template.
- **The pair samples go into the same `samples.jsonl` format** as the reel chunks, mixed with reel chunks in one training run.

## 2. Rules (restated from `CLAUDE.md`)

- Never train on gold. Pair clips use only the existing OpenVid fill pool (`data/synth_d1/media`), never gold footage.
- Gold aggregate rates may set ranges (as in T0b section 1, decision U6). No copying of gold content. At most one adjustment per stage.
- Model output is data: every pair target must pass `ir.expand`.
- Kaggle uploads only what `docs/Security.md` 4.2 clears. The fill pool has the same accepted risk as T0 and T0b.
- Skip any effect with `drew: false` in `docs/vocabulary.json`: a pair for it would show no change.
- Model stages advance only when the previous stage plateaus on gold. T0b has plateaued (see section 0), so T0c is the next stage.
- Do not commit unless asked.

## 3. How much data, and why (the numbers)

There is no exact rule for "enough". The sizing below uses this reasoning, which is a rule of thumb and not measured here:

- A LoRA on a 2B vision-language model usually recognises a visual class once it has seen a few dozen varied examples. The T0b reels gave each effect id only about 9 instances on average (about 240 reels with effects, about 1.5 effects each, spread over about 40 ids), which fits the low effect score.
- So priority ids get **24 varied clips each**, the long tail gets **4 each** (it will stay weak, and that is accepted for now), and the other tracks get 40 to 180 clips by how much they are missed and how much variety they need.
- **Variety matters more than count.** Each id must be seen on at least 12 different source clips, at different strengths, positions and lengths. A source is used at most 6 times.

### 3.1 Clip budget (1,700 pair clips)

| Group | Clips | Split |
|---|---|---|
| Effects, priority | 480 | 20 ids x 24: `black_white`, `proc_amp`, `vignette`, `gaussian_blur`, `brightness_contrast`, `horizontal_flip`, `vertical_flip`, `rgb_split`, `light_leaks` and the other gold ids the T0b run gets wrong (pick from the per-id errors, section 6) |
| Effects, tail | 160 | 40 ids x 4 |
| Overlays (floating pictures) | 180 | 1 to 3 pictures, 3 sizes, 5 places; 35% masked; 45% moving |
| Camera | 180 | `zoom_in` 40, `zoom_out` 40, `pan` / `tilt` 40, `other` (keyed path: push, drift, punch-in) 60 |
| Speed | 90 | slow 30, fast 30, ramp or reverse 30 |
| Text and text animation | 120 | 12 animation presets x 6 = 72, plus 48 plain captions in different styles |
| Transitions | 60 | `dip_to_black` 20, `glow` 20, `zoom_blur` 20 (the three gold uses most) |
| Layout | 50 | `blur_fill` 30, collage or `pip` 20 |
| Masks | 40 | `circle`, `rounded_rect`, band |
| **Edit clips** | **1,360** | |
| "No edit" clips (empty answer) | 340 | 20% of all pair clips. Without them the model learns to see an effect in every clip, and it already invents 68 |
| **Pair clips in total** | **1,700** | 5% held out as a local pair-val set |

Pair clips are short: 16 to 30 frames. Effect length is 50% flashes of 3 to 10 frames and 50% long (most of the clip), as in the T0b effects prior.

### 3.2 The reel part (kept so the model does not forget)

| Part | Chunks |
|---|---|
| Replay of existing T0b train chunks (random sample of the 4,026) | 1,000 |
| New reels with corrected priors (about 140 reels at about 7 chunks each) | 1,000 |
| **Reel chunks in total** | **2,000** |

The new reels fix the generator rates that the diagnosis (T0b follow-up, step 1) shows to be wrong. Expected changes, to be confirmed by `data_stats` against the first table: overlays near 1.5 to 2 a chunk (now 0.48), speed near 0.07 a chunk (now 0.04). Camera is different: the T0b data already has about the same number of camera moves a chunk as gold (0.97 against 1.02, measured, decisions log 2026-12-01 E1), so the bias (the model says `zoom_out` 136 times against 17 in gold) is in the mix of camera kinds or in how they are labelled, not in the rate. Check that in the follow-up diagnosis before changing the camera prior.

### 3.3 Totals and time

| | Samples | Tokens (estimate) |
|---|---|---|
| Pair clips | 1,700 at about 8,500 tokens (16 frames at 520 tokens plus 216 SYSTEM) | about 14.5 M |
| Reel chunks | 2,000 at the measured mean of 27,860 tokens | about 55.8 M |
| **Total** | 3,700 | **about 70 M** |

- Pair tokens are about 20% of the total, and pair samples are about 46% of the samples.
- Time: the T0b run trained 112 M tokens in about 504 steps at about 342 s a step, which is about 650 tokens a second on two T4s (derived, not measured separately). 70 M tokens is about 108,000 s, **about 30 h, three Kaggle sessions** at the 10 h stop. This is an estimate.
- Cheaper fallback: 1,200 reel chunks and 1,200 pair clips is about 44 M tokens, about 19 h, two sessions. Use it if Kaggle hours are short.

## 3A. As built (2026-12-03: the user's decisions, then the pilot)

- **Totals: 2,400 pair clips + 1,200 reel chunks** (600 replayed from T0b, 600 from about 85 new reels), about 54M tokens, about 2.4 sessions (estimate). **One batch per session**, so training starts as soon as batch 1 is uploaded; batches 2 and 3 are built while the earlier session trains. Each session warm-starts from the previous session's last checkpoint (`INIT_FROM`), because each batch is a new `samples.jsonl` and `run_key` refuses a plain resume.

| Batch | Pair clips | Replayed T0b chunks | New-reel chunks |
|---|---|---|---|
| 1 | 1,000 (specs 0 to 999) | 520 | 0 |
| 2 | 900 | 80 | about 400 |
| 3 | 500 | 0 | about 200 |

- **The 2,400 specs are one fixed, interleaved list** (`tools/synth_pairs.py specs`), so every batch has the same group mix. Groups: effects 640 (20 priority ids x 24, 40 tail ids x 4), overlays 320, camera 320, speed 160, text 215 (95 plain, 12 presets x 10), transitions 105, layout 90, masks 70, no edit 480 (20%).
- **Priority effect ids** are the 9 ids gold uses (`score_model --by-id` on session 4: `proc_amp` 13 of 13 missed, `vignette` 21 false and 3 missed, `vertical_flip` 15 false, `brightness_contrast` 12 false) plus 11 ids the reels hardly drew. Aggregate ids only (U6).
- **Camera finding (the diagnosis the plan asked for).** The generator does not tie camera moves to stills. The bias is the kind mix: T0b trained on about 30% each of `zoom_in`, `zoom_out` and `other`, but gold is about 54% `other` (58 of 108), 20% `zoom_in`, 16% `zoom_out`, 11% pan and tilt, and the model never answered `other` once (0 hits, 0 false) while it invented `zoom_out` 76 times. The pair camera clips are `other` 150, `zoom_in` 60, `zoom_out` 50, pan / tilt 60. The prior for the new reels (`MOVES` in `synth_real.py`) is still to be changed, once, for batch 2.
- **Strength floor for subtle effects.** Measured, not set per effect: a clip is kept only if the edit shows between "before" and "after" over its window (`synth_pairs.visible`). Any edit needs a mean absolute difference of 3.0 (0 to 255) or 2% of pixels changed by more than 20; a long effect needs 8.0 or 30%; text needs 0.4% of pixels. A clip below its floor is dropped and logged, never relabelled. The numbers are estimates, set from the pilot.
- **Text presets** run 27 to 60 frames natively, so a 14-frame clip drew nothing (`cardFlipIn` was fully transparent). A preset clip is now `native + 8` frames long (up to 68) and its event covers the whole animation. Every other clip is 16 to 30 frames (transitions 24 to 36).
- **Measured on 100 pilot clips (2026-12-03):** 96 kept, 4 dropped (vignette, offset and spherize as long effects; one text preset), 0 failed; 118 s on four render jobs. At that rate 2,400 clips take about 50 min, not the 2 to 3 h estimated.
- **Batch 2 (built 2026-12-04):** 900 pair specs (1000 to 1899), 60 new reels, 80 replayed chunks; priors in `synth_real.py` changed once (see the decisions log). Rendered into `data/synth_d3` and `data/synth_d4`. Datasets `pve-t0c2` and `pve-t0c2-chunks`.
- **Tools:** `tools/synth_pairs.py` (specs, build, measure, sheet), `tools/synth_local.py --mode pairs` (data/synth_d3), `tools/t0_mix.py` (replay plus added chunks, never a chunk twice across batches), `tools/t0_pack.py --extra-as-frames --base` (the frames the replayed reels already have on Kaggle are not uploaded again), `tools/score_model.py --by-id`.
- **Datasets:** `pve-t0c` (batch 1 pair frames), `pve-t0c-chunks`, `pve-t0c-init` (checkpoint-425 weights and run key, 70 MB, no optimiser). Later batches add `pve-t0c2` and `pve-t0c3` and a new version of the other two. The notebook attaches `pve-t0b` for the replayed frames and detaches `pve-t0b-chunks`.

## 4. Phases

### Phase A. A pair generator (new `tools/synth_pairs.py`, plus `--mode pairs` in `tools/synth_local.py`)

- [ ] **A1.** For each pair spec (feature, id, strength, place, length, source), build a one-slot `ir.Template` of 16 to 30 frames carrying the one change, render it through the same converter and `synth_local` path as the T0b reels, and write the plain "before" render beside it.
- [ ] **A2.** Seeded: the same seed gives the same clips. Every template passes `ir.expand` and tiles its slot.
- [ ] **A3.** Skip ids with `drew: false`. Skip any source that is gold footage.
- [ ] **A4.** "No edit" clips come from the same sources with an empty edit list.
- [ ] **A5.** Check the label: for each edit clip, the frame difference between "before" and "after" in the edit window must be above a small threshold (use `tools/compare_render.py`'s measure). An edit that changes under that threshold is dropped, so no label ever says "effect" for a clip that looks plain.
- **Tests:** same seed gives the same set; 200 built specs all pass `ir.expand`; the spec counts equal the table in section 3.1; every kept edit clip differs from its "before" by more than the threshold.

### Phase B. Pilot and review (stop and ask the user)

- [ ] **B1.** Render a 200-clip pilot (10 effect ids x 20, no other groups) and time it. Expect a few seconds a clip (estimate); the full set is then about 2 to 3 h on the laptop.
- [ ] **B2.** Make a contact sheet: "before", "after" and the label side by side, 40 clips.
- [ ] **B3.** **Ask the user to look at the sheet before phase C.**

### Phase C. Render the full pair set and the new reels

- [ ] **C1.** Render the 1,700 pair clips (section 3.1) into a new folder (`data/synth_d3`; do not touch `data/synth_d1` or `data/synth_d2`).
- [ ] **C2.** Fix the T0b generator priors listed in section 3.2, render about 140 new reels, run `tools/data_stats.py`, and confirm the camera, overlay and speed rates are within ±30% of the new targets.
- [ ] **C3.** No render failure rate above 2%.

### Phase D. Build and upload

- [ ] **D1.** Run the existing `t0_prep.py` and `t0_pack.py` over the pair clips and the new reels (the pair clips are short chunks of one slot, so they should need no change; check that the gate keeps at least 8 frames of each). Combine with the 1,000 replayed chunks into one `samples.jsonl`.
- [ ] **D2.** Upload as new private Kaggle datasets (`pve-t0c`, `pve-t0c-chunks`). The pair frames are small (about 2 to 3 GB, an estimate), so the upload should take well under an hour.
- [ ] **D3.** Check the token estimate: the notebook's cell prints the real tokens of 10 chunks; it must be within 5% of 70 M. If not, fix the section 3.3 numbers before training.

### Phase E. Notebook: warm start from checkpoint-425

- [ ] **E1.** Reuse the T0b warm-start path: `INIT_FROM = True`, `RESUME = False`, checkpoint-425's LoRA weights only, fresh optimiser and schedule. The data fingerprint differs, so `run_key` will refuse a plain resume. That is correct.
- [ ] **E2.** Keep `STOP_AFTER_H = 10.0` and `EVAL_MAX = 2`. Put the warm-start checkpoint in its own dataset (`pve-t0c-init`), the same route that fixed T0b session 2.
- [ ] **E3.** After session 1, resume from that session's checkpoint through a checkpoint dataset (RESUME mode, run key checked).

### Phase F. Train and measure (the user runs Kaggle; Claude reads logs)

- [ ] **F1.** Three sessions (about 30 h). After each, score gold and append to `gold/history.jsonl`.
- [ ] **F2.** After the last session, list per effect id the gold hits and misses, and decide the top-up (section 6).

## 5. Targets and how success is judged

These are proposed targets for the user to confirm. They are not predictions.

| Track | Now (s4) | Target |
|---|---|---|
| `macro_f1_all` | 0.299 | at least 0.36 |
| effect | 0.128 | at least 0.25 |
| overlay | 0.187 | at least 0.30 |
| camera | 0.085 | at least 0.20 |
| text | 0.171 | at least 0.25 |
| speed | 0.000 | above 0 |
| `unusable_json` | 10 | 10 or fewer |

- No track may fall by more than 0.05 (about twice the measured noise) against session 4.
- If effect F1 rises but effect false positives (now 68) also rise, the "no edit" share is too low: raise it before any other change.
- If after three sessions the targets are missed, stop adding pair data. Look at the per-id results first; they will show whether the model cannot see the edit or the label is wrong.

## 6. What happens next (top-up rule)

- After phase F, any effect id with a gold hit rate under 50% (and at least 3 gold instances) gets 30 more varied clips in a small top-up. Ids with fewer than 3 gold instances are not judged.
- Before phase A, take the priority ids from the T0b gold errors: the ids gold uses that the model misses or invents. The gold-aggregate leak limits of T0b section 1 still apply.

## 7. Risks

| Risk | What we do |
|---|---|
| Too many edit clips make the model hallucinate effects | The 20% "no edit" share; watch false positives each session (section 5) |
| Short clips teach the model that every sample is one slot with one edit | The 2,000 reel chunks are in the same run and shuffled in with the pair clips, not trained last |
| The pair label is wrong because the edit barely shows | A5 threshold; contact-sheet review in phase B |
| 24 clips an id are not enough | Section 6 top-up; the numbers in section 3 are a rule of thumb, not measured |
| The mix is the wrong ratio (20% of tokens) | Only the gold score can tell. One run only; do not tune the ratio between sessions |
| About 30 Kaggle hours (3 sessions) is more than one week's quota | Use the 19 h fallback in section 3.3, or spread the sessions over two weeks |
| Camera diagnosis was a guess (still photos given a slow zoom) | Check it first, in the T0b follow-up step 1; the camera prior in section 3.2 depends on it |

## 8. Files this plan touches

- New: `backend/tools/synth_pairs.py`, `backend/tests/test_synth_pairs.py`.
- Extended: `backend/tools/synth_local.py` (`--mode pairs`), `backend/tools/synth_real.py` (corrected priors), `T0-Kaggle.ipynb` (warm-start settings, dataset names).
- Reused unchanged if the section 4 D1 check passes: `backend/tools/t0_prep.py`, `backend/tools/t0_pack.py`, `backend/tools/data_stats.py`, `backend/tools/score_model.py`.
- Not touched: `filmcraft/`, `effectcraft/`, `tools-bin/`, `data/synth_d1`, `data/synth_d2`.

## 9. Decisions to confirm with the user

| # | Decision | Default in this plan |
|---|---|---|
| V1 | Pair clips and reel chunks are trained together in one run | Yes |
| V2 | Size of the mix | 1,700 pair clips plus 2,000 reel chunks (about 30 h) |
| V3 | Which effect ids are "priority" | 20 ids from the T0b gold errors, chosen at the start of phase A |
| V4 | Reel part | 1,000 replayed plus 1,000 from about 140 new reels |
| V5 | Score targets in section 5 | As listed |
