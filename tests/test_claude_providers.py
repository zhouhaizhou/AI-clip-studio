import json
import pytest
from app.core.config import load_config
from app.core.errors import AcsError
from app.core.schemas import Transcript, TopicSegment, HighlightCandidate
from app.worker.providers.claude_highlight import ClaudeHighlight
from app.worker.providers.claude_packaging import ClaudePackaging
from app.worker import providers


class _Block:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Usage:
    input_tokens = 120
    output_tokens = 60


class _Resp:
    def __init__(self, text):
        self.content = [_Block(text)]
        self.usage = _Usage()


class _Msgs:
    def __init__(self, text):
        self._text = text

    def create(self, **kw):
        return _Resp(self._text)


class _Client:
    def __init__(self, text):
        self.messages = _Msgs(text)


def _transcript():
    return Transcript(language="zh-CN", provider="mock", segments=[
        {"id": f"s{i}", "text": f"第{i}句观点。", "start_ms": i * 5000, "end_ms": (i + 1) * 5000}
        for i in range(8)])


def test_claude_highlight_parses_and_validates(monkeypatch):
    hl = ClaudeHighlight()
    payload = {"highlights": [{
        "start_ms": 0, "end_ms": 30000, "title": "标题", "hook": "钩子",
        "transcript_text": "...", "score": 82.0, "reason": "理由",
        "type": "knowledge", "tags": ["观点"], "risks": []}]}
    monkeypatch.setattr(hl, "_client", lambda: _Client(json.dumps(payload, ensure_ascii=False)))
    t = _transcript()
    topics = [TopicSegment(id="t0", start_ms=0, end_ms=40000, text="x", summary="s", keywords=["k"])]
    out = hl.detect(t, topics, "knowledge", clip_count=5, duration_range=(20000, 90000))
    assert len(out) == 1 and out[0].score == 82.0
    assert hl.last_usage["input_tokens"] == 120


def test_claude_highlight_retries_once_then_raises(monkeypatch):
    hl = ClaudeHighlight()
    monkeypatch.setattr(hl, "_client", lambda: _Client('{"highlights": [{"bad": 1}]}'))
    with pytest.raises(AcsError) as e:
        hl.detect(_transcript(), [], "knowledge", clip_count=5, duration_range=(20000, 90000))
    assert e.value.code == "LLM_SCHEMA_INVALID"


def test_claude_packaging(monkeypatch):
    pk = ClaudePackaging()
    payload = {"variants": [{"title": "T", "hook": "H", "cover_text": "C",
                             "recommendation": "R", "tags": ["a"], "risk_level": "low"}]}
    monkeypatch.setattr(pk, "_client", lambda: _Client(json.dumps(payload, ensure_ascii=False)))
    hc = HighlightCandidate(start_ms=0, end_ms=30000, title="t", hook="h",
                            transcript_text="...", score=70, reason="r", type="knowledge", tags=["a"])
    out = pk.generate(hc, "...")
    assert out[0]["title"] == "T" and pk.last_usage["output_tokens"] == 60


def test_factory_selects_claude(monkeypatch):
    monkeypatch.setenv("ACS_HIGHLIGHT_PROVIDER", "claude")
    monkeypatch.setenv("ACS_PACKAGING_PROVIDER", "claude")
    p = providers.get_providers(load_config())
    assert p["highlight"].__class__.__name__ == "ClaudeHighlight"
    assert p["packaging"].__class__.__name__ == "ClaudePackaging"
