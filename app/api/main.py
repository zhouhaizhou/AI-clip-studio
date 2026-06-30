import os
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from app.core import db
from app.core.config import load_config
from app.core.storage import LocalStorage

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))


def create_app() -> FastAPI:
    config = load_config()
    conn0 = db.connect(config.db_path)
    db.migrate(conn0)
    conn0.close()
    app = FastAPI(title="AI Clip Studio")
    app.state.config = config

    @app.get("/health")
    def health():
        try:
            conn = db.connect(config.db_path)
            conn.execute("SELECT 1")
            conn.close()
            return {"ok": True, "db": config.db_path, "storage": config.storage_dir,
                    "version": "0.0.1"}
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=503)

    @app.get("/files/{key:path}")
    def files(key: str):
        storage = LocalStorage(config.storage_dir)
        path = os.path.join(storage.root, key)
        if not os.path.exists(path):
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path)

    @app.get("/")
    def index():
        return FileResponse(os.path.join(ROOT, "web", "index.html"))

    @app.get("/app.js")
    def app_js():
        return FileResponse(os.path.join(ROOT, "web", "app.js"),
                            media_type="application/javascript")

    @app.get("/styles.css")
    def styles_css():
        return FileResponse(os.path.join(ROOT, "web", "styles.css"), media_type="text/css")

    from app.api import tasks, uploads, review, metrics, sse
    app.include_router(tasks.router)
    app.include_router(uploads.router)
    app.include_router(review.router)
    app.include_router(metrics.router)
    app.include_router(sse.router)
    return app


app = create_app()
