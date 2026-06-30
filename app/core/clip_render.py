from app.core import ffmpeg, subtitles


def asset_bounds(segment: dict, asset: dict):
    start = segment["start_ms"]
    end = min(segment["end_ms"], start + asset["duration"] * 1000)
    return start, max(end, start + 1)


def _render_clip(storage, source_path, task_id, segment, asset,
                 suffix, width, height, transcript):
    start, end = asset_bounds(segment, asset)
    seg_id = asset["segment_id"]
    dur = asset["duration"]
    out_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}_{suffix}.mp4")
    ffmpeg.cut_clip(source_path, start, end, storage.path(out_key), width=width, height=height)
    subtitle_key = None
    if transcript is not None:
        vtt = subtitles.build_clip_vtt(transcript, start, end)
        subtitle_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}.vtt")
        storage.write_text(subtitle_key, vtt)
    return out_key, subtitle_key


def render_asset_preview(storage, source_path, task_id, segment, asset,
                         transcript=None, width=540, height=960):
    return _render_clip(storage, source_path, task_id, segment, asset,
                        "9x16", width, height, transcript)


def render_asset_final(storage, source_path, task_id, segment, asset, transcript=None):
    return _render_clip(storage, source_path, task_id, segment, asset,
                        "final", 1080, 1920, transcript)
