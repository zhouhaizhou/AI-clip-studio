import time
from dataclasses import dataclass, field
from typing import Optional
from app.core import queue
from app.core.errors import AcsError
from app.worker import steps


@dataclass
class Ctx:
    task_id: str
    task: dict
    repo: object
    storage: object
    config: object
    providers: dict
    owner: str
    probe: Optional[object] = None
    transcript: Optional[object] = None
    topics: list = field(default_factory=list)
    highlights: list = field(default_factory=list)


def _step(ctx: Ctx, name: str, phase: str, fn):
    if queue.is_cancelled(ctx.repo.conn, ctx.task_id):
        raise AcsError("TASK_CANCELLED")
    queue.heartbeat(ctx.repo.conn, ctx.task_id, ctx.owner)
    ctx.repo.set_phase(ctx.task_id, phase)
    started = time.time()
    try:
        fn(ctx)
    except AcsError as e:
        ctx.repo.record_step_run(ctx.task_id, name, "failed", started, time.time(),
                                 error_type=e.code, error_message=e.message)
        raise
    ctx.repo.record_step_run(ctx.task_id, name, "succeeded", started, time.time())


def run_first_half(ctx: Ctx):
    _step(ctx, "prepare_video", "probing", steps.prepare_video)
    _step(ctx, "extract_audio", "extracting_audio", steps.extract_audio)
    _step(ctx, "transcribe_audio", "transcribing", steps.transcribe_audio)
    _step(ctx, "segment_transcript", "analyzing", steps.segment_transcript)
    _step(ctx, "analyze_highlights", "analyzing", steps.analyze_highlights)


def run_pipeline(ctx: Ctx):
    run_first_half(ctx)
    _step(ctx, "analyze_visual_track", "analyzing", steps.analyze_visual_track)
    _step(ctx, "build_clip_drafts", "rendering_preview", steps.build_clip_drafts)
    _step(ctx, "build_subtitles", "rendering_preview", steps.build_subtitles)
    _step(ctx, "render_clip_previews", "rendering_preview", steps.render_clip_previews)
    _step(ctx, "quality_check", "rendering_preview", steps.quality_check)
    _step(ctx, "persist_assets", "ready_for_review", steps.persist_assets)
