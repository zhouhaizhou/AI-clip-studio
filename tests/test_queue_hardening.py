import time
from app.core import db, queue
from app.core.repository import Repo


def _setup(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    return conn, Repo(conn)


def test_reclaim_requeues_then_deadletters(tmp_path):
    conn, repo = _setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1", lease_seconds=0)
    time.sleep(0.01)
    r1 = queue.reclaim_expired(conn, max_attempts=3)
    assert r1 == {"requeued": 1, "deadlettered": 0}
    assert repo.get_task(tid)["status"] == "queued"
    queue.claim_next(conn, "w1", lease_seconds=0)
    time.sleep(0.01)
    queue.reclaim_expired(conn, max_attempts=3)
    queue.claim_next(conn, "w1", lease_seconds=0)
    time.sleep(0.01)
    r3 = queue.reclaim_expired(conn, max_attempts=3)
    assert r3 == {"requeued": 0, "deadlettered": 1}
    t = repo.get_task(tid)
    assert t["status"] == "failed" and t["error_type"] == "LEASE_EXPIRED"


def test_heartbeat_extends_lease(tmp_path):
    conn, repo = _setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1", lease_seconds=600)
    assert queue.heartbeat(conn, tid, "w1") is True
    assert queue.heartbeat(conn, tid, "other") is False
