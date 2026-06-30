from app.core.schemas import HighlightCandidate
from app.worker.providers.base import HighlightProvider


class MockHighlight(HighlightProvider):
    name = "mock"
    prompt_version = "mock-hl-v1"

    def detect(self, transcript, topic_segments, content_type, clip_count, duration_range):
        lo, hi = duration_range
        last_end = transcript.segments[-1].end_ms if transcript.segments else 0
        out = []
        n = min(clip_count, max(0, len(topic_segments)))
        for i in range(n):
            seg = topic_segments[i]
            start = seg.start_ms
            end = min(seg.start_ms + hi, last_end or seg.end_ms)
            if end - start < lo:
                end = start + lo
            text = " ".join(s.text for s in transcript.segments
                            if s.start_ms >= start and s.end_ms <= end) or seg.text
            out.append(HighlightCandidate(
                start_ms=start, end_ms=end,
                title=f"高光候选 {i + 1}", hook="前 3 秒抛出一个值得停下来的问题。",
                transcript_text=text, score=round(90 - i * 4, 1),
                reason="开头有问题、中段有观点、结尾可复述，适合独立发布。",
                type="knowledge", tags=["观点", "方法论"], risks=[]))
        return out
