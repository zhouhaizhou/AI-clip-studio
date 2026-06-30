from app.worker.providers.asr import MockAsr
from app.worker.providers.highlight import MockHighlight
from app.worker.providers.packaging import MockPackaging
from app.worker.providers.crop import CenterCrop


def get_providers(config) -> dict:
    asr = {"mock": MockAsr}.get(config.asr_provider, MockAsr)()
    highlight = {"mock": MockHighlight}.get(config.highlight_provider, MockHighlight)()
    packaging = {"mock": MockPackaging}.get(config.packaging_provider, MockPackaging)()
    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
