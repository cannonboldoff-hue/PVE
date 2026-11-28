"""Pack the code Syntatic.ipynb needs on Colab into pve_code.zip (upload it to Drive: pve_synth/pve_code.zip).

    .venv\\Scripts\\python -m tools.colab_zip [out.zip]

The zip keeps the repo's own layout (backend/app, backend/tools, backend/assets, docs/*.json, EffectCraft's preset JSON), because the modules
find their data by path from their own file. No tests, venv, media, .env or binaries go in."""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TREES = ["backend/app", "backend/tools", "backend/assets", "effectcraft/crates/engine/presets"]  # read-only inputs; the presets are EffectCraft's text animations
FILES = ["backend/requirements.txt", "docs/capability.json", "docs/vocabulary.json", "docs/ec_layer_params.json"]  # ec.layer_params() reads {} without it, silently
SKIP = {"__pycache__", ".venv", ".env"}


def members() -> list[Path]:
    out = [ROOT / f for f in FILES]
    for t in TREES:
        out += [p for p in sorted((ROOT / t).rglob("*")) if p.is_file() and not SKIP & set(p.relative_to(ROOT).parts) and p.suffix != ".pyc"]
    return out


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "pve_code.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in members():
            z.write(p, p.relative_to(ROOT).as_posix())
    print(f"{out} {out.stat().st_size / 1e6:.1f} MB, {len(members())} files")


if __name__ == "__main__":
    main()
