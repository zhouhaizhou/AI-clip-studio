import json
import time
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from app.core import db
from app.core.config import load_config

router = APIRouter(prefix="/api/clips")

PROGRESS = {
    "queued": 0, "probing": 10, "extracting_audio": 20, "transcribing": 35,
    "analyzing": 55, "rendering_preview": 80, "ready_for_review": 100, "exporting": 90,
}
TERMINAL = ("succeeded", "failed", "cancelled")


def progress_for(task: dict) -> int:
    if task.get("status") in TERMINAL:
        return 100 if task["status"] == "succeeded" else PROGRESS.get(task.get("phase") or "queued", 0)
    return PROGRESS.get(task.get("phase") or "queued", 0)


def _snapshot(conn, task_id):
    r = conn.execute("SELECT status, phase, error_type, error_message FROM acs_tasks WHERE id=?",
                     (task_id,)).fetchone()
    return dict(r) if r else None


@router.get("/tasks/{task_id}/events")
def task_events(task_id: str, max_ticks: int = 600):
    cfg = load_config()

    def gen():
        conn = db.connect(cfg.db_path)
        last = None
        try:
            for _ in range(max_ticks):
                snap = _snapshot(conn, task_id)
                if snap is None:
                    yield "data: " + json.dumps({"type": "task.not_found"}) + "\n\n"
                    return
                key = (snap["status"], snap["phase"])
                if key != last:
                    last = key
                    payload = {"type": "task.progress", "status": snap["status"],
                               "phase": snap["phase"], "progress": progress_for(snap),
                               "message": snap.get("error_message") or snap["phase"] or snap["status"]}
                    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                if snap["status"] in TERMINAL or snap["phase"] == "ready_for_review":
                    return
                time.sleep(0.3)
        finally:
            conn.close()

    return StreamingResponse(gen(), media_type="text/event-stream")
