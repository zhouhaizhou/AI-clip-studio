from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from app.core import db, queue
from app.core.config import load_config
from app.core.repository import Repo

router = APIRouter(prefix="/api/clips")


class CreateTaskBody(BaseModel):
    sourceVideoPath: str
    title: Optional[str] = None
    category: Optional[str] = None
    targetDurations: Optional[List[int]] = None
    clipCount: int = 8


def _repo():
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    return Repo(conn)


@router.post("/tasks")
def create_task(body: CreateTaskBody):
    repo = _repo()
    cfg = load_config()
    if cfg.beta_max_tasks > 0:
        n = repo.conn.execute("SELECT COUNT(*) c FROM acs_tasks").fetchone()["c"]
        if n >= cfg.beta_max_tasks:
            raise HTTPException(429, "BETA_LIMIT")
    tid = repo.create_task(source_path=body.sourceVideoPath, title=body.title,
                           category=body.category, clip_count=body.clipCount,
                           target_durations=tuple(body.targetDurations or (30,)))
    repo.record_event("project_created", task_id=tid)
    return {"id": tid, "status": "queued"}


@router.get("/tasks")
def list_tasks():
    return _repo().list_tasks()


@router.get("/tasks/{task_id}")
def get_task(task_id: str):
    t = _repo().get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return t


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    repo = _repo()
    ok = queue.request_cancel(repo.conn, task_id)
    repo.record_audit("cancel", task_id=task_id, payload={"ok": ok})
    return {"ok": ok}


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: str):
    repo = _repo()
    t = repo.get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    if t["status"] in ("failed", "cancelled"):
        repo.conn.execute("UPDATE acs_tasks SET status='queued', phase='queued', "
                          "error_type=NULL, error_message=NULL, lease_owner=NULL, "
                          "lease_expires_at=NULL, updated_at=strftime('%s','now') WHERE id=?",
                          (task_id,))
        repo.conn.commit()
    return {"ok": True, "status": repo.get_task(task_id)["status"]}


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    repo = _repo()
    repo.conn.execute("DELETE FROM acs_tasks WHERE id=?", (task_id,))
    repo.conn.execute("DELETE FROM acs_segments WHERE task_id=?", (task_id,))
    repo.conn.execute("DELETE FROM acs_assets WHERE task_id=?", (task_id,))
    repo.conn.commit()
    repo.record_audit("delete", task_id=task_id)
    return {"ok": True}
