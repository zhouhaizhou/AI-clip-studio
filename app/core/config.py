import os
from dataclasses import dataclass


@dataclass
class Config:
    db_path: str
    storage_dir: str
    asr_provider: str
    highlight_provider: str
    packaging_provider: str
    max_input_seconds: int
    max_input_bytes: int
    allowed_exts: tuple
    whisper_model_size: str
    beta_max_tasks: int
    max_attempts: int


def load_config() -> Config:
    return Config(
        db_path=os.environ.get("ACS_DB_PATH", "data/acs.db"),
        storage_dir=os.environ.get("ACS_STORAGE_DIR", "storage"),
        asr_provider=os.environ.get("ACS_ASR_PROVIDER", "mock"),
        highlight_provider=os.environ.get("ACS_HIGHLIGHT_PROVIDER", "mock"),
        packaging_provider=os.environ.get("ACS_PACKAGING_PROVIDER", "mock"),
        max_input_seconds=int(os.environ.get("ACS_MAX_INPUT_SECONDS", "7200")),
        max_input_bytes=int(os.environ.get("ACS_MAX_INPUT_BYTES", str(2 * 1024 ** 3))),
        allowed_exts=(".mp4", ".mov"),
        whisper_model_size=os.environ.get("ACS_WHISPER_MODEL", "base"),
        beta_max_tasks=int(os.environ.get("ACS_BETA_MAX_TASKS", "0")),
        max_attempts=int(os.environ.get("ACS_MAX_ATTEMPTS", "3")),
    )
