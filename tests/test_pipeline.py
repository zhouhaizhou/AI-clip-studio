import os
import pytest
from app.core import db, ffmpeg
from app.core.config import load_config
from app.core.repository import Repo
from app.core.storage import LocalStorage
from app.worker import providers, pipeline

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def build_ctx(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    repo = Repo(conn)
    storage = LocalStorage(str(tmp_path / "storage"))
    cfg = load_config()
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=20)
    tid = repo.create_task(source_path=src, title="演示", clip_count=4,
                           target_durations=(15,))
    task = repo.get_task(tid)
    return pipeline.Ctx(task_id=tid, task=task, repo=repo, storage=storage, config=cfg,
                        providers=providers.get_providers(cfg), owner="w1")


def test_first_half_produces_artifacts(tmp_path):
    ctx = build_ctx(tmp_path)
    pipeline.run_first_half(ctx)
    assert ctx.storage.exists(ctx.storage.key("tasks", ctx.task_id, "artifacts", "probe.json"))
    assert ctx.storage.exists(ctx.storage.key("tasks", ctx.task_id, "artifacts", "transcript.json"))
    hi = ctx.storage.read_json(ctx.storage.key("tasks", ctx.task_id, "artifacts", "highlights.json"))
    assert len(hi) >= 1
    assert len(ctx.repo.list_segments(ctx.task_id)) == len(hi)
