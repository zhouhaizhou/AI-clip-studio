import json
from typing import Optional
from app.worker.providers.base import PackagingProvider

_VAR_ITEM = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "hook": {"type": "string"},
        "cover_text": {"type": "string"}, "recommendation": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "risk_level": {"type": "string"},
    },
    "required": ["title", "hook", "cover_text", "recommendation", "tags", "risk_level"],
    "additionalProperties": False,
}
_PKG_SCHEMA = {
    "type": "object",
    "properties": {"variants": {"type": "array", "items": _VAR_ITEM}},
    "required": ["variants"],
    "additionalProperties": False,
}

_SYSTEM = (
    "你是中文短视频运营。基于给定高光片段，写出适合竖屏发布的标题、前3秒钩子、"
    "封面文案(<=12字)、一句推荐语、标签和风险等级(low/mid/high)。不得编造片段没有的信息。"
)


class ClaudePackaging(PackagingProvider):
    name = "claude"
    prompt_version = "claude-pkg-v1"

    def __init__(self, model: str = "claude-opus-4-8"):
        self.model = model
        self._c = None
        self.last_usage: Optional[dict] = None

    def _client(self):
        if self._c is None:
            import anthropic
            self._c = anthropic.Anthropic()
        return self._c

    def generate(self, candidate, transcript_text, platform_style=None, variants=1):
        prompt = (
            f"片段标题候选: {candidate.title}\n钩子候选: {candidate.hook}\n"
            f"平台风格: {platform_style or '通用'}\n变体数: {variants}\n"
            f"片段转写: {transcript_text[:1200]}\n"
            "输出 JSON: {\"variants\": [...]}。"
        )
        resp = self._client().messages.create(
            model=self.model,
            max_tokens=4000,
            thinking={"type": "adaptive"},
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"format": {"type": "json_schema", "schema": _PKG_SCHEMA}},
        )
        text = next(b.text for b in resp.content if getattr(b, "type", None) == "text")
        u = getattr(resp, "usage", None)
        self.last_usage = {"input_tokens": getattr(u, "input_tokens", None),
                           "output_tokens": getattr(u, "output_tokens", None)} if u else None
        return json.loads(text).get("variants", [])
