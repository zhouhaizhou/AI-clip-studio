import json as _json
import time
from app.core import ffmpeg, subtitles
from app.core.errors import AcsError
from app.core.schemas import TopicSegment, QualityReport, QualityIssue, validate_highlights


def _k(ctx, *parts):
    return ctx.storage.key("tasks", ctx.task_id, *parts)


# ---- first half: prepare → highlights ----

def prepare_video(ctx):
    src = ctx.task["source_path"]
    probe = ffmpeg.ffprobe(src)
    if not probe.has_audio:
        raise AcsError("MEDIA_NO_AUDIO")
    if probe.duration_ms > ctx.config.max_input_seconds * 1000:
        raise AcsError("INPUT_TOO_LONG")
    ctx.probe = probe
    ctx.storage.write_json(_k(ctx, "artifacts", "probe.json"), probe.model_dump())


def extract_audio(ctx):
    src = ctx.task["source_path"]
    out = ctx.storage.path(_k(ctx, "audio", "source.wav"))
    ffmpeg.extract_audio(src, out)


def transcribe_audio(ctx):
    asr = ctx.providers["asr"]
    wav = ctx.storage.path(_k(ctx, "audio", "source.wav"))
    transcript = asr.transcribe(wav, duration_ms=ctx.probe.duration_ms)
    ctx.transcript = transcript
    ctx.storage.write_json(_k(ctx, "artifacts", "transcript.json"), transcript.model_dump())
    ctx.repo.record_prompt_run(ctx.task_id, "transcribe_audio", asr.name, "mock-1",
                               "asr-v0", None, None, None, 0.0)


def segment_transcript(ctx):
    segs = ctx.transcript.segments
    topics = []
    for i in range(0, len(segs), 2):
        chunk = segs[i:i + 2]
        topics.append(TopicSegment(
            id=f"t{i // 2}", start_ms=chunk[0].start_ms, end_ms=chunk[-1].end_ms,
            text="".join(c.text for c in chunk), summary=chunk[0].text[:20],
            keywords=["观点"]))
    ctx.topics = topics
    ctx.storage.write_json(_k(ctx, "artifacts", "topic_segments.json"),
                           [t.model_dump() for t in topics])


def analyze_highlights(ctx):
    hp = ctx.providers["highlight"]
    durs = ctx.task.get("target_durations_json")
    target_durs = _json.loads(durs) if durs else [30]
    lo = min(target_durs) * 1000
    hi = max(max(target_durs) * 1000, lo + 5000)
    cands = hp.detect(ctx.transcript, ctx.topics, ctx.task.get("category") or "knowledge",
                      clip_count=ctx.task["clip_count"], duration_range=(lo, hi))
    cands = validate_highlights([c.model_dump() for c in cands])
    if not cands:
        raise AcsError("HIGHLIGHT_EMPTY")
    ctx.highlights = cands
    ctx.storage.write_json(_k(ctx, "artifacts", "highlights.json"),
                           [c.model_dump() for c in cands])
    for c in cands:
        ctx.repo.create_segment(ctx.task_id, c)
    from app.core import pricing
    usage = getattr(hp, "last_usage", None)
    in_tok = usage.get("input_tokens") if usage else None
    out_tok = usage.get("output_tokens") if usage else None
    model = getattr(hp, "model", "mock")
    ctx.repo.record_prompt_run(ctx.task_id, "analyze_highlights", hp.name, model,
                               hp.prompt_version, None, in_tok, out_tok,
                               pricing.cost(model, in_tok, out_tok))


# ---- second half: visual → drafts → subtitles → render → quality → persist ----

def analyze_visual_track(ctx):
    crop = ctx.providers["crop"]
    segs = ctx.repo.list_segments(ctx.task_id)
    clips = [{"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"]} for s in segs]
    cfg = crop.analyze(ctx.task["source_path"], clips, "9:16")
    ctx.storage.write_json(_k(ctx, "artifacts", "visual_track.json"), cfg)


def build_clip_drafts(ctx):
    target_durs = _json.loads(ctx.task["target_durations_json"])
    for s in ctx.repo.list_segments(ctx.task_id):
        for d in target_durs:
            ctx.repo.create_asset(ctx.task_id, s["id"], d, "9:16", "zh-CN")


def build_subtitles(ctx):
    seg_by_id = {s["id"]: s for s in ctx.repo.list_segments(ctx.task_id)}
    for a in ctx.repo.list_assets(ctx.task_id):
        s = seg_by_id[a["segment_id"]]
        vtt = subtitles.build_clip_vtt(ctx.transcript, s["start_ms"], s["end_ms"])
        key = _k(ctx, "clips", f'{a["segment_id"]}_{a["duration"]}.vtt')
        ctx.storage.write_text(key, vtt)
        ctx.repo.update_asset(a["id"], subtitle_path=key)


def render_clip_previews(ctx):
    seg_by_id = {s["id"]: s for s in ctx.repo.list_segments(ctx.task_id)}
    for a in ctx.repo.list_assets(ctx.task_id):
        s = seg_by_id[a["segment_id"]]
        end = min(s["end_ms"], s["start_ms"] + a["duration"] * 1000)
        out_key = _k(ctx, "clips", f'{a["segment_id"]}_{a["duration"]}_9x16.mp4')
        out_path = ctx.storage.path(out_key)
        ctx.repo.update_asset(a["id"], status="preview_rendering")
        try:
            ffmpeg.cut_clip(ctx.task["source_path"], s["start_ms"], end, out_path,
                            width=540, height=960)
            ctx.repo.update_asset(a["id"], status="preview_ready", preview_path=out_key)
        except AcsError as e:
            ctx.repo.update_asset(a["id"], status="render_failed")
            ctx.repo.record_step_run(ctx.task_id, "render_clip_previews", "failed",
                                     time.time(), time.time(), error_type=e.code,
                                     error_message=e.message)


def quality_check(ctx):
    issues = []
    for a in ctx.repo.list_assets(ctx.task_id):
        if a["status"] != "preview_ready" or not a.get("preview_path"):
            issues.append(QualityIssue(level="error", code="RENDER_FAILED",
                          message="预览未生成", asset_id=a["id"]))
            continue
        if not ctx.storage.exists(a["preview_path"]):
            issues.append(QualityIssue(level="error", code="RENDER_FAILED",
                          message="预览文件缺失", asset_id=a["id"]))
    report = QualityReport(issues=issues, ok=not any(i.level == "error" for i in issues))
    ctx.storage.write_json(_k(ctx, "quality.json"), report.model_dump())


def persist_assets(ctx):
    ctx.repo.set_phase(ctx.task_id, "ready_for_review")
