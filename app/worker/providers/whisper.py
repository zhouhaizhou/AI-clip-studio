from app.core.schemas import Transcript, TranscriptSegment, TranscriptWord
from app.worker.providers.base import AsrProvider


class WhisperAsr(AsrProvider):
    name = "faster-whisper"

    def __init__(self, model_size: str = "base", device: str = "cpu", compute_type: str = "int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_size, device=self.device,
                                       compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio_path, duration_ms, language="zh-CN", need_word_timestamps=True):
        model = self._load()
        lang = "zh" if str(language).startswith("zh") else language
        segments, info = model.transcribe(audio_path, language=lang,
                                          word_timestamps=need_word_timestamps)
        seg_models = []
        all_words = []
        for i, s in enumerate(segments):
            words = None
            if getattr(s, "words", None):
                words = [TranscriptWord(text=w.word.strip(), start_ms=int(w.start * 1000),
                                        end_ms=int(w.end * 1000),
                                        confidence=getattr(w, "probability", None))
                         for w in s.words]
                all_words.extend(words)
            seg_models.append(TranscriptSegment(
                id=f"s{i}", text=s.text.strip(),
                start_ms=int(s.start * 1000), end_ms=int(s.end * 1000), words=words))
        out_lang = getattr(info, "language", lang) or lang
        return Transcript(language=out_lang, provider=self.name, model=self.model_size,
                          segments=seg_models, words=all_words or None)
