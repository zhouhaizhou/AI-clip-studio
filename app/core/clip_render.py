from app.core import ffmpeg, subtitles


def asset_bounds(segment: dict, asset: dict):
    start = segment["start_ms"]
    end = min(segment["end_ms"], start + asset["duration"] * 1000)
    return start, max(end, start + 1)


def render_asset_preview(storage, source_path, task_id, segment, asset,
                         transcript=None, width=540, height=960):
    start, end = asset_bounds(segment, asset)
    seg_id = asset["segment_id"]
    dur = asset["duration"]
    preview_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}_9x16.mp4")
    ffmpeg.cut_clip(source_path, start, end, storage.path(preview_key),
                    width=width, height=height)
    subtitle_key = None
    if transcript is not None:
        vtt = subtitles.build_clip_vtt(transcript, start, end)
        subtitle_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}.vtt")
        storage.write_text(subtitle_key, vtt)
    return preview_key, subtitle_key
