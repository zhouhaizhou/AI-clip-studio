import os
from fastapi import APIRouter, UploadFile, File, HTTPException
from app.core import ids
from app.core.config import load_config
from app.core.storage import LocalStorage

router = APIRouter(prefix="/api/clips")


@router.post("/uploads")
async def upload(file: UploadFile = File(...)):
    cfg = load_config()
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in cfg.allowed_exts:
        raise HTTPException(400, "INPUT_UNSUPPORTED_FORMAT")
    storage = LocalStorage(cfg.storage_dir)
    key = storage.key("tasks", "_uploads", f"{ids.new_id('up')}{ext}")
    path = storage.path(key)
    size = 0
    with open(path, "wb") as out:
        while True:
            chunk = await file.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > cfg.max_input_bytes:
                out.close()
                os.remove(path)
                raise HTTPException(400, "INPUT_TOO_LONG")
            out.write(chunk)
    return {"path": path, "key": key, "size": size}
