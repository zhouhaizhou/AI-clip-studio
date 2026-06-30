import pytest
from app.core import schemas
from app.core.errors import AcsError


def test_highlight_valid():
    items = [{"start_ms": 1000, "end_ms": 31000, "title": "标题", "hook": "钩子",
              "transcript_text": "...", "score": 80.0, "reason": "理由", "type": "knowledge",
              "tags": ["观点"]}]
    out = schemas.validate_highlights(items)
    assert out[0].score == 80.0 and out[0].risks == []


def test_highlight_invalid_raises():
    with pytest.raises(AcsError) as e:
        schemas.validate_highlights([{"start_ms": 1, "title": "x"}])
    assert e.value.code == "LLM_SCHEMA_INVALID"


def test_transcript_model():
    t = schemas.Transcript(language="zh-CN", provider="mock",
                           segments=[{"id": "s1", "text": "你好", "start_ms": 0, "end_ms": 1000}])
    assert t.segments[0].text == "你好"
