from fastapi.testclient import TestClient

from app import config, ingest, ir
from app.clients import ff
from app.main import app
from helpers import clip


def test_ingest_makes_the_544x960_30fps_proxy_and_keeps_the_audio(tmp_path):
    src = ingest.ingest(clip(tmp_path / "a.mp4"))  # 2 s at 25 fps, 360x640
    assert (src.width, src.height, src.n_frames, src.src_fps) == (544, 960, 60, 25.0)
    v = ff.video_stream(ff.probe(ingest.proxy_path(src.key)))
    assert (v["width"], v["height"], v["r_frame_rate"]) == (544, 960, "30/1")
    assert all(s["codec_type"] == "video" for s in ff.probe(ingest.proxy_path(src.key))["streams"])  # video only
    assert ingest.audio_path(src.key).exists()
    assert ir.load(src.key, "source", ir.Source) == src
    stamp = ingest.proxy_path(src.key).stat().st_mtime_ns
    assert ingest.ingest(tmp_path / "a.mp4") == src and ingest.proxy_path(src.key).stat().st_mtime_ns == stamp  # cached


def test_ingest_without_audio_and_with_a_landscape_clip(tmp_path):
    src = ingest.ingest(clip(tmp_path / "b.mp4", size="640x360", seconds=1, audio=False))
    assert not ingest.audio_path(src.key).exists()
    v = ff.video_stream(ff.probe(ingest.proxy_path(src.key)))
    assert (v["width"], v["height"]) == (544, 960)  # letterboxed, not stretched


def test_api_upload_list_download_delete(tmp_path):
    with TestClient(app) as c:
        r = c.post("/api/projects", files={"file": ("my reel.mp4", clip(tmp_path / "c.mp4", seconds=1).read_bytes())})
        assert r.status_code == 202
        pid = r.json()["id"]
        p = c.get(f"/api/projects/{pid}").json()
        assert (p["status"], p["name"], p["n_frames"]) == ("awaiting_model", "my reel.mp4", 30)
        assert not (config.PROJECTS / pid).exists()  # the upload is deleted once the proxy exists
        assert [x["id"] for x in c.get("/api/projects").json()] == [pid]
        assert c.get(f"/api/projects/{pid}/fcproj").status_code == 404  # the converter is not built
        assert c.delete(f"/api/projects/{pid}").json() == {"ok": True}
        assert c.get(f"/api/projects/{pid}").status_code == 404 and c.get("/api/projects").json() == []


def test_api_rejects_a_file_that_is_not_media():
    with TestClient(app) as c:
        pid = c.post("/api/projects", files={"file": ("x.mp4", b"not a video")}).json()["id"]
        p = c.get(f"/api/projects/{pid}").json()
        assert p["status"] == "failed" and "ffprobe" in p["error"]
        c.delete(f"/api/projects/{pid}")
