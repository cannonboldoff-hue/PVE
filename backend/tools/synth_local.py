"""D1 on this laptop: Syntatic.ipynb's media, plan and render steps (sections 6 to 9), with one render job per GPU.

    .venv\\Scripts\\python -m tools.synth_local [--reels 1000] [--limit-shards N]

Measured 2026-11-27 on the smoke reel: RTX 2050 alone 147 s, Intel UHD alone 100 s, both at once 171 s for two reels. The CPU is the bottleneck,
so the run takes CPU_THREADS of the 12 threads at below-normal priority (the engines, launched as child processes, inherit both).
Output goes to data/synth_d1 (gitignored): media/, media_index.jsonl, plan.jsonl, manifest.jsonl, shards/shard_NNN.tar (100 reels each).
Every step resumes: a rerun skips finished reels; one shard (100 reels) is the most a crash loses. HF_TOKEN comes from .env.
OpenVid-1M is research and non-commercial (docs/Security.md 4.2): training use is the user's accepted risk."""
import argparse
import collections
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
import threading
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from functools import lru_cache
from itertools import islice
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, export, ir  # noqa: E402  (config loads .env: HF_TOKEN)
from tools import synth_pairs as sp, synth_real as sy, synth_reels as sr, synth_vocab as sv  # noqa: E402

OUT = config.DATA / "synth_d1"
SHARD = 100  # reels per tar shard: the most work a crash can lose
EXTRA_SHARDS = (9,)  # shard numbers taken by batches from elsewhere: shard_009 is the 100 reels of training/synthetic, reels 901 to 1000 (the user, 2026-11-28: swapped from shard_003); the run's own batches skip them
ROUND = 10  # reels per round of synth_reels.build
GPUS = ("low", "high", "low", "high")  # WGPU_POWER_PREF of each render job. Without effects (2026-11-28): one job 34 s a reel; two 61 s and four 58 s while each extra job had an empty text-clip cache. All jobs now share the warm one (ec_dir)
CPU_THREADS = 12  # all 12 logical processors (the user, 2026-11-28); below-normal priority keeps other programs first. 9 held it to 75 %, 11 to 92 %
CLIPS_WANTED, PHOTOS_WANTED = 1500, 500  # part 100 ran out at 500 stills (2026-11-28); at the quota media() returns at once, so a restart never fetches the deleted zip again
PART = 100  # the one OpenVid zip used (about 18 GB): no topics, no dedup (the user, 2026-11-27: the fills are stand-ins for the user's shots)
CONVERT_JOBS = 3  # clips converted at once (NVENC encodes, CPU decodes)
EFFECTS = False  # the user, 2026-11-27: the model does not learn effects yet; templates keep cuts, transitions, text, overlays, speed, camera, layout
EFFECT_FIELDS = ("effect", "effect_strength", "effect_param", "param", "key", "lut", "keyed_param")  # vocabulary fields that are effects (param: effect settings)
REPO = "nkp37/OpenVid-1M"
N_PHOTO_SLOTS = 3
PANDA = re.compile(r"^[\w-]{11}_\d+_\d+to\d+\.mp4$")  # Panda-70M's (YouTube) file name shape; recorded as a source hint


MODE = "d1"
REAL_REELS = 600  # the user, 2026-11-30 (T0b): the plan said 800


FIRST = int(os.environ.get("PVE_SYNTH_FIRST", 0))  # plan numbers start here: a later real batch (T0c) takes reels 600 on, so no key repeats T0b's real_1 to real_600


def use_mode(mode: str, out: str | None = None) -> None:
    """d1: the coverage dealer, no effects, data/synth_d1. real: tools.synth_real, effects on, data/synth_d2. pairs: tools.synth_pairs (T0c),
    one short clip with one edit and its plain twin, effects on, data/synth_d3. The mode goes into the environment too: each render
    job is a new process that imports this module again."""
    global MODE, OUT, EFFECTS
    MODE = os.environ["PVE_SYNTH_MODE"] = mode
    if out:
        os.environ["PVE_SYNTH_OUT"] = out  # `out` names another folder under data/ (a later batch must not touch T0b's synth_d2)
    OUT, EFFECTS = config.DATA / (out or {"real": "synth_d2", "pairs": "synth_d3"}.get(mode, "synth_d1")), mode in ("real", "pairs")


