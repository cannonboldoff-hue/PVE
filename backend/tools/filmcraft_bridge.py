"""Batch CLI over the shared core (app/convert.py): PVE template JSON (the labels) -> FilmCraft project (.fcproj), to check labels by eye.

    .venv\\Scripts\\python -m tools.filmcraft_bridge                    # every data/mixkit/*/<slug>/labels/template.json
    .venv\\Scripts\\python -m tools.filmcraft_bridge path/to/<slug> ...  # only these

Writes <slug>/labels/template.fcproj and <slug>/labels/report.json (what the converter did not draw). The layout of the
sequence and the rules for what is drawn are in app/convert.py."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import convert, ir  # noqa: E402

MIXKIT = Path(__file__).resolve().parents[2] / "data" / "mixkit"


def run(folder: Path) -> str:
    f = folder / "labels" / "template.json"
    if not f.exists():
        return "skipped: no labels/template.json (run tools.app_readers first)"
    t = ir.Template.model_validate(json.loads(f.read_text(encoding="utf-8")))
    proj, report = convert.to_project(t, preview=folder / "preview.mp4")
    out = folder / "labels" / "template.fcproj"
    out.write_text(json.dumps(proj, separators=(",", ":")), encoding="utf-8")
    (folder / "labels" / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    seq = next(v for v in proj["items"].values() if "Sequence" in v["kind"])["kind"]["Sequence"]
    return f"ok: {out.name}, {len(seq['video_tracks'])} tracks, {len(seq['markers'])} markers, {len(report)} not drawn"


def main():
    folders = [Path(a) for a in sys.argv[1:]] or sorted(p.parent.parent for p in MIXKIT.glob("*/*/labels/template.json"))
    for f in folders:
        try:
            print(f"{f.name}: {run(f)}")
        except Exception as e:  # one bad template must not stop the batch
            print(f"{f.name}: FAILED {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
