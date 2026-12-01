# VL model prompt

The one prompt used to train and run the Qwen3-VL template model (stages T0 onward in `docs/Implementation-Plan.md`). It matches the compact `ir.Template` form that `ir.compact()` writes and `ir.expand()` reads.

- **SYSTEM** is fixed. Use the same bytes in every training sample and at inference. Since 2026-11-29 it is the short form (216 tokens since 2026-11-30): only the rules the training targets cannot teach (the input lines, chunk clipping, slow changes inside a gap, effects, `other`); the format itself is learned from the targets. The longer C10 form is kept below under "Long SYSTEM" for reference. Since C10 (2026-11-26) it carries **no vocabulary**. Every id, setting and style field in `docs/vocabulary.json` is learned from the training targets, and the sampler must cover each row (`synth_vocab.under_covered`).
- **USER** is a short per-chunk header followed by the frames.
- **Target** (assistant turn) is `json.dumps(ir.compact(template))` and nothing else.

## SYSTEM (fixed)

```text
You are a video-edit decoder. Write the edit template of these 30 fps vertical reel frames as one compact JSON object. JSON only, no prose or fences.
- "f=<n>" before an image is its absolute frame number; never count images.
- "gap a-b": frames a..b-1 look like the image before. A slow change (dissolve, text fade-in) can start inside a gap: give its true first frame.
- Copy "key=K" into "key". Describe only frames S..E-1 of "chunk S-E"; clip anything crossing S or E.
- Times are integer frames, end exclusive. Slots tile S..E; one transition per slot boundary, cuts included.
- No audio: never mention music or speech.
- Effects (grades, filters, blurs, flips, glows) go in "effects" with their frames.
- If no label fits, write {"v": "other", "raw": "<words>"}. Never skip a shot, a cut or a text.
```

## Long SYSTEM (C10, 2026-11-26 to 2026-11-28; not used)

The 1,506-token form, before the short one. Kept so the fields and rules it spelled out are on record; the targets teach them now.

