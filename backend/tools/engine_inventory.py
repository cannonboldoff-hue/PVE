"""List every effect and transition FilmCraft and EffectCraft ship, each tagged in or out of PVE's scope.

    .venv\\Scripts\\python -m tools.engine_inventory

FilmCraft is asked live (`filmcraft-cli exec effects.list detail=true`); EffectCraft's ids come from its generated
catalogue `effectcraft/docs/effects.md`. A row is {engine, kind, id, name, folder, scope, params}. Scope is "in" or
"out: <reason>"; an out id still gets a row downstream, so nothing is silently missing."""
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import get_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import export, ir  # noqa: E402
from tools import capfile  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
EC_CATALOGUE = ROOT / "effectcraft" / "docs" / "effects.md"
# FilmCraft: whole folders that never apply to a reel template (the reason is the row's scope).
OUT_FOLDERS = {
    "Obsolete": "obsolete: FilmCraft replaced it",
    "Legacy": "legacy: FilmCraft replaced it",
    "Immersive Video": "VR / 360 only",
    "Smart Tools": "needs analysis or tracking",
}
# 2026-11-25, at the user's request: these transitions are measured headless before they stay in or out (a render decides, not the name)
FORCE_IN = {"morph_cut", "motion_camera", "motion_tween", "shape_dissolve", "shape_flow"}
OUT_KINDS = {"Audio": "audio is never analysed or changed", "AudioTransition": "audio is never analysed or changed"}
# Single ids: analysis, tracking, segmentation or a burn-in of project data. A cutout stays a shot instruction.
OUT_IDS = {
    "warp_stabilizer": "needs tracking analysis", "auto_reframe": "needs subject analysis", "auto_align": "needs analysis",
    "logo_cutout": "segmentation model: not used",
    "timecode": "burns project data", "clip_name": "burns project data", "metadata_burnin": "burns project data",
    "motion": "intrinsic, measured through camera", "opacity": "intrinsic, measured through blend and opacity cases",
    "time_remap": "intrinsic, measured through speed cases",
    "graphic_text": "graphic layer, measured by the structural text cases", "graphic_shape": "graphic layer, measured by the structural shape cases",
    "ec.text.timecode": "burns project data", "ec.text.numbers": "counter, not a template look",
}
# EffectCraft: categories and name prefixes that never apply.
EC_OUT_PREFIX = {
    "ec.audio.": "audio is never analysed or changed", "ec.vr.": "VR / 360 only", "ec.obsolete.": "obsolete",
    "ec.control.": "expression control, draws nothing", "ec.3d.": "needs 3D scene channels",
    "ec.utility.facemeasurements": "needs face analysis", "ec.utility.facetrackpoints": "needs face analysis",
    "ec.perspective.cameratracker": "needs tracking analysis", "ec.distort.warpstabilizer": "needs tracking analysis",
    "ec.distort.rollingshutterrepair": "needs analysis", "ec.matte.rotobrush": "segmentation: not used",
    "ec.matte.objectmatte": "segmentation: not used",  # C11: the ec.channel. prefix ("needs a second layer") is gone: the shot itself is the second layer (ec.filter_ops)
    "ec.key.colorkey": "obsolete", "ec.key.luma": "obsolete", "ec.key.spill": "obsolete", "ec.blur.reduceflicker": "obsolete",
}


# C11 Q0: single settings that stay out although their effect is in. (effect, setting) -> why. The other five lumetri `*_on` switches are not here:
# they default to on and a template can turn a section off, so the Q1 sweep decides them.
OUT_PARAMS = {
    ("lumetri", "hsl_on"): "converter-owned: the converter turns it on itself when an hsl_ setting is written (convert.EFFECT_SWITCHES)",
    ("lumetri", "input_lut"): "a file path, no template form: the user's LUT comes from the lut field (convert.LUT_PARAMS)",
    ("lumetri", "look_lut"): "a file path, no template form: the user's LUT comes from the lut field (convert.LUT_PARAMS)",
    ("simple_text", "text"): "text has no template form here: the words are TextEvent.text",
    ("graphic_text", "name"): "a layer label, not a look",
    ("graphic_text", "text"): "the words are TextEvent.text, not a setting",
    ("graphic_text", "font_style"): "the font's own style name: text_style (bold, italic) writes it",
    ("graphic_shape", "name"): "a layer label, not a look",
}

VOCAB = set(get_args(ir.TransitionType)) | set(get_args(ir.EffectType))  # already in the model's vocabulary: never out


def scope_fc(e: dict) -> str:
    if e["id"] in VOCAB or e["id"] in FORCE_IN:
        return "in"
    if e["kind"] in OUT_KINDS:
        return "out: " + OUT_KINDS[e["kind"]]
    for part in (e["category"][:1] or []) + [e["folder"]]:  # Obsolete and Legacy sit in the category; VR and Smart Tools in the folder
        if part in OUT_FOLDERS:
            return "out: " + OUT_FOLDERS[part]
    if e["id"] in OUT_IDS:
        return "out: " + OUT_IDS[e["id"]]
    return "in"


