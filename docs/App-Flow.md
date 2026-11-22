# PVE App Flow

How a reference Reel moves through the product. Rewritten 2026-11-18 after the old pipeline (chat, brief, clip matching, render) was removed. Sections 1 to 3 describe what is built; section 4 is planned.

## 1. Surfaces

- **Upload page** (`frontend/src/App.tsx`): an upload button, a list of projects with their status, a download link for the finished `.fcproj`.
- **Backend** (`backend/app`): FastAPI on port 8787, SQLite in `data/pve.db`, files under `data/`.

## 2. Project status

Stored in `projects.status`.

```
ingesting -> awaiting_model -> ready
(any status -> failed)
```

| Status | Meaning |
|---|---|
| `ingesting` | the upload is being fingerprinted and normalised to a 544 x 960, 30 fps, video-only proxy |
| `awaiting_model` | proxy ready; no template model is wired in yet (milestones F1 to T0) |
| `ready` | a template exists and the converter wrote `fcproj_path` |
| `failed` | `error` holds the reason |

## 3. Built flow

| # | User does | System does |
|---|---|---|
| 1 | Clicks Upload and picks a video | `POST /api/projects` stores the file under `data/projects/<id>/` and starts ingest |
| 2 | Waits | `ingest.ingest`: fingerprint, proxy and `audio.wav` (stored, never analysed) under `data/refs/<key>/`, `ir/source.json`; the upload is deleted; status becomes `awaiting_model` |
| 3 | Deletes a project | `DELETE /api/projects/{id}` removes the row and the upload (the proxy stays, keyed by fingerprint) |

`GET /api/projects/{id}/fcproj` returns 404 until the converter exists.

## 4. Planned model path

```
reference reel
  -> frame gate        30 fps, 544x960; keep changed frames (+ both sides of each change)
  -> chunker           only if over about 240k tokens; split at calm points, 1 s overlap
  -> Qwen3-VL          gated frames + gap notes -> template JSON per chunk (docs/model-prompt.md)
  -> join              absolute frame numbers, dedupe overlap, check slots tile 0..n
  -> validator         ir.Template schema check
  -> converter         FilmCraft / EffectCraft project, solid-colour canvas per slot, loss report
```

## 5. Template-reader side flow (offline, developer)

```
mixkit/prproj/VN folders -> backend/tools/app_readers.py (+ effectcraft_import.py for .aep)
                         -> labels (PVE template JSON)
                         -> backend/app/convert.py (batch: tools/filmcraft_bridge.py) -> .fcproj + loss report
```

`.vnt` archives are encrypted and are not read. Unpacked VN folders come from the app itself. Status table: `data/mixkit/STATUS.md`.

## 6. Training-data side flow (offline, developer)

Real reels: reader labels (above). Synthetic reels: a random `ir.Template` is written as a FilmCraft project over stock footage and rendered with `filmcraft-cli export` (D1). Gold reels are the test set only.
