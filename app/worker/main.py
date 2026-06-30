import sys
import time
from typing import Optional
from app.core import db, queue
from app.core.config import load_config
from app.core.errors import AcsError
from app.core.repository import Repo
from app.core.storage import LocalStorage
from app.worker import providers, pipeline


def process_one(conn, config, owner: str = "worker-1") -> Optional[str]:
    task = queue.claim_next(conn, owner)
    if not task:
        return None
    tid = task["id"]
    repo = Repo(conn)
    storage = LocalStorage(config.storage_dir)
    ctx = pipeline.Ctx(task_id=tid, task=task, repo=repo, storage=storage, config=config,
                       providers=providers.get_providers(config), owner=owner)
    try:
        pipeline.run_pipeline(ctx)
        queue.finish(conn, tid, "succeeded")
    except AcsError as e:
        if e.code == "TASK_CANCELLED" or queue.is_cancelled(conn, tid):
            queue.finish(conn, tid, "cancelled", error_type="TASK_CANCELLED")
        else:
            queue.finish(conn, tid, "failed", error_type=e.code, error_message=e.message)
    except Exception as e:  # 兜底，避免 worker 崩
        queue.finish(conn, tid, "failed", error_type="INTERNAL", error_message=str(e)[:500])
    return tid


def run(once: bool = False):
    config = load_config()
    conn = db.connect(config.db_path)
    db.migrate(conn)
    owner = f"worker-{int(time.time())}"
    while True:
        queue.reclaim_expired(conn, max_attempts=config.max_attempts)
        done = process_one(conn, config, owner)
        if once:
            return
        if not done:
            time.sleep(1.0)


if __name__ == "__main__":
    run(once="--once" in sys.argv)
