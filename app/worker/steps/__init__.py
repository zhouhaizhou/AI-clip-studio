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
    ctx.repo.record_prompt_run(ctx.task_id, "analyze_highlights", hp.name, "mock",
                               hp.prompt_version, None, None, None, 0.0)
