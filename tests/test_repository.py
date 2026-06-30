from app.core import db
from app.core.repository import Repo
from app.core.schemas import HighlightCandidate


def make_repo(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    return Repo(conn)


def test_create_and_get_task(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4", title="演示")
    t = repo.get_task(tid)
    assert t["status"] == "queued" and t["title"] == "演示"
    assert tid in [x["id"] for x in repo.list_tasks()]


def test_segment_and_asset(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4")
    hc = HighlightCandidate(start_ms=0, end_ms=30000, title="t", hook="h",
                            transcript_text="...", score=70, reason="r", type="knowledge", tags=["a"])
    sid = repo.create_segment(tid, hc)
    assert repo.list_segments(tid)[0]["title"] == "t"
    aid = repo.create_asset(tid, sid, 30, "9:16", "zh-CN")
    repo.update_asset(aid, status="preview_ready", preview_path="tasks/x/clips/a.mp4")
    assert repo.get_asset(aid)["status"] == "preview_ready"


def test_event_and_audit(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4")
    repo.record_event("clip_kept", task_id=tid, payload={"k": 1})
    repo.record_audit("approve", task_id=tid, payload={})
    n = repo.conn.execute("SELECT COUNT(*) c FROM acs_asset_metrics").fetchone()["c"]
    assert n == 1
