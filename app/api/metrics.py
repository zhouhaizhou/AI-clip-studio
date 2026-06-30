from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from app.core import db
from app.core.config import load_config
from app.core.repository import Repo

router = APIRouter(prefix="/api/clips")


class Event(BaseModel):
    event: str
    taskId: Optional[str] = None
    segmentId: Optional[str] = None
    assetId: Optional[str] = None
    payload: Optional[dict] = None


@router.post("/metrics/events")
def ingest(body: Event):
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    repo.record_event(body.event, task_id=body.taskId, segment_id=body.segmentId,
                      asset_id=body.assetId, payload=body.payload)
    return {"ok": True}


@router.get("/tasks/{task_id}/cost")
def task_cost(task_id: str):
    from app.core.storage import LocalStorage
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    storage = LocalStorage(cfg.storage_dir)
    rows = repo.conn.execute(
        "SELECT COALESCE(SUM(cost),0) cost, COUNT(*) n FROM acs_prompt_runs WHERE task_id=?",
        (task_id,)).fetchone()
    rsec = repo.conn.execute(
        "SELECT COALESCE(SUM(duration_ms),0) d FROM acs_step_runs "
        "WHERE task_id=? AND step LIKE 'render_%'", (task_id,)).fetchone()["d"]
    source_minutes = 0.0
    pkey = storage.key("tasks", task_id, "artifacts", "probe.json")
    if storage.exists(pkey):
        source_minutes = round(storage.read_json(pkey).get("duration_ms", 0) / 60000.0, 3)
    return {"sourceMinutes": source_minutes, "llmCost": rows["cost"],
            "promptRuns": rows["n"], "renderSeconds": round((rsec or 0) / 1000.0, 2)}


@router.get("/analytics/cost")
def analytics_cost():
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    total = repo.conn.execute(
        "SELECT COALESCE(SUM(cost),0) c, COUNT(*) n FROM acs_prompt_runs").fetchone()
    tasks = repo.conn.execute("SELECT COUNT(*) c FROM acs_tasks").fetchone()["c"]
    return {"totalLlmCost": total["c"], "promptRuns": total["n"], "taskCount": tasks}
