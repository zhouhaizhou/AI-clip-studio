import pytest
from fastapi.testclient import TestClient
from app.core import ffmpeg

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def _bootstrap(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    from app.worker import main as worker_main
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    db.migrate(conn)
    repo = Repo(conn)
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=20)
    tid = repo.create_task(source_path=src, clip_count=2, target_durations=(10,))
    worker_main.process_one(conn, cfg, owner="w1")
    seg = repo.list_segments(tid)[0]
    asset = [a for a in repo.list_assets(tid) if a["segment_id"] == seg["id"]][0]
    from app.api.main import create_app
    return TestClient(create_app()), tid, seg["id"], asset["id"]


def test_boundary_edit_marks_asset_and_records_event(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    r = c.patch(f"/api/clips/segments/{sid}", json={"start_ms": 1000, "end_ms": 9000})
    assert r.status_code == 200
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    assert any(a["status"] == "edited" for a in assets)
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["events"].get("clip_trimmed", 0) >= 1


def test_rerender_produces_new_preview(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    c.patch(f"/api/clips/segments/{sid}", json={"start_ms": 2000, "end_ms": 9000})
    r = c.post(f"/api/clips/assets/{aid}/rerender")
    assert r.status_code == 200 and r.json()["status"] == "preview_ready"
    purl = r.json()["previewUrl"]
    got = c.get(purl)
    assert got.status_code == 200 and len(got.content) > 0


def test_subtitle_edit_writes_vtt(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    new_vtt = "WEBVTT\n\n1\n00:00:00.000 --> 00:00:02.000\n手改字幕\n"
    r = c.patch(f"/api/clips/assets/{aid}/subtitle", json={"vtt": new_vtt})
    assert r.status_code == 200
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["events"].get("subtitle_edited", 0) >= 1
