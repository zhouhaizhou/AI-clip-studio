from app.core import subtitles
from app.core.schemas import Transcript


def test_chinese_line_break():
    lines = subtitles.chinese_line_break("一二三四五六七八九十一二三四五六七八", max_chars=8)
    assert all(len(l) <= 8 for l in lines)
    assert "".join(lines) == "一二三四五六七八九十一二三四五六七八"


def test_line_break_prefers_punctuation():
    lines = subtitles.chinese_line_break("第一点很重要，第二点也关键。", max_chars=16)
    assert lines[0].endswith("，")
    assert all(len(l) <= 16 for l in lines)


def test_line_break_hard_wrap_when_no_punct():
    lines = subtitles.chinese_line_break("一二三四五六七八九十一二三四五六七八", max_chars=8)
    assert all(len(l) <= 8 for l in lines)
    assert "".join(lines) == "一二三四五六七八九十一二三四五六七八"


def test_build_clip_vtt_zeroes_timeline():
    t = Transcript(language="zh-CN", provider="mock", segments=[
        {"id": "s1", "text": "第一句", "start_ms": 10000, "end_ms": 12000},
        {"id": "s2", "text": "第二句", "start_ms": 12000, "end_ms": 14000},
        {"id": "s3", "text": "片外", "start_ms": 40000, "end_ms": 42000},
    ])
    vtt = subtitles.build_clip_vtt(t, 10000, 14000)
    assert vtt.startswith("WEBVTT")
    assert "00:00:00.000 --> 00:00:02.000" in vtt
    assert "片外" not in vtt
