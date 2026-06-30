from app.core.config import load_config
from app.core.schemas import Transcript, TopicSegment, validate_highlights
from app.worker import providers


def test_mock_asr_deterministic():
    p = providers.get_providers(load_config())["asr"]
    t1 = p.transcribe("x.wav", duration_ms=12000)
    t2 = p.transcribe("x.wav", duration_ms=12000)
    assert t1.segments == t2.segments and t1.segments[0].start_ms == 0
    assert isinstance(t1, Transcript)


def test_mock_highlight_schema_valid_and_bounded():
    cfg = load_config()
    p = providers.get_providers(cfg)
    t = p["asr"].transcribe("x.wav", duration_ms=120000)
    topics = [TopicSegment(id=f"t{i}", start_ms=i * 10000, end_ms=(i + 1) * 10000,
                           text="观点", summary="s", keywords=["k"]) for i in range(12)]
    hs = p["highlight"].detect(t, topics, "knowledge", clip_count=8, duration_range=(20000, 90000))
    assert 1 <= len(hs) <= 8
    validate_highlights([h.model_dump() for h in hs])


def test_center_crop():
    p = providers.get_providers(load_config())["crop"]
    cfg = p.analyze("x.mp4", [{"id": "seg1", "start_ms": 0, "end_ms": 30000}])
    assert cfg["seg1"]["mode"] == "center"
