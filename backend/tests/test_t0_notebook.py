"""T0-Kaggle.ipynb: the trainer script it writes parses, carries docs/model-prompt.md's SYSTEM byte for byte, and picks the same
train reels every session, and refuses a resume whose settings changed (hand-built samples)."""
import ast
import json
import random

from app import chunk, config

NOTEBOOK = config.ROOT / "T0-Kaggle.ipynb"


def _script() -> str:
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    cells = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
    (src,) = [c for c in cells if c.startswith("%%writefile /kaggle/working/t0.py\n")]
    return src.split("\n", 1)[1]


def _literal(node) -> bool:
    try:
        ast.literal_eval(node)
        return True
    except ValueError:
        return False


def _functions(*names):
    """The script's own top-level constants and the named functions, run without its torch imports."""
    tree = ast.parse(_script())
    names_of = lambda t: [t] if isinstance(t, ast.Name) else list(t.elts) if isinstance(t, ast.Tuple) else [None]  # noqa: E731
    body = [n for n in tree.body if isinstance(n, ast.Assign)
            and all(isinstance(x, ast.Name) and x.id.isupper() for t in n.targets for x in names_of(t))
            and _literal(n.value)]
    body += [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = {"random": random}
    exec(compile(ast.Module(body=body, type_ignores=[]), "t0.py", "exec"), ns)
    return ns


def _pick():
    return _functions("pick")["pick"]


def test_script_system_is_the_prompt_file():
    tree = ast.parse(_script())
    (system,) = [n.value.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SYSTEM"]
    assert system == chunk.system_prompt()


def test_pick_is_stable_and_keeps_val():
    pick = _pick()
    xs = [{"reel_id": f"synth_{r}", "split": "val" if r % 10 == 0 else "train"} for r in range(1, 31) for _ in range(3)]
    tr, va = pick(xs, 5, 0)
    assert (tr, va) == pick(list(xs), 5, 0)  # same reels every session
    assert len({xs[i]["reel_id"] for i in tr}) == 5 and len(tr) == 15  # every chunk of a picked reel
    assert all(xs[i]["split"] == "train" for i in tr)
    assert [xs[i]["reel_id"] for i in va] == [r for r in ("synth_10", "synth_20", "synth_30") for _ in range(3)]
    assert len(pick(xs, 100, 0)[0]) == 27 * 3  # asking for more reels than there are takes them all


def test_frames_are_found_across_the_two_datasets(tmp_path):
    from pathlib import Path
    import os
    ns = _functions("find", "chunks_samples", "frame_dirs", "listing", "has_frame", "frame_path")
    ns.update(INPUT=tmp_path, Path=Path, os=os)
    frames, chunks = tmp_path / "datasets" / "u" / "pve-t0", tmp_path / "datasets" / "u" / "pve-t0-chunks"  # pve-t0 version 2's layout
    for d, n in ((frames / "frames" / "synth_1", 0), (frames / "frames" / "synth_7", 0), (chunks / "frames_extra" / "synth_1", 5)):
        d.mkdir(parents=True)
        (d / f"{n}.jpg").write_bytes(b"jpg")
    (frames / "samples.jsonl").write_text("")  # version 2's older chunks: not used
    (chunks / "samples.jsonl").write_text("")
    assert ns["chunks_samples"]() == [chunks / "samples.jsonl"]
    assert set(ns["frame_dirs"]()) == {"synth_1", "synth_7"}
    assert ns["frame_path"]({"reel_id": "synth_1"}, 0) == frames / "frames" / "synth_1" / "0.jpg"
    assert ns["frame_path"]({"reel_id": "synth_1"}, 5) == chunks / "frames_extra" / "synth_1" / "5.jpg"  # a new chunk start
    assert ns["has_frame"]({"reel_id": "synth_1"}, 5) and not ns["has_frame"]({"reel_id": "synth_7"}, 5)


def test_resume_refuses_changed_settings():
    ns = _functions("run_key", "resume_problems")
    saved = ns["run_key"](18_660, 2)
    assert ns["resume_problems"](saved, ns["run_key"](18_660, 2)) == []
    assert ns["resume_problems"](saved, ns["run_key"](18_660, 1)) == ["world_size: checkpoint 2, now 1"]
    assert ns["resume_problems"](saved, ns["run_key"](18_000, 2)) == ["train_chunks: checkpoint 18660, now 18000"]  # MAX_LEN or the data changed
    assert ns["resume_problems"]({}, saved)  # a checkpoint without the file's keys never passes
    assert ns["SAVE_STEPS"] == 25
