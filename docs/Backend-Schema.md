# PVE Backend Schema

Three stores: SQLite (`data/pve.db`), per-reference IR files (`data/refs/<key>/`), and the filesystem under `data/`. Source of truth for tables is `backend/app/db.py`; for IR models it is `backend/app/ir.py`. If this file and the code disagree, the code is right: fix this file. Rewritten 2026-11-18 after the old pipeline was removed.

## 1. SQLite tables

WAL mode, one connection per thread. JSON columns (`db.JSON_COLS`) are stored as text and decoded on read: `error, data`.

### projects
| Column | Notes |
|---|---|
| id | TEXT PK, 12 hex chars from `db.new_id()` |
| name | the uploaded file's name (display only; the stored name is generated) |
| status | `ingesting`, `awaiting_model`, `ready` or `failed` |
| ref_key | `fingerprint[:16]`, the folder under `data/refs/` |
| fingerprint | sha256 of the upload |
| n_frames | frames of the 30 fps proxy |
| template_path | the model's template JSON, once it exists |
| fcproj_path | the converter's project file, once it exists |
| error | JSON; set when status is `failed` |
| created | epoch seconds |

### project_events
`id INTEGER PK AUTOINCREMENT, project_id, type, data (JSON), created`. Used for per-stage durations and, later, model cost per reel (PRD section 8).

There are no foreign-key constraints. `main.delete_project` removes the rows and the upload folder by hand.

## 2. Reference files

```
data/refs/<key>/
  proxy.mp4        544x960, 30 fps constant, video only
  audio.wav        the reference's soundtrack, stored unchanged for the output (never analysed)
  ir/source.json   ir.Source: key, fingerprint, n_frames, width, height, src_fps
  ir/<layer>.json  later layers (template, gate output) by milestone
```

Each `ir/*.json` is `{"v": <stage version>, "inputs": <hash>, "data": <model>}`. Load and save with `ir.load(key, layer, cls)` and `ir.save(key, layer, model)`.

## 3. IR models (`backend/app/ir.py`, Pydantic v2)

Timebase: integer frames at 30 fps; `ir.f2s(frame) = frame / FPS`, `ir.s2f` the inverse.

