from app.core.schemas import Transcript


_PUNCT = "，。！？；、,.!?;"


def chinese_line_break(text: str, max_chars: int = 16):
    text = text.strip()
    if not text:
        return [""]
    lines = []
    cur = ""
    for ch in text:
        cur += ch
        if len(cur) >= max_chars:
            lines.append(cur)
            cur = ""
        elif ch in _PUNCT and len(cur) >= 2:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return lines or [""]


def _ts(ms: int) -> str:
    ms = max(0, ms)
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    msec = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d}.{msec:03d}"


def build_clip_vtt(transcript: Transcript, start_ms: int, end_ms: int, max_chars: int = 16) -> str:
    cues = []
    idx = 1
    for seg in transcript.segments:
        if seg.end_ms <= start_ms or seg.start_ms >= end_ms:
            continue
        a = max(seg.start_ms, start_ms) - start_ms
        b = min(seg.end_ms, end_ms) - start_ms
        text = "\n".join(chinese_line_break(seg.text, max_chars))
        cues.append(f"{idx}\n{_ts(a)} --> {_ts(b)}\n{text}\n")
        idx += 1
    return "WEBVTT\n\n" + "\n".join(cues)
