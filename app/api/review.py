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
    old = repo.get_segment(seg_id)
    repo.update_segment_fields(seg_id, status="edited", **fields)
    seg = repo.get_segment(seg_id)
    repo.record_audit("edit_segment", task_id=seg["task_id"] if seg else None, payload=fields)
    if "title" in fields and seg:
        repo.record_event("title_edited", task_id=seg["task_id"], segment_id=seg_id)
    if "hook" in fields and seg:
        repo.record_event("hook_edited", task_id=seg["task_id"], segment_id=seg_id)
    if ("start_ms" in fields or "end_ms" in fields) and seg:
        for a in repo.list_assets(seg["task_id"]):
            if a["segment_id"] == seg_id:
                repo.update_asset(a["id"], status="edited")
        repo.record_event(
            "clip_trimmed", task_id=seg["task_id"], segment_id=seg_id,
            payload={"old": {"start_ms": old["start_ms"], "end_ms": old["end_ms"]} if old else {},
                     "new": {"start_ms": seg["start_ms"], "end_ms": seg["end_ms"]}})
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


from app.core import clip_render
from app.core.errors import AcsError
from app.core.schemas import Transcript


@router.post("/assets/{asset_id}/rerender")
def rerender(asset_id: str):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    seg = repo.get_segment(asset["segment_id"])
    task = repo.get_task(asset["task_id"])
    if not seg or not task:
        raise HTTPException(404, "segment/task not found")
    transcript = None
    tkey = storage.key("tasks", task["id"], "artifacts", "transcript.json")
    if storage.exists(tkey):
        transcript = Transcript.model_validate(storage.read_json(tkey))
    repo.update_asset(asset_id, status="preview_rendering")
    try:
        preview_key, sub_key = clip_render.render_asset_preview(
            storage, task["source_path"], task["id"], seg, asset, transcript=transcript)
    except AcsError as e:
        repo.update_asset(asset_id, status="render_failed")
        raise HTTPException(400, e.code)
    repo.update_asset(asset_id, status="preview_ready", preview_path=preview_key,
                      **({"subtitle_path": sub_key} if sub_key else {}))
    repo.record_event("preview_rendered", task_id=task["id"], segment_id=seg["id"], asset_id=asset_id)
    repo.record_audit("edit_boundary", task_id=task["id"], payload={"asset_id": asset_id})
    return {"ok": True, "status": "preview_ready", "previewUrl": storage.public_url(preview_key)}


def _export_asset(repo, storage, asset):
    seg = repo.get_segment(asset["segment_id"])
    task = repo.get_task(asset["task_id"])
    if not seg or not task:
        return None
    repo.update_asset(asset["id"], status="exporting")
    final_key, _ = clip_render.render_asset_final(storage, task["source_path"], task["id"], seg, asset)
    repo.update_asset(asset["id"], status="exported", final_path=final_key)
    repo.record_event("clip_exported", task_id=task["id"], segment_id=seg["id"], asset_id=asset["id"])
    repo.record_audit("export", task_id=task["id"], payload={"asset_id": asset["id"]})
    return storage.public_url(final_key)


@router.post("/assets/{asset_id}/export")
def export_asset(asset_id: str):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    try:
        url = _export_asset(repo, storage, asset)
    except AcsError as e:
        repo.update_asset(asset_id, status="render_failed")
        raise HTTPException(400, e.code)
    if not url:
        raise HTTPException(404, "segment/task not found")
    return {"ok": True, "status": "exported", "finalUrl": url}


@router.post("/tasks/{task_id}/export")
def export_task(task_id: str):
    repo, storage = _repo()
    out = []
    for a in repo.list_assets(task_id):
        if a["status"] == "kept":
            url = _export_asset(repo, storage, a)
            if url:
                out.append({"asset_id": a["id"], "finalUrl": url})
    return {"ok": True, "exported": out}


class SubtitleEdit(BaseModel):
    vtt: str


@router.patch("/assets/{asset_id}/subtitle")
def edit_subtitle(asset_id: str, body: SubtitleEdit):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    key = storage.key("tasks", asset["task_id"], "clips",
                      f'{asset["segment_id"]}_{asset["duration"]}.vtt')
    old = storage.read_text(key) if storage.exists(key) else ""
    storage.write_text(key, body.vtt)
    repo.update_asset(asset_id, status="edited", subtitle_path=key)
    repo.record_event("subtitle_edited", task_id=asset["task_id"], segment_id=asset["segment_id"],
                      asset_id=asset_id,
                      payload={"changed_chars": abs(len(body.vtt) - len(old)), "total_chars": len(body.vtt)})
    return {"ok": True}
