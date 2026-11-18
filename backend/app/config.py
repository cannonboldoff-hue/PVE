import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA = Path(os.getenv("PVE_DATA", ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)
PROJECTS = DATA / "projects"  # one folder per project: the upload, until its proxy exists
REFS = DATA / "refs"  # per-reference proxy, audio and IR layers, keyed by fingerprint
for d in (PROJECTS, REFS):
    d.mkdir(exist_ok=True)

W, H, FPS = 1080, 1920, 30  # template canvas, 9:16; every IR time is an integer frame at FPS
