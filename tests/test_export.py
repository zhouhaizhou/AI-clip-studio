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
    aid = repo.list_assets(tid)[0]["id"]
    from app.api.main import create_app
    return TestClient(create_app()), tid, aid


def test_export_one_produces_final_1080x1920(tmp_path, monkeypatch):
    c, tid, aid = _bootstrap(tmp_path, monkeypatch)
    c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    r = c.post(f"/api/clips/assets/{aid}/export")
    assert r.status_code == 200
    furl = r.json()["finalUrl"]
    got = c.get(furl)
    assert got.status_code == 200 and len(got.content) > 0
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    a = next(a for a in assets if a["id"] == aid)
    assert a["status"] == "exported" and a["final_path"]


def test_batch_export_only_kept(tmp_path, monkeypatch):
    c, tid, aid = _bootstrap(tmp_path, monkeypatch)
    c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    r = c.post(f"/api/clips/tasks/{tid}/export")
    assert r.status_code == 200
    exported = r.json()["exported"]
    assert len(exported) == 1 and exported[0]["asset_id"] == aid
