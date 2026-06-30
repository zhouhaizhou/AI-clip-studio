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
    highlight = {"mock": MockHighlight}.get(config.highlight_provider, MockHighlight)()
    packaging = {"mock": MockPackaging}.get(config.packaging_provider, MockPackaging)()
    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
