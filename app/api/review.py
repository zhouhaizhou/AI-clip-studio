from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.core import db
from app.core.config import load_config
from app.core.repository import Repo
from app.core.storage import LocalStorage

router = APIRouter(prefix="/api/clips")


def _repo():
    cfg = load_config()
    return Repo(db.connect(cfg.db_path)), LocalStorage(cfg.storage_dir)


@router.get("/tasks/{task_id}/segments")
def segments(task_id: str):
    repo, storage = _repo()
    by_seg = {}
    for a in repo.list_assets(task_id):
        a = dict(a)
        a["previewUrl"] = storage.public_url(a["preview_path"]) if a.get("preview_path") else None
        by_seg.setdefault(a["segment_id"], []).append(a)
    out = []
    for s in repo.list_segments(task_id):
        s = dict(s)
        s["assets"] = by_seg.get(s["id"], [])
        out.append(s)
    return out


@router.get("/tasks/{task_id}/assets")
def assets(task_id: str):
    repo, storage = _repo()
    out = []
    for a in repo.list_assets(task_id):
        a = dict(a)
        a["previewUrl"] = storage.public_url(a["preview_path"]) if a.get("preview_path") else None
        out.append(a)
    return out


class PatchSegment(BaseModel):
    title: Optional[str] = None
    hook: Optional[str] = None
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None


@router.patch("/segments/{seg_id}")
def patch_segment(seg_id: str, body: PatchSegment):
    repo, _ = _repo()
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "no fields")
    repo.update_segment_fields(seg_id, status="edited", **fields)
    seg = repo.get_segment(seg_id)
    repo.record_audit("edit_segment", task_id=seg["task_id"] if seg else None, payload=fields)
    if "title" in fields and seg:
        repo.record_event("title_edited", task_id=seg["task_id"], segment_id=seg_id)
    return {"ok": True}


class Feedback(BaseModel):
    payload: dict = {}


@router.post("/segments/{seg_id}/feedback")
def feedback(seg_id: str, body: Feedback):
    repo, _ = _repo()
    seg = repo.get_segment(seg_id)
    repo.record_event("clip_feedback", task_id=seg["task_id"] if seg else None,
                      segment_id=seg_id, payload=body.payload)
    return {"ok": True}


class Review(BaseModel):
    action: str  # approve | reject


@router.post("/assets/{asset_id}/review")
def review(asset_id: str, body: Review):
    repo, _ = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    if body.action == "approve":
        repo.update_asset(asset_id, status="kept")
        repo.set_segment_status(asset["segment_id"], "kept")
        repo.record_event("clip_kept", task_id=asset["task_id"],
                          segment_id=asset["segment_id"], asset_id=asset_id)
    elif body.action == "reject":
        repo.update_asset(asset_id, status="rejected")
        repo.set_segment_status(asset["segment_id"], "rejected")
        repo.record_event("clip_rejected", task_id=asset["task_id"],
                          segment_id=asset["segment_id"], asset_id=asset_id)
    else:
        raise HTTPException(400, "unknown action")
    repo.record_audit(body.action, task_id=asset["task_id"], payload={"asset_id": asset_id})
    return {"ok": True, "status": repo.get_asset(asset_id)["status"]}


@router.get("/analytics/summary")
def summary():
    repo, _ = _repo()
    rows = repo.conn.execute(
        "SELECT event, COUNT(*) c FROM acs_asset_metrics GROUP BY event").fetchall()
    counts = {r["event"]: r["c"] for r in rows}
    return {"kept": counts.get("clip_kept", 0), "rejected": counts.get("clip_rejected", 0),
            "events": counts}
