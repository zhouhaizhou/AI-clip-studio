import pytest
from app.core import db, ffmpeg, queue
from app.core.config import load_config
from app.core.repository import Repo
from app.worker import main as worker_main

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def test_process_one_succeeds(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    db.migrate(conn)
    repo = Repo(conn)
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=12)
    tid = repo.create_task(source_path=src, clip_count=3, target_durations=(10,))
    done = worker_main.process_one(conn, cfg, owner="w1")
    assert done == tid
    assert repo.get_task(tid)["status"] == "succeeded"
    assert repo.get_task(tid)["phase"] == "ready_for_review"


def test_process_one_cancelled_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    db.migrate(conn)
    repo = Repo(conn)
    tid = repo.create_task(source_path="/nonexistent.mp4")
    queue.request_cancel(conn, tid)
    done = worker_main.process_one(conn, cfg, owner="w1")
    assert done is None
    assert repo.get_task(tid)["status"] == "cancelled"
