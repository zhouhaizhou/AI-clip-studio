import time
from app.core import db, queue
from app.core.repository import Repo


def setup(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    return conn, Repo(conn)


def test_claim_is_exclusive(tmp_path):
    conn, repo = setup(tmp_path)
    repo.create_task(source_path="x.mp4")
    a = queue.claim_next(conn, "w1")
    assert a and a["status"] == "running" and a["attempts"] == 1
    assert queue.claim_next(conn, "w2") is None


def test_finish_terminal_guard(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1")
    assert queue.finish(conn, tid, "succeeded") is True
    repo.set_phase(tid, "transcribing")
    assert repo.get_task(tid)["status"] == "succeeded"
    assert queue.finish(conn, tid, "failed") is False


def test_cancel_queued(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    assert queue.request_cancel(conn, tid) is True
    assert repo.get_task(tid)["status"] == "cancelled"


def test_reclaim_expired(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1", lease_seconds=0)
    time.sleep(0.01)
    assert queue.reclaim_expired(conn)["requeued"] == 1
    assert repo.get_task(tid)["status"] == "queued"
