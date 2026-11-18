import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, ingest

MAX_UPLOAD_MB = 500  # a 1-minute 1080p Reel is well under this; the cap stops a runaway upload filling the disk
UPLOAD_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}  # only a hint for the stored name; ffprobe decides what the file is


@asynccontextmanager
async def lifespan(app: FastAPI):
    # an ingest cannot survive a restart: say so instead of showing "preparing" forever
    db.run("UPDATE projects SET status='failed', error=? WHERE status='ingesting'", ("interrupted by a restart; upload again",))
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": bool(shutil.which("ffmpeg"))}


def _project(pid: str) -> dict:
    p = db.one("SELECT * FROM projects WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "No such project")
    return p


@app.get("/api/projects")
def projects():
    return db.q("SELECT * FROM projects ORDER BY created DESC")


@app.get("/api/projects/{pid}")
def project(pid: str):
    return _project(pid)


def _ingest(pid: str, path: Path) -> None:
    t0 = time.time()
    try:
        src = ingest.ingest(path)
        db.update("projects", pid, status="awaiting_model", ref_key=src.key, fingerprint=src.fingerprint, n_frames=src.n_frames)
        db.event(pid, "stage_time", {"stage": "ingest", "seconds": round(time.time() - t0, 2)})
    except Exception as e:  # noqa: BLE001  any failure (not media, no ffmpeg) is the project's error, not a 500
        db.update("projects", pid, status="failed", error=str(e)[-400:])
    finally:
        shutil.rmtree(path.parent, ignore_errors=True)  # the original is deleted once the proxy exists (PRD FR-3)


@app.post("/api/projects", status_code=202)
async def create_project(tasks: BackgroundTasks, file: UploadFile = File(...)):
    pid = db.new_id()
    folder = config.PROJECTS / pid
    folder.mkdir(parents=True)
    ext = Path(file.filename or "").suffix.lower()
    dest = folder / ("reference" + (ext if ext in UPLOAD_EXTS else ".mp4"))  # never the client's name as a path
    size = 0
    with open(dest, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                f.close()
                shutil.rmtree(folder, ignore_errors=True)
                raise HTTPException(413, f"File is over {MAX_UPLOAD_MB} MB")
            f.write(chunk)
    db.run("INSERT INTO projects(id,name,status,created) VALUES(?,?,?,?)",
           (pid, Path(file.filename or "reference").name[:200], "ingesting", db.now()))
    tasks.add_task(_ingest, pid, dest)
    return {"id": pid}


@app.get("/api/projects/{pid}/fcproj")
def fcproj(pid: str):
    path = _project(pid)["fcproj_path"]
    if not path or not Path(path).exists():
        raise HTTPException(404, "No project file yet: the converter is not built")
    return FileResponse(path, media_type="application/json", filename="template.fcproj")


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    _project(pid)
    db.run("DELETE FROM project_events WHERE project_id=?", (pid,))
    db.run("DELETE FROM projects WHERE id=?", (pid,))
    shutil.rmtree(config.PROJECTS / pid, ignore_errors=True)  # the proxy stays: it is keyed by fingerprint and may be shared
    return {"ok": True}


_dist = config.ROOT / "frontend" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="ui")
