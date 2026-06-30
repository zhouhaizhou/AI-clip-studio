import pytest
from app.core.errors import AcsError, user_message, USER_MESSAGES


def test_acserror_carries_user_message():
    err = AcsError("MEDIA_NO_AUDIO")
    assert err.code == "MEDIA_NO_AUDIO"
    assert "音轨" in err.user_message


def test_user_message_known_and_unknown():
    assert user_message("ASR_FAILED")
    assert user_message("NOPE_UNKNOWN") == "处理失败，请重试。"


def test_all_codes_have_messages():
    for code in ["INPUT_NOT_FOUND", "INPUT_UNSUPPORTED_FORMAT", "INPUT_TOO_LONG",
                 "MEDIA_NO_AUDIO", "FFPROBE_FAILED", "AUDIO_EXTRACT_FAILED", "ASR_FAILED",
                 "LLM_SCHEMA_INVALID", "HIGHLIGHT_EMPTY", "CROP_FAILED", "RENDER_FAILED",
                 "STORAGE_WRITE_FAILED", "TASK_CANCELLED"]:
        assert code in USER_MESSAGES
