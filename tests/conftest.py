import os

import pytest

from kaytiee.config.settings import Settings, load_settings
from kaytiee.core.logging import shutdown_logging

_STANDARD_ENV_KEYS = (
    "APP_ENV",
    "APP_HOME",
    "STORAGE_DIR",
    "LOG_LEVEL",
    "LOG_TO_FILE",
    "FFMPEG_PATH",
    "FFPROBE_PATH",
    "VIDEO_ENCODER",
    "AI_PROVIDER",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_TTS_MODEL",
    "GEMINI_IMAGE_MODEL",
    "GEMINI_VIDEO_MODEL",
    "GEMINI_API_BASE_URL",
    "GEMINI_API_REVISION",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_TTS_MODEL",
    "OPENAI_API_BASE_URL",
    "AI_TIMEOUT_SECONDS",
    "MEDIA_TIMEOUT_SECONDS",
    "AI_MAX_RETRIES",
    "AI_RETRY_BACKOFF_SECONDS",
    "AI_MAX_REQUESTS_PER_RUN",
    "AI_MAX_OUTPUT_TOKENS",
    "DATABASE_URL",
    "MIN_FREE_DISK_GB",
    "ALLOWED_HOSTS",
)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Strip app env variables, point APP_HOME to tmp_path, and chdir there."""
    for key in list(os.environ):
        if key.startswith("KAYTIEE_") or key in _STANDARD_ENV_KEYS:
            monkeypatch.delenv(key)
    monkeypatch.setenv("APP_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield
    shutdown_logging()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return load_settings(home=tmp_path, log_to_file=False)
