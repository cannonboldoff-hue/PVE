"""Find the companion that makes a `drew: false` EffectCraft setting show, so the sampler can write the two together (C10).

A setting that draws nothing on its own often needs another setting switched on (a bool, one option of a choice). The model sees a
reel where that setting changed and nothing else explains it, so it learns to write the setting at random. With a companion dealt next
to it, the pixels carry the cause. This tool tries every other bool flip and every other choice option of the same effect as the
companion, renders the companion alone and the companion plus the setting at its far value, and keeps the first pair that differs.

    .venv\\Scripts\\python -m tools.ec_deps [-j 3] [--only ec.x.y,...] [--write]

Output (with --write): a `with` field on the setting's row in docs/vocabulary.json, {"<companion path>": value}, the value in template form (a bool, or an
option's name for a choice), which is what tools/synth_vocab.py writes beside the setting. Only `with` is set; no row is added or removed.
`--migrate` (once, 2026-11-26) moved the entries of the old docs/companions.json onto their rows and deleted that file.
A row with no companion found is simply absent: it stays `drew: false` and is dealt as before. "Not found" says "no single companion
with these values showed it", not "cannot draw"."""
import json
import re
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec  # noqa: E402
from tools import ec_settings as es  # noqa: E402
from tools import engine_check as chk  # noqa: E402
from tools import render_check as rc  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
VOCAB = ROOT / "docs" / "vocabulary.json"
OLD_COMPANIONS = ROOT / "docs" / "companions.json"  # only for --migrate
MAX_COMPANIONS = 12  # companions tried per effect: each costs one render per row tried, so a wide effect is capped (the bools first, then choice options)


def flat_rows() -> dict[str, list[str]]:
    """effect -> the setting paths of its `drew: false` EffectCraft `param` rows in the vocabulary."""
    out: dict[str, list[str]] = defaultdict(list)
    for r in json.loads(VOCAB.read_text(encoding="utf-8")):
        if r["engine"] == "ec" and r["field"] == "param" and r.get("drew") is False and "spec" in r:
            sid = r["spec"]["id"]
            out[r["id"][: -len(sid) - 1]].append(sid)
    return out


def stem(path: str) -> str:
    """The first word of a setting's path: `l2` for `l2_major`, `light` for `light/intensity`."""
    return path.replace("/", "_").split("_")[0]


def companions(settings: dict[str, dict], path: str) -> list[tuple[str, object]]:
    """(setting path, value) of each other bool flip and each other choice option of the effect: what might switch `path` on. The ones that share
    the setting's first word come first (`l2_type` for `l2_major`), so the cap does not cut the likeliest switch (C11); otherwise bools, then choices."""
    bools, choices = [], []
    for p, s in settings.items():
        if p == path:
            continue
        kind, d = s["type"], s.get("default")
        if kind == "bool" and isinstance(d, bool):
            bools.append((p, not d))
        elif kind == "choice" and isinstance(d, int) and 1 < len(s.get("options", [])) <= es.MAX_OPTIONS:
            choices += [(p, i) for i in range(len(s["options"])) if i != d]
    return sorted(bools + choices, key=lambda c: stem(c[0]) != stem(path))[:MAX_COMPANIONS]  # sorted is stable: a tie keeps bools before choices


def find(path: str, values: list, cands: list[tuple[str, object]], shows: Callable[[str, object, str, object], bool]) -> dict | None:
    """The first companion (and value of the setting) for which `shows(companion path, companion value, path, value)` says the setting changes the picture."""
    for cp, cv in cands:
        for v in values:
            if shows(cp, cv, path, v):
                return {"with": {cp: cv}, "value": v}
    return None


def make_shows(effect: str, work: Path, fill: Path) -> Callable[[str, object, str, object], bool]:
    """A `shows` that renders in EffectCraft: the companion alone against the companion plus the setting."""
    ops = es.base_ops(effect, fill)
    alone: dict[tuple[str, str], object] = {}

    def shows(cp: str, cv: object, path: str, value: object) -> bool:
        key = (cp, json.dumps(cv))
        if key not in alone:
            ops_c = es.with_setting(ops, cp, cv)
            mov = work / ec._name(ops_c, chk.EC_FRAMES)
            alone[key] = rc.decode_rgba(mov) if ec._run(ops_c, mov) else None
        base = alone[key]
        if base is None:
            return False
        ops_cr = es.with_setting(es.with_setting(ops, cp, cv), path, value)
        out = work / ec._name(ops_cr, chk.EC_FRAMES)
        if not ec._run(ops_cr, out):
            return False
        try:
            d = rc.diff(rc.decode_rgba(out), base)
        except Exception:
            return False
        return (float(d.max()) if len(d) else 0.0) > rc.CHANGED

    return shows


