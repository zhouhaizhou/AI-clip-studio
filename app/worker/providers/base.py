from typing import List, Optional
from app.core.schemas import Transcript, TopicSegment, HighlightCandidate


class AsrProvider:
    name = "base"

    def transcribe(self, audio_path: str, duration_ms: int, language: str = "zh-CN",
                   need_word_timestamps: bool = False) -> Transcript:
        raise NotImplementedError


class HighlightProvider:
    name = "base"
    prompt_version = "v0"

    def detect(self, transcript: Transcript, topic_segments: List[TopicSegment],
               content_type: str, clip_count: int, duration_range) -> List[HighlightCandidate]:
        raise NotImplementedError


class PackagingProvider:
    name = "base"
    prompt_version = "v0"

    def generate(self, candidate: HighlightCandidate, transcript_text: str,
                 platform_style: Optional[str] = None, variants: int = 1) -> List[dict]:
        raise NotImplementedError


class CropProvider:
    name = "base"

    def analyze(self, video_path: str, clips: list, target_aspect: str = "9:16") -> dict:
        raise NotImplementedError