def frozen(f: Path, out: Path) -> Path:
    """A still clip made again from its first frame. D1's stills drift in slowly (synth_reels.normalise), which in a real reel would be a
    camera move that no label names."""
    if not out.exists():
        tmp = out.with_suffix(".part.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-vf", f"loop=loop=-1:size=1:start=0,setpts=N/30/TB", "-frames:v",
                        str(sr.SOURCE_SECONDS * 30), "-an", "-c:v", "h264_nvenc", "-pix_fmt", "yuv420p", str(tmp)], check=True, timeout=300)
        tmp.replace(out)
    return out


def real_media() -> list[dict]:
    """The D1 fill pool for real mode: videos as they are, stills frozen into data/synth_d2/media. Nothing is downloaded."""
    pool = [e for e in jsonl(config.DATA / "synth_d1" / "media_index.jsonl") if Path(e["path"]).exists()]
    assert pool, "no fill pool: data/synth_d1/media is missing (run the d1 media step first)"
    mdir = config.DATA / "synth_d2" / "media"  # the stills T0b's real mode froze: every real and pairs batch reuses them
    mdir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(CONVERT_JOBS) as ex:
        return list(ex.map(lambda e: e if e["kind"] == "video" else {**e, "path": str(frozen(Path(e["path"]), mdir / Path(e["path"]).name))}, pool))


def cap_cpu() -> None:
    """At most CPU_THREADS logical processors, below-normal priority; child processes inherit both on Windows."""
    if os.name == "nt":
        import ctypes  # noqa: PLC0415
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p  # a 64-bit handle: the default int return cuts it and the calls fail silently
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        h = k.GetCurrentProcess()
        ok = k.SetProcessAffinityMask(h, (1 << CPU_THREADS) - 1) and k.SetPriorityClass(h, 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        assert ok, f"CPU cap failed (Windows error {k.GetLastError()})"


def jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()] if p.exists() else []


def media(index: list[dict]) -> list[dict]:
    """Section 6, cut down (the user, 2026-11-27): 12 s 544x960 30 fps clips and stills from OpenVid part PART only, in a fixed shuffled order.
    No topics and no duplicate check: the fills stand in for the user's shots, and reels reuse them. The zip is deleted once the quota is met."""
    from huggingface_hub import hf_hub_download  # noqa: PLC0415
    mdir, raw, idx = OUT / "media", OUT / "raw", OUT / "media_index.jsonl"
    mdir.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)
    index = [e for e in index if Path(e["path"]).exists()]
    count = lambda k: sum(e["kind"] == k for e in index)  # noqa: E731
    if count("video") >= CLIPS_WANTED and count("photo") >= PHOTOS_WANTED:
        return index
    zp = Path(hf_hub_download(REPO, f"OpenVid_part{PART}.zip", repo_type="dataset", local_dir=str(OUT / "dl")))
    lock = threading.Lock()  # one reader of the zip at a time
    with zipfile.ZipFile(zp) as z:
        have = {e["source_file"] for e in index}
        names = [n for n in sorted(z.namelist()) if n.lower().endswith(".mp4") and Path(n).name not in have]
        random.Random(PART).shuffle(names)  # a spread over the whole part, the same order every run
        it = iter(names)

        def clip(job: tuple[str, str]) -> dict | None:
            kind, name = job
            vid = Path(name).name
            iid = f"{'ph' if kind == 'photo' else 'v'}_{Path(vid).stem}"
            src, frame = raw / vid, raw / f"{iid}.jpg"
            with lock:
                src.write_bytes(z.read(name))
            try:
                if kind == "photo":  # a still is one frame of a clip
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", str(src), "-frames:v", "1", str(frame)], capture_output=True)
                    if not frame.exists():
                        return None
                out = mdir / (f"{iid}{sr.PHOTO_TAG}.mp4" if kind == "photo" else f"{iid}_vid.mp4")  # "_vid" can never look like a numbered photo
                sr.normalise(frame if kind == "photo" else src, out, codec="h264_nvenc")
            except Exception as e:  # noqa: BLE001 (one bad clip skips, the run goes on)
                print("skip", iid, str(e)[:100], flush=True)
                return None
            finally:
                src.unlink(missing_ok=True)
                frame.unlink(missing_ok=True)
            return {"id": iid, "kind": kind, "path": str(out), "source_file": vid, "part": PART, "source_hint": "panda70m" if PANDA.match(vid) else "other"}

        with ThreadPoolExecutor(CONVERT_JOBS) as ex, idx.open("a", encoding="utf-8") as f:
            while True:  # a batch per pass: a clip that fails is replaced by the next name
                jobs = [("video", n) for n in islice(it, max(0, CLIPS_WANTED - count("video")))]
                jobs += [("photo", n) for n in islice(it, max(0, PHOTOS_WANTED - count("photo")))]
                if not jobs:
                    break
                for item in ex.map(clip, jobs):
                    if item:
                        index.append(item)
                        f.write(json.dumps(item) + "\n"); f.flush()
                print(f"media: {count('video')} clips, {count('photo')} stills", flush=True)
    if count("video") >= CLIPS_WANTED and count("photo") >= PHOTOS_WANTED:
        zp.unlink(missing_ok=True)
    shutil.rmtree(raw, ignore_errors=True)
    return index