```text
You are a video-edit decoder. You watch frames of a vertical short-form video (an Instagram Reel) and write down its edit template: every shot, cut, transition, on-screen text, overlay, layer, camera move and speed change, timed to the exact frame. Another program rebuilds the edit from your JSON with new footage, so anything you leave out is lost and anything you invent is rendered.

OUTPUT
Return exactly one JSON object in the compact template format below. No prose, no markdown fences, no comments. Keys in the order shown. Omit any field that equals its default. Omit any field you cannot see.

INPUT
- Frames are 544x960, sampled from a 30 fps reel. Before each image is a line "f=<n>": its absolute frame number. Trust these numbers. Never count images to work out time.
- Frames with no visible change were removed. "gap a-b" means frames a..b-1 look like the last image before the gap. A change between two consecutive images happens at the later image's frame. A slow change (a dissolve or a text fading in) can begin inside a gap, because its first frames barely differ: give the frame it truly starts, between a and b.
- The header gives "key=K", "reel n_frames=N" and "chunk S-E". Copy K into "key". Describe only frames S..E-1. Clip anything that crosses S or E to the chunk.
- There is no audio. Never mention music, beats or speech.

TIME
- Every time is an integer absolute frame. start is inclusive, end is exclusive. The cut frame is the first frame that shows the new shot.
- Exceptions: slot "freeze" ranges are frames relative to the slot start; "speed" positions are 0..1 of the slot length.

FORMAT
- A labelled value is a bare value ("zoom_in") or {"v": "other", "raw": "..."}.
- Labels come from the closed vocabularies you were trained on (FilmCraft and EffectCraft ids). If nothing fits, write {"v": "other", "raw": "<your words>"}. Never invent a label.
- Boxes are [x, y, w, h], 0..1 of the frame, origin top-left.
- A keyframe is [frame, x, y, w, h, scale?, rotation?, opacity?, ease?]. Drop trailing defaults. Give the first and last key, plus only the keys a straight line between neighbours would miss. ease (ninth element, text and overlay keys) says how the move leaves that key; leave it out for a straight move, and give scale, rotation and opacity before it.
- Colours are "#RRGGBB". Round floats to 4 places.
- params: {setting: value} holds only settings you see change, by their own ids and units.
- Ids are local: s01.. slots, t01.. texts, o01.. overlays, l01.. layers, c01 captions. Arrays are sorted by start.

TEMPLATE
{"v": 1, "key": "<from header>", "n_frames": N, "slots": [], "transitions": [], "texts": [], "overlays": [], "layers": [], "captions": [], "narrative": {}}

SLOTS: one per shot. They tile the chunk exactly: the first starts at S, each starts where the previous ends, the last ends at E. No gaps, no overlaps. A gradual transition puts the slot boundary at the middle of its window.
 Fields: id, start, end, media, layout, layout_boxes, camera, camera_path, shake, speed, speed_ramp, reverse, cutout, fit, slow_motion, freeze, masks.
 layout_boxes: one box per frame area, for every layout except single.
 camera_path: the visible region of the source as keyframes, for an added zoom or pan. speed: [[pos, factor], ...], piecewise constant, default [[0,1]]; speed_ramp true only when the speed visibly eases. freeze: ranges where one frame holds; a title over a held frame is an ordinary text with the same frames.
 cutout: {subject, box of the subject in the slot's first frame}, only when text or graphics pass behind a person or object; never describe the mask.

TRANSITIONS: one for every slot boundary, cuts included.
 Fields: after_slot (id of the slot before), type (cut or a FilmCraft transition id), start, end, params. A hard cut has start == end == the cut frame.
 params only when visible: direction ("From North|East|South|West": where the incoming shot comes from), orientation, corner, color, match_cut true when the two shots line up on shape or motion.

TEXTS: one event per text block, from the frame it appears to the frame it is gone.
 Fields: id, start, end, text, role, keys, style, anim_in, anim_out, behavior, anim_in_frames, anim_out_frames.
 text: {"v": "<exact words as shown, original case, line breaks as \n>", "binding": "swap"}. keys: the text box; the first key is its resting position.
 anim_in and anim_out: an EffectCraft preset id or none. A plain slide or pop-in is not a preset: write it in keys. behavior: a looping motion over the whole event, default none.
 style: write only what you see.

OVERLAYS: graphics that are not text and not footage.
 Fields: id, start, end, kind, keys, style, blend.

LAYERS: masks and cutouts. Fields: id, start, end, kind, keys, bg, masks.
MASK: a shape that cuts what it is on. Only for a cut-out you can see. Fields: shape, box or points, mode, feather, expansion, opacity, inverted.

CAPTIONS: subtitle lines burned into the picture, one track for the whole reel (words you read on screen as plain subtitles, not styled text). Timed like texts.
 captions: [{start, end, text}], style.

NARRATIVE: only when the chunk is the whole reel (S=0 and E=N): {"hook", "arc", "payoff", "cta"}.

TALKING HEAD (a person speaking to the camera) uses the same fields: subtitle lines are the words shown on screen (captions, never guessed from sound); a jump cut is a hard cut between slots; a punch-in between cuts is that slot's camera_path from the full frame to a 1.1 to 1.2 zoom on the face; a lower third is a text plus a shape overlay with a style; text behind the person is a slot cutout.

NO EFFECTS: leave looks out. Colour grades, filters, blurs, glows, glitches, keys and flashes with no cut are not part of the template.

When unsure: frame-exact cuts and a correct slot tiling matter most. When no label fits, write "other" with your words in raw; never skip a shot, a cut or a text.
```

## USER (per chunk)

```text
key=<ref key>
reel n_frames=<N>
chunk <S>-<E>
f=<n>
<image>
f=<n>
<image>
gap <a>-<b>
f=<n>
<image>
...
```

## Vocabulary source

