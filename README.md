# PVE: reference Reel to editable template

Upload a reference Reel. A frame gate drops unchanged frames, a fine-tuned Qwen3-VL reads the rest and returns one template JSON (`backend/app/ir.py`), and a converter builds an editable FilmCraft / EffectCraft project with a solid-colour canvas per slot. The user drops their own footage onto the canvases. The reference's audio is kept unchanged.

The model and converter are not built yet; the web app today uploads a reference and prepares its 544 x 960, 30 fps proxy. Architecture page: https://claude.ai/artifact/TAGSMnSadw1oRCTHZBRm7y

## Docs
| File | What it holds |
|---|---|
| [`docs/PRD.md`](docs/PRD.md) | goals, requirements, model plan, open items |
| [`docs/App-Flow.md`](docs/App-Flow.md) | project states and the step-by-step flow |
| [`docs/Backend-Schema.md`](docs/Backend-Schema.md) | SQLite tables, IR files, models |
| [`docs/Security.md`](docs/Security.md) | threats, controls, legal notes |
| [`docs/UI-UX-Brief.md`](docs/UI-UX-Brief.md) | the upload page |
| [`docs/Implementation-Plan.md`](docs/Implementation-Plan.md) | next milestones |
| [`docs/model-prompt.md`](docs/model-prompt.md) | the one prompt the model is trained and run with |
| [`docs/mvp-plan.md`](docs/mvp-plan.md) | historical record of the removed M0 to M12 pipeline |
| [`CLAUDE.md`](CLAUDE.md) | rules for Claude working in this repo |
| [`TODO.md`](TODO.md) | prioritised tasks |

## Setup
1. Install FFmpeg: `winget install Gyan.FFmpeg` (decode and normalise only).
2. Backend: `cd backend && python -m venv .venv && .venv\Scripts\pip install -r requirements.txt`
3. Frontend: `cd frontend && npm install && npm run build`
4. Run: `cd backend && .venv\Scripts\uvicorn app.main:app --port 8787` and open http://127.0.0.1:8787
   (dev: `npm run dev` in `frontend`, proxies `/api` to port 8787)

Tests: `cd backend && .venv\Scripts\python -m pytest -q`.

## Notes
- `data/` holds SQLite, per-reference proxies (`data/refs/<key>/`) and the template-reader inputs (`data/mixkit`, `data/vn`). The uploaded reference is deleted once its proxy exists.
- Stage durations are logged to the `project_events` table.
- Template-reader tools (`backend/tools/`): `app_readers` turns Premiere, After Effects and VN project files into template JSON labels, `filmcraft_bridge` batch-runs the converter (`app/convert.py`) to write them as `.fcproj` with a loss report, `render_pairs` renders Mixkit templates through `effectcraft-cli`.
