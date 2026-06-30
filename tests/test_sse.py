import json
import pytest
from fastapi.testclient import TestClient
from app.core import ffmpeg
from app.api import sse

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def test_progress_map():
    assert sse.progress_for({"phase": "ready_for_review", "status": "succeeded"}) == 100
    assert sse.progress_for({"phase": "transcribing", "status": "running"}) == 35
    assert sse.progress_for({"phase": None, "status": "queued"}) == 0


def test_sse_emits_for_terminal_task(tmp_path, monkeypatch):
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
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=10)
    tid = repo.create_task(source_path=src, clip_count=1, target_durations=(5,))
    worker_main.process_one(conn, cfg, owner="w1")
    from app.api.main import create_app
    c = TestClient(create_app())
    body = c.get(f"/api/clips/tasks/{tid}/events").text
    events = [json.loads(l[5:]) for l in body.splitlines() if l.startswith("data:")]
    assert events and events[-1]["status"] == "succeeded"
    assert events[-1]["progress"] == 100
