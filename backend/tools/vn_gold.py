"""Reverse-engineer the VN reels in data/vn/ into gold ir.Template JSON.

    .venv\\Scripts\\python -m tools.vn_gold          # every data/vn/<reel>
    .venv\\Scripts\\python -m tools.vn_gold <reel>   # only these reel folders

A reel is one folder under data/vn/. It holds, in some order:
  - a rendered .mp4 (the ground truth the model is graded against), and
  - a VN project, either already unpacked (Data/brief.json, older; or Data/FilledTemplate.json, newer)
    or sealed inside a password-locked .vnt.

A sealed .vnt is a ZIP whose entries use classic ZipCrypto. VN reuses one global password across every
template, so one recovered set of internal keys (VN_KEYS) opens them all; bkcrack rewrites the archive with
a throwaway password and we extract it to <reel>/_decrypted. Then tools.app_readers.read turns the VN folder
into the neutral scene and to_template into the compact ir.Template. Each reel becomes gold/<reel>/ holding, like
the synth reels (data/synth_d1/out/<reel>/): template.json (ir.Template), reel.mp4 (the reference video),
reel.fcproj (the converter's FilmCraft project) and record.json (provenance and the converter's loss report).

Decrypting .vnt reverses the earlier "keep .vnt sealed" decision (see docs/Implementation-Plan.md) and may
breach VN's terms; it is a hackathon reverse-engineering exercise on reels we hold, and the keys stay local."""
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import convert  # noqa: E402
from tools import app_readers as ar  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
VN_DIR = REPO / "data" / "vn"
GOLD = REPO / "gold"
BKCRACK = REPO / "tools-bin" / "bkcrack.exe"
# ZipCrypto internal keys for VN's global template password, recovered by a known-plaintext attack on
# Data/Config.json (bkcrack). They decrypt every VN .vnt, so no per-reel crack is needed.
VN_KEYS = ("074162ec", "857c63cb", "1c892b3d")


def decrypt_vnt(vnt: Path, out_dir: Path) -> None:
    """bkcrack-rewrite the sealed .vnt with a throwaway password, then extract it to out_dir."""
    if not BKCRACK.exists():
        raise FileNotFoundError(f"bkcrack not found at {BKCRACK}; place the binary there (see tools-bin SHA256SUMS)")
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_dir / "_unlocked.zip"
    subprocess.run([str(BKCRACK), "-C", str(vnt), "-k", *VN_KEYS, "-U", str(tmp_zip), "pve"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with zipfile.ZipFile(tmp_zip) as z:
        z.setpassword(b"pve")
        z.extractall(out_dir)
    tmp_zip.unlink()


def project_dir(reel: Path) -> Path | None:
    """The folder inside a reel that holds Data/ (a VN project). Decrypts a sealed .vnt first if that is the
    only project present. None when the reel has no readable project (e.g. music + cover only)."""
    def found() -> Path | None:
        for marker in ("Data/brief.json", "Data/FilledTemplate.json"):
            hit = next((p.parent.parent for p in reel.rglob(marker)), None)
            if hit is not None:
                return hit
        return None
    if (d := found()) is not None:
        return d
    vnt = next(iter(reel.glob("*.vnt")), None)
    if vnt is not None:
        decrypt_vnt(vnt, reel / "_decrypted")
        return found()
    return None


def reel_mp4(reel: Path) -> str | None:
    """The rendered reel's filename relative to the reel folder, skipping anything under _decrypted/."""
    return next((str(p.relative_to(reel)).replace("\\", "/") for p in reel.rglob("*.mp4")
                 if "_decrypted" not in p.parts), None)


def gold_one(reel: Path) -> dict:
    d = project_dir(reel)
    if d is None:
        return {"reel": reel.name, "status": "skipped: no VN project (no Data/brief.json, FilledTemplate.json or .vnt)"}
    scene = ar.read(d)
    if scene is None:
        return {"reel": reel.name, "status": f"skipped: {d.name} has no reader match"}
    t = ar.to_template(scene, reel.name)
    fmt = "vnt" if (reel / "_decrypted").exists() else "unpacked"
    src = t.narrative.get("source", {}) if isinstance(t.narrative, dict) else {}
    mp4 = reel_mp4(reel)

    out = GOLD / reel.name  # one folder per reel, like data/synth_d1/out/<reel>/
    out.mkdir(parents=True, exist_ok=True)
    (out / "template.json").write_text(t.model_dump_json(), encoding="utf-8")  # compact, as the synth reels are
    if mp4:
        shutil.copyfile(reel / mp4, out / "reel.mp4")  # the reference video, named reel.mp4
    project, report = convert.to_project(t)  # the converter's FilmCraft project and its loss report
    (out / "reel.fcproj").write_text(json.dumps(project), encoding="utf-8")
    (out / "record.json").write_text(json.dumps({
        "reel_id": reel.name, "source": f"vn ({fmt})", "frames": t.n_frames, "has_video": bool(mp4),
        "slots": len(t.slots), "swappable": src.get("swappable"), "declared_clips": src.get("declared_clips"),
        "unsupported": scene["unsupported"], "convert_report": report}, indent=1), encoding="utf-8")
    return {"reel": reel.name, "status": "ok", "format": fmt, "mp4": mp4, "slots": len(t.slots),
            "swappable": src.get("swappable"), "declared_clips": src.get("declared_clips"),
            "unsupported": len(scene["unsupported"]), "report": len(report)}


def safe_gold(reel: Path) -> dict:
    try:
        return gold_one(reel)
    except KeyError as e:  # the VN draft/authoring schema (begin/videoInfo/keyframeArray) is not the filled template
        if e.args and e.args[0] == "mediaInfo":
            return {"reel": reel.name, "status": "skipped: VN draft schema (unfilled project), no filled template page"}
        return {"reel": reel.name, "status": f"ERROR: KeyError: {e}"}
    except Exception as e:  # one malformed reel must not abort the batch
        return {"reel": reel.name, "status": f"ERROR: {type(e).__name__}: {e}"}


def main() -> None:
    reels = [VN_DIR / a for a in sys.argv[1:]] if len(sys.argv) > 1 else sorted(p for p in VN_DIR.iterdir() if p.is_dir())
    rows = [safe_gold(r) for r in reels]
    ok = [r for r in rows if r["status"] == "ok"]
    for r in rows:
        if r["status"] == "ok":
            print(f"  {r['reel']:40s} {r['format']:8s} slots={r['slots']:3d} swap={r['swappable']} "
                  f"mp4={'yes' if r['mp4'] else 'NO '} unsupported={r['unsupported']}")
        else:
            print(f"  {r['reel']:40s} {r['status']}")
    with_video = [r for r in ok if r["mp4"]]
    print(f"\n{len(ok)} reels -> gold/, {len(with_video)} with a reference .mp4 (the gold/test set)")


if __name__ == "__main__":
    main()
