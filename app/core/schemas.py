from typing import List, Optional
from pydantic import BaseModel, ValidationError
from app.core.errors import AcsError


class TranscriptWord(BaseModel):
    text: str
    start_ms: int
    end_ms: int
    confidence: Optional[float] = None


class TranscriptSegment(BaseModel):
    id: str
    text: str
    start_ms: int
    end_ms: int
    speaker: Optional[str] = None
    words: Optional[List[TranscriptWord]] = None


class Transcript(BaseModel):
    language: str
    provider: str
    model: Optional[str] = None
    segments: List[TranscriptSegment]
    words: Optional[List[TranscriptWord]] = None
    confidence: Optional[float] = None


class TopicSegment(BaseModel):
    id: str
    start_ms: int
    end_ms: int
    text: str
    summary: str
    keywords: List[str] = []


class HighlightCandidate(BaseModel):
    start_ms: int
    end_ms: int
    title: str
    hook: str
    transcript_text: str
    score: float
    reason: str
    type: str
    tags: List[str] = []
    risks: List[str] = []


class ProbeResult(BaseModel):
    duration_ms: int
    width: int
    height: int
    fps: float
    codec: str
    has_audio: bool
    source_hash: str


class QualityIssue(BaseModel):
    level: str
    code: str
    message: str
    asset_id: Optional[str] = None


class QualityReport(BaseModel):
    issues: List[QualityIssue] = []
    ok: bool = True


def validate_highlights(items: list) -> List[HighlightCandidate]:
    try:
        return [HighlightCandidate.model_validate(it) for it in items]
    except ValidationError as e:
        raise AcsError("LLM_SCHEMA_INVALID", str(e))
