from fastapi.testclient import TestClient


def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.api.main import create_app
    return TestClient(create_app())


def test_health(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_create_and_list_task(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.post("/api/clips/tasks", json={"sourceVideoPath": "storage/x.mp4", "title": "演示"})
    assert r.status_code == 200
    tid = r.json()["id"]
    assert r.json()["status"] == "queued"
    lst = c.get("/api/clips/tasks").json()
    assert any(t["id"] == tid for t in lst)
    one = c.get(f"/api/clips/tasks/{tid}").json()
    assert one["title"] == "演示"


def test_cancel_queued_task(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    tid = c.post("/api/clips/tasks", json={"sourceVideoPath": "storage/x.mp4"}).json()["id"]
    r = c.post(f"/api/clips/tasks/{tid}/cancel")
    assert r.status_code == 200
    assert c.get(f"/api/clips/tasks/{tid}").json()["status"] == "cancelled"


def test_index_served(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.get("/")
    assert r.status_code == 200
    assert "AI Clip Studio" in r.text
