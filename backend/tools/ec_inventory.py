"""EffectCraft's settings per effect, read from the engine, as `via: spec` rows (engine "ec") of docs/capability.json.

    .venv\\Scripts\\python -m tools.ec_inventory [--write] [-j 4]

EffectCraft has no command that lists settings, so each effect is applied to a solid in a saved project and `props --flat --json`
reads the layer's property tree: the paths under `effects/#1/` are the settings, with a type, a default and, for an enum, its options.
Unlike FilmCraft, no range is given for a number: a row's `spec` has none, so a template value is not clamped (see ec.valid).
Row: field "param", id "<effect>.<path under effects/#1/>", spec {id, type, default, options?}, scope "in", renders null."""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec  # noqa: E402
from tools import capfile  # noqa: E402

PREFIX = "effects/#1/"
TYPES = {"scalar": "float", "enum": "choice", "bool": "bool", "color": "color", "vec2": "point2", "vec3": "point3"}  # others are not settings a template can write
SKIP_PATHS = ("effects/#1/enabled",)  # engine plumbing, not a look


def settings(effect: str, work: Path) -> list[dict]:
    """The settings of one effect: [{id (path), type, default, options?}]; empty when EffectCraft cannot make the project."""
    exe = ec.cli()
    proj = work / (effect.replace(".", "_") + ".ecproj")
    args = [str(exe), "run", "comp.new", json.dumps({"name": "Main", "width": 270, "height": 480, "frameRate": 30, "duration": 1}),
            "layer.newSolid", json.dumps({"color": "#000000"}), "effect.apply", json.dumps({"effect": effect}), "--save-as", str(proj)]
    try:
        if subprocess.run(args, capture_output=True, text=True, timeout=ec.TIMEOUT).returncode:
            return []
        out = subprocess.run([str(exe), "props", "Main", "1", "--flat", "--json", str(proj)], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=ec.TIMEOUT).stdout
        props = json.loads(out)["properties"]
    except (subprocess.SubprocessError, OSError, ValueError, KeyError):
        return []
    found = []
    for p in props:
        path, kind = p.get("path", ""), TYPES.get(p.get("type", ""))
        if not path.startswith(PREFIX) or path in SKIP_PATHS or kind is None:
            continue
        s = {"id": path[len(PREFIX):], "type": kind, "default": p.get("value")}
        if kind == "choice":
            s["options"] = [o["label"] for o in sorted(p.get("options", []), key=lambda o: o["value"])]
        found.append(s)
    return found


PICKER = "out: picker plumbing, set by ec.filter_ops"  # the enum beside a `layer` picker: ec.filter_ops points the picker at the shot, no template field names the enum


ONE_OPTION = "out: an enum with one option: there is nothing to change it to"
PROGRESS_OUT = "out: the progress setting of a transition: the converter keys it over the window (ec.PROGRESS)"


def scope_of(effect: str, spec: dict, scopes: dict[str, str], named: frozenset[str] = frozenset()) -> str:
    """A setting's scope is its effect's (an unknown effect is in), except an empty-option enum of an in-scope effect that has a layer picker.
    A setting in `named` (a row of docs/vocabulary.json, the authority) is never taken out here: the sweep decides it."""
    scope = scopes.get(effect, "in")
    if scope == "in" and spec["id"] == ec.PROGRESS.get(effect, ("",))[0]:
        return PROGRESS_OUT
    if scope == "in" and spec["type"] == "choice" and not spec.get("options") and effect in ec.layer_params() and f"{effect}.{spec['id']}" not in named:
        return PICKER
    if scope == "in" and spec["type"] == "choice" and len(spec.get("options", [])) == 1 and f"{effect}.{spec['id']}" not in named:
        return ONE_OPTION
    return scope


def effect_scopes(rows: list[dict]) -> dict[str, str]:
    """{effect id: scope} of the EffectCraft effect rows of the table."""
    return {r["id"]: r["scope"] for r in rows if r["engine"] == "ec" and r["field"] == "effect" and r["via"] != "spec"}


def vocabulary_ids() -> frozenset[str]:
    path = capfile.PATH.with_name("vocabulary.json")
    return frozenset(r["id"] for r in json.loads(path.read_text(encoding="utf-8")) if r["engine"] == "ec") if path.exists() else frozenset()


def spec_rows(by_effect: dict[str, list[dict]], scopes: dict[str, str] | None = None) -> list[dict]:
    scopes, named = scopes or {}, vocabulary_ids()
    return [{"field": "param", "id": f"{e}.{s['id']}", "engine": "ec", "scope": scope_of(e, s, scopes, named), "via": "spec", "writes": False, "renders": None, "probe": "",
             "note": "a setting: its type, default and options are in `spec`; EffectCraft lists no range", "spec": s}
            for e, ss in by_effect.items() for s in ss]


def rescope(rows: list[dict]) -> list[dict]:
    """The EffectCraft spec rows of `rows` with the scope `scope_of` gives them (the engine is not needed: type, options and the id are in the row)."""
    scopes, named = effect_scopes(rows), vocabulary_ids()
    return [r | {"scope": scope_of(r["id"][: -len(r["spec"]["id"]) - 1], r["spec"], scopes, named)} for r in rows if r["via"] == "spec" and r["engine"] == "ec"]


def main() -> None:
    args = sys.argv[1:]
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 4
    table = capfile.read()
    if "--rescope" in args:  # C11 Q0: fix the scope of the rows already there, with no engine call
        rows = rescope(table)
        print(f"{len(rows)} EffectCraft spec rows; {sum(r['scope'] == 'in' for r in rows)} in scope, {sum(r['scope'] == PICKER for r in rows)} picker plumbing")
        if "--write" in args:
            capfile.write(rows, "spec", drop=lambda r: r["engine"] == "ec")
            print(f"wrote {len(rows)} rows")
        return
    scopes = effect_scopes(table)
    had = {r["id"][: -len(r["spec"]["id"]) - 1] for r in table if r["via"] == "spec" and r["engine"] == "ec"}  # an effect tagged out after its first inventory keeps its rows
    ids = [i for i, s in scopes.items() if s == "in"]
    also = set(args[args.index("--also") + 1].split(",")) if "--also" in args else set()  # effects to inventory that the table does not hold in scope yet (C11: the 13 ec.channel.*)
    ids = sorted(set(ids) | had | set(ec.FILTERS) | set(ec.GENERATORS) | also)
    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(jobs) as ex:
        found = dict(zip(ids, ex.map(lambda i: settings(i, Path(d)), ids)))
    rows = spec_rows(found, scopes)
    kinds = {}
    for r in rows:
        kinds[r["spec"]["type"]] = kinds.get(r["spec"]["type"], 0) + 1
    print(f"{len(ids)} effects, {sum(bool(v) for v in found.values())} with settings, {len(rows)} settings: {kinds}")
    print("no settings:", [i for i, v in found.items() if not v][:20])
    if "--write" in args:
        capfile.write(rows, "spec", drop=lambda r: r["engine"] == "ec")  # an FilmCraft spec row is never dropped here
        print(f"wrote {len(rows)} rows")


if __name__ == "__main__":
    main()