def pick_media(r: int, videos: list[dict], photos: list[dict]) -> list[dict]:
    """The fills of reel r, stills among them; the same r always picks the same media, and a clip may come twice."""
    rng = random.Random(r)
    n, stills = (sy.N_FILLS, round(sy.N_FILLS * sy.PHOTO_SHARE)) if MODE == "real" else (11, N_PHOTO_SLOTS)
    photo_at = set(rng.sample(range(n), stills))
    return [rng.choice(photos if i in photo_at else videos) for i in range(n)]


def structure_hash(t: ir.Template) -> str:
    c = dict(ir.compact(t))
    c.pop("key", None)
    return hashlib.sha1(json.dumps(c, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


@lru_cache(maxsize=1)
def capability() -> dict[str, list[str]]:
    return sr.capability()  # build() never changes it in place


def build_reel(r: int, fills: list[Path]) -> ir.Template:
    if MODE == "real":
        return ir.expand(ir.compact(sy.build_real(r, fills)))
    t = sv.deal(sr.build(r, capability(), fills), r, r // ROUND)
    if not EFFECTS:
        t.effects = []  # colour grades, effect settings and masks on effects go with them
    return ir.expand(ir.compact(t))


def taught(row: dict) -> bool:
    """A vocabulary row this run teaches: with EFFECTS off, no effect row."""
    return EFFECTS or not (row["field"] in EFFECT_FIELDS or sv.key(row) == "mask:on_effect")


def plan(n: int, index: list[dict]) -> list[dict]:
    """Section 7: n reels, structural duplicates rebuilt with a later round number; coverage written to coverage_plan.json."""
    if MODE == "pairs":
        return sp.plan(n, index, OUT / "plan.jsonl")
    videos, photos = [e for e in index if e["kind"] == "video"], [e for e in index if e["kind"] == "photo"]
    p = OUT / "plan.jsonl"
    rows = jsonl(p)
    seen = {x["sha1"] for x in rows}
    with p.open("a", encoding="utf-8") as f:
        for i in range(len(rows), n):
            for attempt in range(6):
                r = FIRST + i + 10_000 * attempt  # same r % ROUND, a later round: a whole dealt reel with other values
                m = pick_media(r, videos, photos)
                h = structure_hash(build_reel(r, [Path(x["path"]) for x in m]))
                if h not in seen:
                    break
            seen.add(h)
            rows.append({"i": i, "r": r, "attempt": attempt, "media": [x["id"] for x in m], "sha1": h})
            f.write(json.dumps(rows[-1]) + "\n")
    return rows[:n]


def coverage(rows: list[dict], by_id: dict) -> dict:
    cover = collections.Counter()
    for x in rows:
        cover.update(sv.all_covers(build_reel(x["r"], [Path(by_id[m]["path"]) for m in x["media"]])))
    keys, unrep = {sv.key(v) for v in sv.rows() if taught(v)}, set(sv.unrepresentable())
    return {"reels": len(rows), "rows": len(keys), "effects": EFFECTS, "unrepresentable": sorted(unrep & keys), "not_dealt": sorted(keys - set(cover) - unrep),
            "under_min_examples": [k for k in sv.under_covered(cover) if k in keys], "counts": {k: cover[k] for k in sorted(keys - unrep)}}


def ec_dir() -> Path:
    """The EffectCraft folder every job shares; it is also the clip cache (ec.py names a clip by a hash of what made it, and writes it under
    a temporary name before renaming, so jobs never read half a clip). ec/low holds the clips of every run so far."""
    return OUT / "ec" / "low"


def set_gpu(pref: str, job: int = 0) -> None:
    os.environ["WGPU_POWER_PREF"] = pref  # the engines this worker starts render on that GPU
    os.environ["PVE_JOB"] = str(job)  # its own EffectCraft folder: two jobs on one GPU never share files


def render_reel(x: dict, by_id: dict) -> dict:
    """Section 8, one reel: render, shrink, check 900 frames at 544x960, write template.json and record.json. Two tries."""
    i, d = x["i"], OUT / "out" / reel_name(x["i"])
    work = OUT / "w" / f"{i + 1:05d}"
    if (d / "record.json").exists() and (d / "reel.mp4").exists():  # finished before a stop: record.json is written last, after the frame check
        return {"i": i, "status": "ok", "resumed": True, "gpu": json.loads((d / "record.json").read_text(encoding="utf-8")).get("gpu")}
    err = None
    for _ in range(2):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        try:
            m = [by_id[k] for k in x["media"]]
            fills = [Path(e["path"]) for e in m]
            before = window = None
            if MODE == "pairs":
                t, before, window = sp.build(x["spec"], fills)
            else:
                t = build_reel(x["r"], fills)
            (d / "template.json").write_text(json.dumps(ir.compact(t), separators=(",", ":")), encoding="utf-8")
            t0 = time.time()
            gaps = export.export(t, d / "reel.mp4", fill=fills, effectcraft=ec_dir(), work=work)
            sr.shrink(d / "reel.mp4")
            j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames,width,height",
                                           "-of", "json", str(d / "reel.mp4")], capture_output=True, text=True, check=True).stdout)["streams"][0]
            assert (int(j["nb_read_frames"]), j["width"], j["height"]) == (t.n_frames, sr.W, sr.H), f"bad output {j}"
            pair = None
            if MODE == "pairs":  # the plain twin proves the edit shows; one that does not is dropped (never relabelled), and never rendered twice
                pair = {**{k: x["spec"][k] for k in ("group", "id", "long")}, "window": list(window)}
                if before is not None:
                    (work / "before").mkdir(parents=True, exist_ok=True)
                    export.export(before, d / "before.mp4", fill=fills, effectcraft=ec_dir(), work=work / "before")
                    sr.shrink(d / "before.mp4")
                    pair |= sp.measure(d / "before.mp4", d / "reel.mp4", window)
                    if not sp.visible(x["spec"], pair):
                        shutil.rmtree(d, ignore_errors=True)
                        shutil.rmtree(work, ignore_errors=True)
                        return {"i": i, "status": "dropped", "group": pair["group"], "id": pair["id"], "long": pair["long"], "mean": pair["mean"], "changed": pair["changed"]}
            keys = set() if MODE in ("real", "pairs") else sv.all_covers(t)  # vocabulary coverage is the d1 dealer's business
            rec = {"reel_id": t.key, "source": {"real": "synthetic_real", "pairs": "synthetic_pair"}.get(MODE, "synthetic"), "frames": t.n_frames, "gap_notes": gaps, "label": "template.json", "covers": sorted(keys),
                   "invisible_rows": sv.invisible(keys), "media_ids": x["media"],
                   "source_hints": sorted({e["source_hint"] for e in m}), "sha1": x["sha1"], "plan_r": x["r"], "gpu": os.environ.get("WGPU_POWER_PREF"),
                   "effects": EFFECTS}
            if pair:
                rec["pair"] = pair
            (d / "record.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
            shutil.rmtree(work, ignore_errors=True)
            return {"i": i, "status": "ok", "s": round(time.time() - t0), "gpu": rec["gpu"], "mb": round((d / "reel.mp4").stat().st_size / 1e6, 2), "gaps": len(gaps)}
        except Exception as e:  # noqa: BLE001 (a failed reel is recorded, the shard goes on)
            err = f"{type(e).__name__}: {str(e)[:300]}"
            shutil.rmtree(work, ignore_errors=True)
    return {"i": i, "status": "failed", "error": err, "gpu": os.environ.get("WGPU_POWER_PREF")}


def shard_no(k: int) -> int:
    """The file number of the run's k-th batch: EXTRA_SHARDS numbers are skipped."""
    for x in sorted(EXTRA_SHARDS):
        if k >= x:
            k += 1
    return k


def reel_name(i: int) -> str:
    """The folder of plan row i: numbered by its batch, so the reels of an EXTRA_SHARDS batch keep their numbers (shard_003 holds 301 to 400)."""
    return f"reel_{shard_no(i // SHARD) * SHARD + i % SHARD + 1:05d}"


def write_shard(k: int, results: list[dict]) -> None:
    """Tar the shard's ok reels, check the tar holds 3 files per reel, rename it into place, then record the reels in the manifest."""
    ok = [r for r in results if r["status"] == "ok"]
    dest = OUT / "shards" / f"shard_{k:03d}.tar"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tar.part")
    with tarfile.open(tmp, "w") as tf:
        for r in ok:
            tf.add(OUT / "out" / reel_name(r["i"]), arcname=reel_name(r["i"]))
    with tarfile.open(tmp) as tf:
        names = set(tf.getnames())
    missing = [n for r in ok for f in ("reel.mp4", "template.json", "record.json") if (n := f"{reel_name(r['i'])}/{f}") not in names]
    assert not missing, f"shard tar is missing {missing[:3]}"  # extra files (FilmCraft's reel.fcproj) may come along
    os.replace(tmp, dest)
    with (OUT / "manifest.jsonl").open("a", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps({**r, "shard": k}) + "\n")
    for r in ok:
        shutil.rmtree(OUT / "out" / reel_name(r["i"]), ignore_errors=True)


def run(rows: list[dict], by_id: dict, limit_shards: int | None) -> None:
    """Each shard's reels go to whichever GPU job is free; a reel the manifest names is skipped."""
    done = {r["i"] for r in jsonl(OUT / "manifest.jsonl")}
    pools = [ProcessPoolExecutor(1, initializer=set_gpu, initargs=(g, n)) for n, g in enumerate(GPUS)]
    started = 0
    try:
        for k in range((len(rows) + SHARD - 1) // SHARD):
            todo = [x for x in rows[k * SHARD:(k + 1) * SHARD] if x["i"] not in done]
            if not todo:
                continue
            if limit_shards is not None and started >= limit_shards:
                break
            started += 1
            t0, results, busy = time.time(), [], {}
            while todo or busy:
                for n, pool in enumerate(pools):
                    if todo and n not in busy.values():
                        busy[pool.submit(render_reel, todo.pop(0), by_id)] = n
                fin, _ = wait(busy, return_when=FIRST_COMPLETED)
                for fu in fin:
                    busy.pop(fu)
                    results.append(fu.result())
                    print(json.dumps(results[-1]), flush=True)
            write_shard(shard_no(k), results)
            bad = sum(r["status"] != "ok" for r in results)
            print(f"shard {shard_no(k):03d}: {len(results) - bad} ok, {bad} failed, {time.time() - t0:.0f} s", flush=True)
    finally:
        for p in pools:
            p.shutdown()


use_mode(os.environ.get("PVE_SYNTH_MODE", "d1"), os.environ.get("PVE_SYNTH_OUT"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("d1", "real", "pairs"), default="d1")
    ap.add_argument("--reels", type=int, help=f"default: 1000 for d1, {REAL_REELS} for real, all {sp.N_PAIRS} for pairs (a batch is the first N: later ones extend the plan)")
    ap.add_argument("--limit-shards", type=int)
    ap.add_argument("--out", help="folder under data/ to write (default: synth_d1, synth_d2 or synth_d3 by mode); a new name keeps an earlier run untouched")
    ap.add_argument("--first", type=int, default=0, help="number of the first reel (T0c batch 2: 600, after T0b's reels 0 to 599)")
    a = ap.parse_args()
    global FIRST
    FIRST, os.environ["PVE_SYNTH_FIRST"] = a.first, str(a.first)  # the render jobs re-import this module: they read it from the environment
    use_mode(a.mode, a.out)
    a.reels = a.reels or {"real": REAL_REELS, "pairs": sp.N_PAIRS}.get(a.mode, 1000)
    cap_cpu()
    OUT.mkdir(parents=True, exist_ok=True)
    assert export.filmcraft_cli(), "filmcraft-cli not found"
    index = real_media() if a.mode in ("real", "pairs") else media(jsonl(OUT / "media_index.jsonl"))
    by_id = {e["id"]: e for e in index}
    print("media:", collections.Counter(e["kind"] for e in index), flush=True)
    rows = plan(a.reels, index)
    cov = OUT / "coverage_plan.json"
    if a.mode == "d1" and (not cov.exists() or json.loads(cov.read_text())["reels"] != len(rows)):
        c = coverage(rows, by_id)
        cov.write_text(json.dumps(c, indent=1))
        print(f"planned {len(rows)} | not dealt {len(c['not_dealt'])} | under {sv.MIN_EXAMPLES} reels: {len(c['under_min_examples'])} (a 1,000-reel run cannot reach it)", flush=True)
    run(rows, by_id, a.limit_shards)


if __name__ == "__main__":
    main()
