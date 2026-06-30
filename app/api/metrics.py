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