def far_values(s: dict, path: str) -> list:
    """The values tried for a setting: ec_settings' first value, then its `more_values`."""
    first = [v for _, p, v in es.candidates({path: s}) if p == path]
    return first + es.more_values(s, first[0] if first else None)


def measure_effect(effect: str, paths: list[str], work: Path, fill: Path) -> dict[str, dict]:
    cat = ec.catalogue().get(effect, {})
    shows, out = make_shows(effect, work, fill), {}
    for path in paths:
        if path not in cat:
            continue
        hit = find(path, far_values(cat[path], path), companions(cat, path), shows)
        if hit:
            (cp, cv), = hit["with"].items()
            out[f"{effect}.{path}"] = {"with": {cp: cat[cp]["options"][cv] if cat[cp]["type"] == "choice" else cv}}
    return out


NOTE = re.compile(r"shows once (\S+?)=(.+?) is set \(companion")  # the sentence tools/real_sweep.py puts in a sweep row's note when a companion made the setting show


def from_notes(table: list[dict]) -> dict[str, dict]:
    """`<effect>.<setting>` -> {"with": {companion: value}} read back from the notes of the table's sweep rows. A sweep finds the companion before the setting
    has a vocabulary row (`vocab_gen --add` comes after), and `attach` never adds a row, so the note is where the finding waits (C11)."""
    out = {}
    for r in table:
        m = NOTE.search(r["note"]) if r["via"] == "sweep" else None
        if m:
            out[r["id"]] = {"with": {m[1]: {"True": True, "False": False}.get(m[2], m[2])}}  # a bool, or an option's name
    return out


def read() -> dict[str, dict]:
    """`<effect>.<setting>` -> {"with": {...}} for the vocabulary rows that carry one."""
    return {r["id"]: {"with": r["with"]} for r in json.loads(VOCAB.read_text(encoding="utf-8")) if r.get("with")}


def attach(vocab: list[dict], found: dict[str, dict], only_flat: bool = True) -> list[dict]:
    """`vocab` with `with` set on the rows named in `found` ({id: {"with": ...}}). Never adds or removes a row. A row that draws on its own
    (no `drew: false`) is left alone when only_flat: its companion would be a stale hint."""
    out = []
    for r in vocab:
        r = dict(r)
        if r["id"] in found and r["field"] == "param" and (r.get("drew") is False or not only_flat):  # an ec or an fc row: the ids never collide (ec.*)
            r["with"] = found[r["id"]]["with"]
        out.append(r)
    return out


def save(found: dict[str, dict]) -> None:
    VOCAB.write_text(json.dumps(attach(json.loads(VOCAB.read_text(encoding="utf-8")), found, only_flat=False), indent=1, ensure_ascii=False) + chr(10), encoding="utf-8")


def main() -> None:
    args = sys.argv[1:]
    if "--migrate" in args:  # once: the old file's entries onto the rows that still draw nothing alone, then the file goes
        old = json.loads(OLD_COMPANIONS.read_text(encoding="utf-8"))
        vocab = attach(json.loads(VOCAB.read_text(encoding="utf-8")), old)
        VOCAB.write_text(json.dumps(vocab, indent=1, ensure_ascii=False) + chr(10), encoding="utf-8")
        OLD_COMPANIONS.unlink()
        print(f"{sum(1 for v in vocab if v.get('with'))} of {len(old)} entries kept (a row that draws alone needs none); {OLD_COMPANIONS.name} deleted")
        return
    if "--from-notes" in args:  # no render: the companions the sweeps already found, onto the rows that are flat alone
        from tools import capfile  # noqa: PLC0415
        found = from_notes(capfile.read())
        before = read()
        vocab = attach(json.loads(VOCAB.read_text(encoding="utf-8")), found | before)  # only a row that draws nothing alone; a companion already on a row stays
        VOCAB.write_text(json.dumps(vocab, indent=1, ensure_ascii=False) + chr(10), encoding="utf-8")
        print(f"{len(read()) - len(before)} rows gained a companion ({len(found)} in the notes)")
        return
    jobs = int(args[args.index("-j") + 1]) if "-j" in args else 3
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    todo = {e: p for e, p in flat_rows().items() if not only or e in only}
    root = Path(tempfile.mkdtemp(prefix="ec_deps_"))
    fill = rc.fill_clip(root)
    found = read()
    with ThreadPoolExecutor(jobs) as ex:
        futures = {ex.submit(measure_effect, e, p, root / f"d_{i}", fill): e for i, (e, p) in enumerate(todo.items())}
        for n, f in enumerate(as_completed(futures), 1):
            got = f.result()
            found.update(got)
            if "--write" in args and got:  # one effect at a time, so a stopped run keeps what it found
                save(found)
            print(f"{n}/{len(todo)} {futures[f]}: {len(got)} of {len(todo[futures[f]])} rows found a companion", flush=True)
    print(f"{len(found)} rows with a companion in total")


if __name__ == "__main__":
    main()