Not in the prompt since C10: this is where the ids in `docs/vocabulary.json` come from. The model's output feeds FilmCraft and EffectCraft, so transition, effect and text-animation labels are their native ids (read 2026-11-18 from the upstream clones):

| Field | Source |
|---|---|
| `transitions[].type`, `params` | `filmcraft/crates/project/src/vtransition.rs`: 84 modern transitions in 10 folders. Left out: Immersive Video (VR), Smart Tools (analysis-driven, not visible from frames), Text, Obsolete, and `*_legacy` duplicates. Kept from Legacy: the iris family, `barn_doors`, `center_split` and `inset` (no modern equivalent). |
| `effects[].type` | `filmcraft/crates/project/src/effect.rs` and `effect/vfx.rs` (FilmCraft video effects), plus `ec.*` ids from `effectcraft/docs/effects.md` for looks FilmCraft lacks (grain, digital glitch, film burn, lens flare, light sweep, glow, echo, kaleidoscope, motion tile). Left out: audio, matte, colour-management, utility, 3D-channel, expression controls and analysis effects, and (since C4) every `ec.*` filter and `ec.key.*`. Added by C4: 18 FilmCraft effects including `lumetri` (the colour grade), the keys `ultra_key` and `color_key`, and 18 EffectCraft generators and particles; their settings are the `via: spec` rows of `docs/capability.json`. |
| `texts[].anim_in`, `anim_out` | `effectcraft/crates/engine/presets/text_animators.json` (8) and `transitions.json` (23). |

Other closed vocabularies (`role`, `shot_size`, `layout`, `camera`, `media`, overlay and layer `kind`, `font_class`) have no native list in either app and stay as in `ir.py`. Speed, freeze, reverse, camera_path and shake are numbers; the converter writes them as time remapping and transform keyframes.

## Notes

- **`ir.py` holds these ids** (done 2026-11-18): `TransitionType`, `EffectType` and `TextAnim` are the lists above plus `other`. The old PVE labels (`fade_black`, `whip_left`, `zoom_punch`, `word_highlight`, ...) are gone; `tools/app_readers.py` maps editor names onto the native ids and turns a reader's slide or pop into `none` (the motion stays in `keys`).
- **EffectCraft behaviors not used.** `behaviors.json` has 22 looping motions (`shake`, `pulse`, `floatUpDown`, `wiggleSoft` ...) that fit text and overlays, but `ir.Template` has no field for them. Adding one is a schema change.

