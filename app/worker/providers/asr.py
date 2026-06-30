from app.core.schemas import Transcript, TranscriptSegment
from app.worker.providers.base import AsrProvider


class MockAsr(AsrProvider):
    name = "mock"

    def transcribe(self, audio_path, duration_ms, language="zh-CN", need_word_timestamps=False):
        seg_len = 5000
        segs = []
        i = 0
        start = 0
        while start < max(duration_ms, 1):
            end = min(start + seg_len, duration_ms) if duration_ms else seg_len
            segs.append(TranscriptSegment(
                id=f"s{i}", text=f"第{i + 1}句：这是用于联调的合成转写文本。",
                start_ms=start, end_ms=end))
            start = end
            i += 1
            if i > 10000:
                break
        return Transcript(language=language, provider=self.name, model="mock-1",
                          segments=segs, confidence=0.99)