def filmcraft() -> list[dict]:
    exe = export.filmcraft_cli()
    if exe is None:
        raise FileNotFoundError("tools-bin/filmcraft/*/filmcraft-cli.exe")
    out = subprocess.run([str(exe), "exec", "effects.list", "detail=true"], capture_output=True, text=True,
                         encoding="utf-8", timeout=120, check=True).stdout
    rows = []
    for e in json.loads(out):
        rows.append({"engine": "fc", "kind": e["kind"], "id": e["id"], "name": e["name"], "folder": e["folder"],
                     "scope": scope_fc(e), "params": e["paramInfo"]})
    return rows


def scope_ec(id_: str) -> str:
    for prefix, why in EC_OUT_PREFIX.items():
        if id_.startswith(prefix) or id_ == prefix:
            return "out: " + why
    return OUT_IDS.get(id_) and "out: " + OUT_IDS[id_] or "in"


def effectcraft(catalogue: Path = EC_CATALOGUE) -> list[dict]:
    """Rows from the catalogue's table lines: | Name | `ec.cat.id` | n params | GPU | 32 | Status |."""
    rows, folder = [], None
    for line in catalogue.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            folder = line[3:].strip()
        m = re.match(r"\|\s*(.+?)\s*\|\s*`(ec\.[\w.]+)`\s*\|\s*(\d+)\s*\|", line)
        if m:
            rows.append({"engine": "ec", "kind": "Video", "id": m[2], "name": m[1], "folder": folder,
                         "scope": scope_ec(m[2]), "params": int(m[3])})
    return rows


PARAM_KEYS = ("id", "type", "min", "max", "default", "options")  # what app/convert.py needs to write a setting; labels and units stay out


def param_catalogue(rows: list[dict] | None = None) -> dict[str, list[dict]]:
    """FilmCraft video-effect settings by effect id, as FilmCraft lists them."""
    return {r["id"]: [{k: p[k] for k in PARAM_KEYS if k in p} for p in r["params"]] for r in rows or filmcraft() if r["kind"] == "Video"}


def param_scope(effect: str, setting: str, scope: str) -> str:
    """A setting has its effect's scope, unless OUT_PARAMS names it. The graphic_text and graphic_shape effects are out as a whole (measured by the
    structural cases); their four unmatched settings get the finer reason. Any other effect that is out keeps its own."""
    named = (effect, setting) in OUT_PARAMS and (scope == "in" or effect.startswith("graphic_"))
    return "out: " + OUT_PARAMS[effect, setting] if named else scope


def rescope_params(rows: list[dict]) -> list[dict]:
    """The FilmCraft spec rows of `rows` with `param_scope` applied to the scope of their effect: a data-only pass, the CLI is not needed."""
    scopes = {r["id"]: r["scope"] for r in rows if r["engine"] == "fc" and r["field"] == "effect" and r["via"] != "spec"}
    out = []
    for r in rows:
        if r["via"] == "spec" and r["engine"] == "fc":
            fx, _, setting = r["id"].partition(".")
            out.append(r | {"scope": param_scope(fx, setting, scopes.get(fx, "in"))})
    return out


def spec_rows(rows: list[dict] | None = None) -> list[dict]:
    """One `via: spec` row per setting of each FilmCraft video effect: field "param", id "<effect>.<setting>", the setting's type, range,
    default and options in `spec`. They live in docs/capability.json so the converter and the prompt read one table; the converter
    reads them through convert.effect_catalogue and never needs the CLI. Nothing is measured, so renders is null."""
    rows = rows or filmcraft()  # one CLI call, not one per effect
    out = []
    for fx, params in param_catalogue(rows).items():
        scope = next(r["scope"] for r in rows if r["id"] == fx and r["kind"] == "Video")
        for p in params:
            assert "." not in fx and "." not in p["id"], (fx, p["id"])  # the row id is split on its first dot
            out.append({"field": "param", "id": f"{fx}.{p['id']}", "engine": "fc", "scope": param_scope(fx, p["id"], scope), "writes": False, "renders": None,
                        "probe": "", "note": "a setting: its type, range and options are in `spec`", "spec": p})
    return out


def write_params() -> int:
    """Rewrite every `via: spec` row of docs/capability.json from FilmCraft's own list; the other rows are kept."""
    rows = spec_rows(filmcraft())
    capfile.write(rows, "spec", drop=lambda r: r["engine"] == "fc")  # the ec spec rows are tools/ec_inventory.py's
    return len(rows)


def main() -> None:
    if "--rescope-params" in sys.argv:  # C11 Q0: OUT_PARAMS onto the rows already there, with no CLI call
        rows = rescope_params(capfile.read())
        capfile.write(rows, "spec", drop=lambda r: r["engine"] == "fc")
        print(f"{len(rows)} FilmCraft setting rows re-scoped in {capfile.PATH}")
        return
    if "--write-params" in sys.argv:
        print(f"{write_params()} setting rows written to {capfile.PATH}")
        return
    fc, ec = filmcraft(), effectcraft()
    for label, rows in (("FilmCraft", fc), ("EffectCraft", ec)):
        kinds = sorted({r["kind"] for r in rows})
        print(label, len(rows), "ids;", sum(r["scope"] == "in" for r in rows), "in scope")
        for k in kinds:
            sub = [r for r in rows if r["kind"] == k]
            print(f"  {k}: {len(sub)} ids, {sum(r['scope'] == 'in' for r in sub)} in scope")


if __name__ == "__main__":
    main()
