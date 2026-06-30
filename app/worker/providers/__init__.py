from app.worker.providers.asr import MockAsr
from app.worker.providers.highlight import MockHighlight
from app.worker.providers.packaging import MockPackaging
from app.worker.providers.crop import CenterCrop


def get_providers(config) -> dict:
    if config.asr_provider == "whisper":
        from app.worker.providers.whisper import WhisperAsr
        asr = WhisperAsr(getattr(config, "whisper_model_size", "base"))
    else:
        asr = MockAsr()

    if config.highlight_provider == "claude":
        from app.worker.providers.claude_highlight import ClaudeHighlight
        highlight = ClaudeHighlight()
    else:
        highlight = MockHighlight()

    if config.packaging_provider == "claude":
        from app.worker.providers.claude_packaging import ClaudePackaging
        packaging = ClaudePackaging()
    else:
        packaging = MockPackaging()

    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
