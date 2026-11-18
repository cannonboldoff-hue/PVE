# PVE UI and UX Brief

For whoever designs or extends the front end. Based on `frontend/src` (React 18, Vite, plain CSS in `styles.css`). Rewritten 2026-11-18 after the chat UI was removed; the page today is an upload shell.

## 1. Principles

1. **One page, one job.** Upload a reference, see where it is, download the project file.
2. **Honest about loss.** Once the converter exists, whatever it could not build is shown from its loss report, not hidden. Low-confidence fields are asked, not guessed.
3. **Frames, not guesses.** Timing is shown in seconds for people, stored in frames. Never show raw frame numbers unless the user opens details.
4. **No audio controls.** The output uses the reference's audio. Do not add a music picker.

## 2. Users and context

Creators editing on a laptop, often with the reference Reel open on their phone. Familiar with CapCut, VN, InShot; not with timelines or frame counts. They want an editable project with a placeholder per shot, not an explanation of the template.

## 3. Layout (exists today)

```
+---------------------------------------------+
| PVE                                         |
| [ Upload reference reel ]                   |
| error banner (when a request fails)         |
| ---------------------------------------     |
| reel.mp4   Prepared, waiting for the model  |
|            544 frames           [Download] x |
+---------------------------------------------+
```

- One centred column, 720 px at most, 16 px side padding.
- The list polls every 2 s while any project is `ingesting`.
- Status text comes from `LABEL` in `App.tsx`; the download link shows only when `fcproj_path` is set.

## 3.1 Visual tokens (`styles.css`)

- Colours: `--bg, --fg, --muted, --line, --accent #2563eb`. Light and dark via `prefers-color-scheme`.
- Type: system UI, 15 px base, 1.5 line height. Radius 8 px controls.

## 4. Planned (with the converter)

- A report view per project: the converter's dropped fields, each with its reason, and the low-confidence fields with Accept / Edit.
- Progress for the model run (chunk n of m).

## 5. Accessibility

- Keyboard: the upload control is a labelled file input; the delete control is a button with a title.
- Status is always text, never colour alone.
- Respect `prefers-color-scheme`; keep contrast at AA or better in both themes.