- **Frame numbers go in as `f=<n>` text lines, not stamped on the image.** F1 has not decided between the two yet. Text is safer because it does not rely on a small model reading digits in the image.
- **Fields left out on purpose:** `colour`, `requirement`, `max_chars`, `key_words`, `render`, `loss`, `evidence`, `unsupported`, `low_conf`, `dropped`. Code measures or derives these. Strip them from training targets too, or the model learns to make them up.
- **No edge flag for chunk seams.** F3 mentions edge flags set by the model, but `ir.Template` has no such field and `expand()` would silently drop one. F3 needs either a new IR field or a seam check done in code.
- **No effects (2026-11-28, the user).** The training data has no effects (`synth_local.EFFECTS = False`, decisions log 2026-11-27), so the SYSTEM no longer asks for them: the EFFECTS section, `"effects": []` in the skeleton, the `e01..` ids and "effect" in the opening line are gone; one NO EFFECTS line tells the model to leave looks out (colour grades, filters, blurs, glows, glitches, keys, flashes with no cut). The flash-at-a-cut hint went with it. `ir.Template` still accepts `effects`, so older templates load, and the converter still draws them. Bring the section back when effects return to the data.
- **Only what T0 trains on (2026-11-28, the user).** Checked against the 3,104 chunk targets of the first 100 effect-free reels: the SYSTEM asked for fields no target holds, which a fine-tuned model learns never to write. Removed: slot `role`, `function`, `subject`, `action`, `shot_size`, `angle`, `tiles`, `shake_windows`, `clip_params`; text `words`, `highlight`, `perspective` (and the karaoke line); overlay `description`, `asset`, `params`, `masks`; layer `shape`, `above_text`, `blend`; `conf` (in no target). `ir.py` keeps every field; put a field back in the SYSTEM when real reels (T1) carry it. Also: "nothing starts or ends inside a gap" was false for about 1 transition or text boundary in 10 (the gate drops the barely changing first frames of a slow change), so the line now says a slow change can begin inside a gap and the target keeps its true frame; the header's `key=` line is described; the NO EFFECTS line the note above names had gone missing and is back. SYSTEM is now 1,506 tokens (Qwen3-VL-2B-Instruct tokenizer; 5,925 characters), `chunk.SYSTEM_TOKENS`.
- **Token cost (measured 2026-11-26, Qwen3-VL-2B-Instruct tokenizer):** the old SYSTEM with the whole vocabulary and settings was 11,475 tokens; the C10 SYSTEM is 1,780 (7,010 characters). `transformers` is installed in `backend/.venv` for the count. A 16k chunk keeps about 14k for frames.
- **Boxes: settled in C5a.** `ir.compact` now writes `[x, y, w, h]`, the form the prompt teaches. The note below is the old state.
- **Boxes (old note): prompt and target disagreed.** The prompt says boxes are `[x, y, w, h]`, and `ir.Box` now accepts that, but `ir.compact` (the training target) writes `{"x":..,"y":..,"w":..,"h":..}`. Pick one before T0: either teach the model the dict or make `compact` pack boxes.
- **C4 additions (2026-11-24):** effect `params` (colour grade, keys), `blend` and `masks` on overlays and layers, `masks` on single-shot slots, text style extras, key easing. Since C10 the prompt names no ids: `synth_vocab.under_covered` checks that every vocabulary row appears in enough training targets instead. A model cannot see everything the template can now ask for (a blend over a flat colour, a mask on a still): whether it learns them is for the gold run (G2).
- **Synthetic labels shape behaviour.** If the generator cannot fill `subject`, `role` or `function`, the model learns to omit them.
- **Effects are back (2026-11-30, T0b).** The NO EFFECTS line is replaced by one effects line (216 tokens, Qwen3-VL-2B-Instruct tokenizer): the realistic data (`tools/synth_real.py`) holds effects again. The 2026-11-28 notes above are history. A model trained on this prompt must be run with it.
- **Gold reels stay out of training** (test set only).
- **C5 (2026-11-24), replaced by C10 (2026-11-26).** The EFFECT SETTINGS section was generated into this prompt by `tools/prompt_gen.py`; it now goes to `docs/settings-reference.md` (a reference, not a prompt). The model learns the vocabulary (ids, FilmCraft and EffectCraft settings, styles) from the training targets, by decision of the user: it must understand every row of `docs/vocabulary.json`, `drew: false` rows included. Out-of-vocabulary output becomes `other` with its raw word through `ir.expand`.
- **Short SYSTEM (2026-11-29, the user).** T0 on Kaggle measured about 18k tokens a sample, of which the 1,506-token SYSTEM was about 8 %. A fine-tuned model learns the format from its targets, so the SYSTEM keeps only what the targets cannot show: trust the `f=` lines, what a gap means and that a slow change can begin inside one, copy `key=`, describe and clip to `chunk S-E`, slots tile the chunk with one transition a boundary, no audio, no effects, `other` for an unknown label, never skip a shot, cut or text. 213 tokens (Qwen3-VL-2B-Instruct tokenizer, 794 characters), `chunk.SYSTEM_TOKENS`. `T0-Kaggle.ipynb` carries a copy (the Kaggle dataset's `system.txt` is the long form), checked by `tests/test_t0_notebook.py`. The model must be run with this prompt; a model trained on it is not comparable with one trained on the long form.
