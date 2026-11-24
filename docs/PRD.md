# PVE Product Requirements Document

Status: draft, updated 2026-11-18. Sources: the architecture page (https://claude.ai/artifact/TAGSMnSadw1oRCTHZBRm7y), `docs/Implementation-Plan.md`, `TODO.md`, and the decisions recorded in the project memory. `docs/mvp-plan.md` is the historical record of the M0 to M12 pipeline that was removed on 2026-11-18 (git history before that date holds the code).

## 1. Summary

PVE turns a reference Instagram-style Reel into a reusable, editable template. A frame gate drops unchanged frames, a fine-tuned Qwen3-VL reads the rest and returns one template JSON, and a converter builds an editable FilmCraft / EffectCraft project from it. Each slot becomes a solid-colour canvas the user replaces with their own footage. The reference's audio is kept unchanged.

The web app is a thin shell: upload a reference, see its status, download the project file.

## 2. Problem

Short-form editors copy the look of a trending Reel by hand: cut timing, speed ramps, transitions, kinetic text. That takes an hour or more per Reel and needs frame-level skill. Existing tools either clone a template from a closed library (CapCut, VN, InShot) or generate new video from prompts. None reads an arbitrary Reel and hands back an editable project.

## 3. Users

| User | Need |
|---|---|
| Beginner to medium creator (primary) | Reuse a trending Reel's structure with their own clips, no frame counting. |
| Template author (secondary) | Turn a finished edit into a reusable template and see exactly what was and was not captured. |
| The developer (internal) | Measure model accuracy against hand-labelled reels and track it over time. |

Talking-head reels are in scope since 2026-11-24 (captions are read from the frames, not from speech). Target styles: fast cuts and speed ramps, kinetic or lyric text, zoom and shake with advanced transitions, split screen and multi-layer, b-roll with small text.

## 4. Goals and non-goals

### Goals

- G1. Frame-exact reproduction of structure: slot count, slot lengths and total length come from the reference.
- G2. Coverage of everything a beginner to medium editor uses (CapCut level): cuts, speed, framing, camera motion, transitions, effects, text, overlays, layout, masks. The model's vocabulary is FilmCraft / EffectCraft's own ids (`docs/model-prompt.md`).
- G3. An honest report: every field the converter could not build is listed with the reason, every low-confidence field is shown to the user.
- G4. A measured model: per-track gold-set targets are set from the first model run and tracked in `gold/history.jsonl`.
- G5. An editable output: the user opens the result as a FilmCraft / EffectCraft project, not only a flat MP4.

### Non-goals (decided by the user, do not reopen)

- No audio work. The output keeps the reference's audio unchanged. No song swap, beat detection, speech-to-text or stem separation. The research reports advise against carrying the reference audio (copyright); the user was told once and is firm.
- No footage matching. "Template fidelity only"; the user supplies the shots.
- No MediaPipe or BiRefNet. Since 2026-11-24 a cutout may be drawn from the user's shot with EffectCraft's Roto Brush (SAM2); otherwise it stays a shot instruction.
- No hand-built detectors, no video-AI prompting (Pegasus, Gemini) and no FFmpeg / HyperFrames renderer: removed 2026-11-18. FFmpeg only decodes and normalises the reference.
- LUT grading, green screen, object-tracked text.
- Face identity matching, generative fill, multi-user accounts, cloud hosting (v1).
- Link download (yt-dlp): upload only.
- Modded APKs and extraction of locked templates (for example `.vnt`).

## 5. Functional requirements

### 5.1 Reference intake (shell)

- FR-1. Accept a reference as an uploaded file.
- FR-2. Normalise to 30 fps constant frame rate, 544 x 960, video only (FR-17). All times are integer frames at 30 fps (`ir.f2s` converts at the edges only).
- FR-3. Fingerprint the file and cache the proxy by fingerprint. Delete the uploaded original after the proxy exists.

### 5.2 Template model

- FR-17. **Frame gate (no AI).** Keep a frame when it differs from the previous frame or from the last kept frame by more than a threshold; always keep the frames on both sides of a change; keep at least one frame per 0.5 s. Describe dropped runs with gap notes in the prompt. Starting threshold 12 (keeps about 40% of frames, lost 0 of 164 labelled cuts and flashes on the 9 gold reels of 30 s or less).
- FR-18. **Chunking, only over the token budget (about 240k).** Split at calm points with a 1 s overlap. Plain code joins chunk outputs using absolute frame numbers, dedupes the overlap and checks that slots tile frames 0 to n.
- FR-19. **Model.** Qwen3-VL fine-tuned to read the gated frames and return one template JSON per reel with exact frame numbers. The JSON is the compact template IR (`backend/app/ir.py`), not a CapCut draft. The prompt is `docs/model-prompt.md`.
- FR-20. **Converter.** Validate the JSON, build a FilmCraft and EffectCraft project. Each slot becomes a solid-colour canvas. Anything that cannot be built goes in a loss report.

### 5.3 Training data

- FR-22. Target mix from the pilot on: 80% real labelled reels, 20% synthetic reels (random templates written as FilmCraft projects with stock footage, rendered by `filmcraft-cli`). The 2B trial uses synthetic only. The 12 gold reels are the test set only.
- FR-23. Real-reel labels come from per-app project-file readers: Premiere Pro (ready), Alight Motion, VN, KineMaster (need testing), CapCut (own edits only), InShot (skipped). Contributors of mobile-editor reels are paid about ₹200 to ₹500 each with a signed IP assignment.
- FR-24. Readers feed FilmCraft only through PVE template JSON. FilmCraft refuses `.mogrt` and `.aep` by design (clean-room rule); do not add `.mogrt` import to it.

## 6. Quality bar

| Measure | Target |
|---|---|
| Cuts and flashes | no labelled cut lost by the frame gate; F1 target set from the first model run on the gold reels |
| Transitions, text, effects, speed, camera, layout | per-track F1 targets set from the first model run |
| Valid output | at least 95% of gold chunks return JSON that loads through `ir.Template` |
| Converter | a gold reel's template opens in FilmCraft with the right slot count and lengths; the report lists every dropped field |

No target is set before a real baseline exists. Record the first model run in `gold/history.jsonl`, then set per-track targets.

## 7. Model plan

| Stage | Model | Hardware | Cost (estimate) |
|---|---|---|---|
| 0 Trial | Qwen3-VL-2B | Kaggle 2x T4 | $0 |
| 1 Pilot | Qwen3-VL-4B | Colab A100 | about $200 to $300 per epoch |
| 2 Whole reel | Qwen3-VL-30B-A3B | 8x H100 | about $5k to $7k |
| 3 Largest | Qwen3-VL-235B-A22B | 16 to 32 H100 | about $26k to $40k |
| 4 Production | best checkpoint | 1x H100 per worker | about $0.05 to $0.15 per reel |

A stage advances only if the previous one stops improving on the gold reels. Cost is not the constraint; quality is. Token counts and chunk sizes are estimates, confirmed by stepping down until they fit.

## 8. Success metrics

- Gold-set F1 per track (cuts, transitions, text, effects, speed, camera, layout) tracked in `gold/history.jsonl`.
- Share of reels whose template converts without a user edit.
- Import losses (531 unreadable items across 49 Mixkit After Effects templates: text 255, transforms 124, effects 99, shape layers 20, markers 14, layer styles 13, project data 6) are a floor on reader gaps, not a limit on the converter.
- Cost and time per reel, from `project_events`.

## 9. Constraints

- Windows 11, Python 3.12, FFmpeg 9 (decode only), Node 24, RTX 2050 with 4 GB VRAM (local); no Rust toolchain (release binaries in `tools-bin/`).
- Mixkit terms bar "similar or competitive product" use and bot mass downloads. Check the Video Templates licence before training on Mixkit templates.

## 10. Open items

1. Label source for real reels: pipeline plus hand check, or app project files. Not decided.
2. Rights to real reels and stock footage sources. Not decided.
3. Which CapCut (desktop intl, JianYing, mobile) if a CapCut exporter is built. FilmCraft / EffectCraft is the current target instead.
4. Small changes (a caption popping in) may not move a whole-frame average; the per-region gate test is proposed, not built.
5. Transition windows, text start/end frames and text animations are not yet tested against the frame gate.
6. FilmCraft / EffectCraft capability per field is unmeasured (C1).
7. The join step needs tests.
8. Hand-label gold reels as compact `ir.Template` JSON (G1), then record the first model run (G2).
9. `filmcraft-cli` headless export of a generated project is unchecked (needed by D1).
