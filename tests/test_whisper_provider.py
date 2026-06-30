import os
import pytest
from app.core.schemas import Transcript
from app.worker.providers.whisper import WhisperAsr


class _W:
    def __init__(self, word, start, end, prob=0.9):
        self.word, self.start, self.end, self.probability = word, start, end, prob


class _Seg:
    def __init__(self, text, start, end, words):
        self.text, self.start, self.end, self.words = text, start, end, words


class _Info:
    language = "zh"


class _FakeModel:
    def transcribe(self, audio_path, language=None, word_timestamps=False):
        seg = _Seg(" 你好世界。", 0.0, 1.5,
                   [_W("你好", 0.0, 0.8), _W("世界", 0.8, 1.5)] if word_timestamps else None)
        return [seg], _Info()


def test_whisper_maps_to_transcript(monkeypatch):
    asr = WhisperAsr(model_size="base")
    monkeypatch.setattr(asr, "_load", lambda: _FakeModel())
    t = asr.transcribe("x.wav", duration_ms=1500, language="zh-CN", need_word_timestamps=True)
    assert isinstance(t, Transcript)
    assert t.provider == "faster-whisper" and t.language == "zh"
    assert t.segments[0].text == "你好世界。"
    assert t.segments[0].start_ms == 0 and t.segments[0].end_ms == 1500
    assert t.segments[0].words[0].text == "你好" and t.segments[0].words[1].end_ms == 1500


def test_factory_selects_whisper(monkeypatch):
    monkeypatch.setenv("ACS_ASR_PROVIDER", "whisper")
    from app.core.config import load_config
    from app.worker import providers
    p = providers.get_providers(load_config())["asr"]
    assert p.__class__.__name__ == "WhisperAsr"


@pytest.mark.skipif(os.environ.get("ACS_RUN_WHISPER") != "1",
                    reason="真实模型集成测试：需 ACS_RUN_WHISPER=1 + faster-whisper + 真实音频")
def test_whisper_real_smoke(tmp_path):
    from app.core import ffmpeg
    src = ffmpeg.make_synth_sample(str(tmp_path / "in.mp4"), seconds=3)
    wav = ffmpeg.extract_audio(src, str(tmp_path / "a.wav"))
    t = WhisperAsr(model_size="base").transcribe(wav, duration_ms=3000)
    assert isinstance(t, Transcript)
