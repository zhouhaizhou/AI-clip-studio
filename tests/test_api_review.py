from fastapi.testclient import TestClient
from app.core.schemas import HighlightCandidate


def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.api.main import create_app
    return TestClient(create_app())


def seed(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    db.migrate(conn)
    repo = Repo(conn)
    tid = repo.create_task(source_path="x.mp4")
    hc = HighlightCandidate(start_ms=0, end_ms=30000, title="t", hook="h",
                            transcript_text="...", score=70, reason="r", type="knowledge", tags=["a"])
    sid = repo.create_segment(tid, hc)
    aid = repo.create_asset(tid, sid, 30, "9:16", "zh-CN")
    repo.update_asset(aid, status="preview_ready", preview_path=f"tasks/{tid}/clips/a.mp4")
    return tid, sid, aid


def test_segments_and_review(tmp_path, monkeypatch):
    tid, sid, aid = seed(tmp_path, monkeypatch)
    c = make_client(tmp_path, monkeypatch)
    segs = c.get(f"/api/clips/tasks/{tid}/segments").json()
    assert segs[0]["id"] == sid
    r = c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    assert r.status_code == 200
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    assert assets[0]["status"] == "kept"
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["kept"] == 1


def test_patch_segment(tmp_path, monkeypatch):
    tid, sid, aid = seed(tmp_path, monkeypatch)
    c = make_client(tmp_path, monkeypatch)
    r = c.patch(f"/api/clips/segments/{sid}", json={"title": "新标题"})
    assert r.status_code == 200
    segs = c.get(f"/api/clips/tasks/{tid}/segments").json()
    assert segs[0]["title"] == "新标题" and segs[0]["status"] == "edited"