| Model | Purpose | Key fields |
|---|---|---|
| `F[T]` | one value that carries its origin | `value, raw, conf, source, binding` (`keep`, `swap`, `drop`) |
| `Source` | reference facts | `key, fingerprint, n_frames, width, height, src_fps` |
| `Box`, `Key`, `Mask` | normalised box (a dict or `[x,y,w,h]`), one keyframe, a shape that cuts what it is on | `x,y,w,h`; `frame, box, scale, rotation, opacity, ease` (`ease`: how the move leaves the key, `linear` default; compact key `[frame,x,y,w,h,scale?,rotation?,opacity?,ease?]`); `shape (ellipse, rect, polygon, circle, rounded_rect, band, linear), box, points, center, size, rotation, radius, keys, mode, feather, expansion, opacity, inverted` (the last four shapes are parametric: shares of the frame, rotation in degrees, a band's `size[1]` is its thickness; `keys`: `(frame, corners)` for a polygon, `(frame, center, size, rotation)` for a parametric mask; `convert.mask_polygon` turns any of them into corners) |
| `Slot` | one shot | `id "s01", start, end, media, role, function, subject, action, shot_size, angle, layout, layout_boxes, tiles, camera, camera_path, shake, shake_windows, speed[(pos,factor)], reverse, slow_motion, fit, cutout, freeze[(a,b)], masks` |
| `Transition` | between slots | `after_slot, type, start, end, params` (`start == end` is a hard cut) |
| `Effect` | timed effect | `id, type, start, end, strength, params` (`params`: FilmCraft parameter ids and values in its own units, written by `convert.coerce` from the `via: spec` rows of `docs/capability.json`; `lumetri` is the colour grade, `ultra_key` and `color_key` are keys on the shot) |
| `TextEvent` | on-screen text (`style`: font_class, font, size, fill, outline, outline_w, shadow, box, align, bold, gradient, gradient_angle, shadow_color, shadow_distance, shadow_blur, caps, tracking, leading, underline, outline2, outline2_w, box_opacity, box_size, box_radius, shadow_opacity, baseline_shift, italic, vertical) | `id, start, end, text (swap), role, keys, style, anim_in, anim_out, anim_*_frames, words, highlight, perspective` |
| `Overlay` | sticker, emoji, shape, frame, progress bar, logo, picture (a user's shot in a box above the slots) | `id, kind, start, end, keys, description, binding, blend, masks, media` (`photo`, `video`; picture only), `fill` (fill-pool index, -1 = next; picture only), `style` (`ShapeStyle`: form, sides, fill, gradient, gradient_angle, stroke, stroke_w, shadow, shadow_color, shadow_distance, shadow_blur) |
| `Layer` | mask, cutout, moving layer | `id, kind, start, end, keys, shape, above_text, bg, blend, masks` |
| `Template` | the model's output and the converter's input | `v, key, n_frames, audio, slots, transitions, effects, texts, overlays, layers, narrative, unsupported, low_conf` |

`ir.compact(template)` is what the model writes and `ir.expand(dict)` reads back; see `docs/model-prompt.md`.

Invariants the validator and the join step must check:
1. Slots tile `[0, n_frames)` with no gap or overlap.
2. Every transition's `after_slot` exists; its window lies inside the neighbouring slots.
3. Every `F` keeps its `raw` value; an out-of-vocabulary answer becomes `other` with the raw word, never a default.

Closed vocabularies (each has `other`): `TransitionType` (FilmCraft transition ids), `EffectType` (FilmCraft video-effect ids and `ec.*` EffectCraft ids), `TextAnim` (EffectCraft text-animator and transition preset ids), `BlendMode` (FilmCraft's 27, in its order), `MaskMode`, `Interp`, `CameraMove`, `Layout`, `OverlayKind`, `Role`, `TextRole`, `ShotSize`, `Media`, `LayerKind`. Lists in `ir.py`.

### Converter output (`backend/app/convert.py`)

`to_project(template, slots_only=False, preview=None) -> (project, report)`. `report` is a list of `{kind, id, value, start, end, reason}`, one row per part the converter did not draw (`reason`: `no writer: marker only`, `does not render`, `no box keys`, or the reader's own line for `unsupported`). `kind` and `id`: `transition` (id = `after_slot`), `transition_window`, `transition_param` (id = `<after_slot>:<param>`), `effect`, `effect_window`, `effect_param` (id = `<effect id>:<param>`), `overlay`, `layer`, `text` (no box keys), `text_preset` (id = `<text id>:in` or `:out`), `text_preset_timing` (drawn, but the preset runs its own length), slot fields `tiles`, `layout`, `speed`, `reverse`, `freeze`, `camera`, `camera_label` (id = slot id, or `<slot id>:<box>` for a tile), `unsupported` (id empty). `to_project(template, slots_only, preview, fill, effectcraft)`: `fill` is one moving clip under every slot; `effectcraft` is a folder for the clips `app/ec.py` renders. `rendered_label(template, report)` returns the template minus those rows: this is the label a training record trains on. `docs/capability.json` is a list of `{field, id, engine, scope, via, writes, renders, probe, note}` (`tools/capfile.py` reads and writes it): `renders` is true, false or null (not measured) and says whether the engine draws the field when it is written natively; `WRITERS` in `convert.py` says whether the converter writes it. `via: converter` rows are written by `tools/render_check.py` through the converter and are the only rows `convert.capability()`, the sampler and the vocabulary tests read; `via: raw` rows are written by `tools/engine_check.py` on an edited project and list what the engines draw that the converter does not write yet (`scope` is `in` or `out: <reason>`, `probe` the setting that made it visible). `via: sweep` rows (field `effect_param`, id `<effect>.<setting>` or `<effect>.<setting>=<option>`, engine `fc` or `ec`) say whether moving one setting by one far value changed the picture: `tools/render_check.py settings` writes the FilmCraft ones through the converter, `tools/ec_settings.py` the EffectCraft ones straight in EffectCraft; nothing reads them but `docs/vocabulary.json` (`tools/vocab_gen.py`: only rows a render showed drawing, with no `scope`, `via`, `writes` or `renders` columns, `{engine, field, id, probe?, spec?, drew?, drew_options?, why?, with?}`: `drew: false` marks a row no render showed drawing, `why` says what was tried (C11: it names the `re-sweep 2026-11-26` and every route tried), `with` is the companion setting that makes a setting show (EffectCraft or FilmCraft; `tools/ec_deps.py` and `tools/real_sweep.py` find it), `drew_options` (C11, a `choice` setting that has `<setting>=<item>` sweep rows) lists, in the setting's own option order, the items a render showed drawing, `[]` when none did; the sampler deals only those items, and `[]` or no key deals any). `via: spec` rows (field `param`, id `<effect>.<setting>`, 849 of them) say what each FilmCraft effect's settings are: `spec` is `{id, type, min, max, default, options}`, `renders` is null because nothing is measured; `tools/engine_inventory.py --write-params` rewrites them and `convert.effect_catalogue()` reads them. The key is `(field, id, engine)`; a converter row replaces a raw row with the same key.

## 4. Filesystem layout under `data/`

| Path | Content |
|---|---|
| `pve.db` | SQLite |
| `projects/<pid>/` | the upload until its proxy exists |
| `refs/<key>/` | proxy and IR files (section 2) |
| `mixkit/`, `vn/` | template-reader inputs and status table |

`data/` is gitignored.

## 5. Planned additions for the model path (not built)

Proposed; confirm before implementing.

| Item | Shape |
|---|---|
| `model_runs` table | `id, ref_key, stage (trial, pilot, whole, largest, prod), checkpoint, gate_threshold, chunks, kept_frames, total_frames, tokens, template (JSON), score (JSON), created` |
| Training sample record | JSON lines: `{reel_id, source: real|synthetic, frames[], gap_notes[], label: Template}` kept outside SQLite under `training/` |
| `conversion_reports` | per-reel list of items the converter could not build: `ref_key, item_id, reason` |
| `Template.v` bump | when the model JSON adds fields; keep the old `load` path working |

The model must emit `ir.Template` exactly. Do not invent a second schema.
