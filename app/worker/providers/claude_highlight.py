import json
from typing import Optional
from app.core.errors import AcsError
from app.core.schemas import validate_highlights
from app.worker.providers.base import HighlightProvider

_HL_ITEM = {
    "type": "object",
    "properties": {
        "start_ms": {"type": "integer"}, "end_ms": {"type": "integer"},
        "title": {"type": "string"}, "hook": {"type": "string"},
        "transcript_text": {"type": "string"}, "score": {"type": "number"},
        "reason": {"type": "string"}, "type": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["start_ms", "end_ms", "title", "hook", "transcript_text",
                 "score", "reason", "type", "tags", "risks"],
    "additionalProperties": False,
}
_HL_SCHEMA = {
    "type": "object",
    "properties": {"highlights": {"type": "array", "items": _HL_ITEM}},
    "required": ["highlights"],
    "additionalProperties": False,
}

_SYSTEM = (
    "你是中文短视频选题编辑。从长视频转写里挑出能独立发布的高光片段，"
    "不要找摘要。每条要有前3秒钩子、清晰观点、可复述结论；不确定就给低分，不硬凑数量；"
    "标题不得编造视频没表达的观点；起止点尽量落在句子边界，不卡半句。"
)


class ClaudeHighlight(HighlightProvider):
    name = "claude"
    prompt_version = "claude-hl-v1"

    def __init__(self, model: str = "claude-opus-4-8"):
        self.model = model
        self._c = None
        self.last_usage: Optional[dict] = None

    def _client(self):
        if self._c is None:
            import anthropic
            self._c = anthropic.Anthropic()
        return self._c

    def _build_prompt(self, transcript, topic_segments, content_type, clip_count, duration_range):
        lo, hi = duration_range
        lines = [f"[{s.start_ms}-{s.end_ms}] {s.text}" for s in transcript.segments]
        return (
            f"内容类型: {content_type}\n"
            f"目标片段数: 最多 {clip_count}\n"
            f"单条时长范围(ms): {lo}-{hi}\n"
            f"转写(每行 [起ms-止ms] 文本):\n" + "\n".join(lines) +
            "\n\n输出 JSON: {\"highlights\": [...]}，每条含 "
            "start_ms,end_ms,title,hook,transcript_text,score(0-100),reason,type,tags,risks。"
        )

    def _call(self, prompt):
        resp = self._client().messages.create(
            model=self.model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"format": {"type": "json_schema", "schema": _HL_SCHEMA}},
        )
        text = next(b.text for b in resp.content if getattr(b, "type", None) == "text")
        u = getattr(resp, "usage", None)
        self.last_usage = {"input_tokens": getattr(u, "input_tokens", None),
                           "output_tokens": getattr(u, "output_tokens", None)} if u else None
        return json.loads(text).get("highlights", [])

    def _snap(self, transcript, items):
        bounds = sorted({s.start_ms for s in transcript.segments} |
                        {s.end_ms for s in transcript.segments})
        if not bounds:
            return items

        def nearest(v):
            return min(bounds, key=lambda b: abs(b - v))

        for it in items:
            if not (isinstance(it, dict) and "start_ms" in it and "end_ms" in it):
                continue  # 畸形项交给 validate_highlights 统一抛 LLM_SCHEMA_INVALID
            it["start_ms"] = nearest(it["start_ms"])
            it["end_ms"] = max(nearest(it["end_ms"]), it["start_ms"] + 1)
        return items

    def detect(self, transcript, topic_segments, content_type, clip_count, duration_range):
        prompt = self._build_prompt(transcript, topic_segments, content_type, clip_count, duration_range)
        last_err = None
        for _ in range(2):  # 自动重试一次
            try:
                raw = self._call(prompt)
                return validate_highlights(self._snap(transcript, raw))
            except AcsError as e:
                if e.code != "LLM_SCHEMA_INVALID":
                    raise
                last_err = e
        raise last_err
