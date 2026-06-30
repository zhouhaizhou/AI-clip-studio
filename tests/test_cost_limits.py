from fastapi.testclient import TestClient


def _client(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app.api.main import create_app
    return TestClient(create_app())


def test_beta_max_tasks_limit(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch, ACS_BETA_MAX_TASKS="1")
    r1 = c.post("/api/clips/tasks", json={"sourceVideoPath": "x.mp4"})
    assert r1.status_code == 200
    r2 = c.post("/api/clips/tasks", json={"sourceVideoPath": "y.mp4"})
    assert r2.status_code == 429


def test_cost_endpoints(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    tid = c.post("/api/clips/tasks", json={"sourceVideoPath": "x.mp4"}).json()["id"]
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    repo = Repo(db.connect(load_config().db_path))
    repo.record_prompt_run(tid, "analyze_highlights", "claude", "claude-opus-4-8",
                           "v1", None, 1000, 500, 0.0175)
    cost = c.get(f"/api/clips/tasks/{tid}/cost").json()
    assert abs(cost["llmCost"] - 0.0175) < 1e-6
    agg = c.get("/api/clips/analytics/cost").json()
    assert abs(agg["totalLlmCost"] - 0.0175) < 1e-6 and agg["taskCount"] >= 1
