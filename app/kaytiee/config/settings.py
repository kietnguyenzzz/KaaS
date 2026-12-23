"""Centralized configuration loaded from environment variables and an optional `.env` file.

All variables use the `KAYTIEE_` prefix. Secrets (added in later phases) must be typed as
`SecretStr` so they never appear in logs or reprs.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_home() -> Path:
    # Editable install: app/kaytiee/config/settings.py -> repo root is parents[3].
    repo_root = Path(__file__).resolve().parents[3]
    if (repo_root / "pyproject.toml").is_file():
        return repo_root
    return Path.cwd()


class VideoEncoderPreference(StrEnum):
    AUTO = "auto"  # NVENC if a functional test passes, else CPU
    NVENC = "h264_nvenc"
    CPU = "libx264"


class AIProviderName(StrEnum):
    MOCK = "mock"
    GEMINI = "gemini"
    OPENAI = "openai"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    env: Literal["development", "test", "production"] = Field(
        default="development",
        validation_alias=AliasChoices("APP_ENV", "KAYTIEE_ENV", "env"),
    )
    home: Path = Field(
        default_factory=_default_home,
        validation_alias=AliasChoices("APP_HOME", "KAYTIEE_HOME", "home"),
    )
    storage_dir: Path | None = Field(
        default=None,
        validation_alias=AliasChoices("STORAGE_DIR", "KAYTIEE_STORAGE_DIR", "storage_dir"),
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO",
        validation_alias=AliasChoices("LOG_LEVEL", "KAYTIEE_LOG_LEVEL", "log_level"),
    )
    log_to_file: bool = Field(
        default=True,
        validation_alias=AliasChoices("LOG_TO_FILE", "KAYTIEE_LOG_TO_FILE", "log_to_file"),
    )

    ffmpeg_path: str = Field(
        default="ffmpeg",
        validation_alias=AliasChoices("FFMPEG_PATH", "KAYTIEE_FFMPEG_PATH", "ffmpeg_path"),
    )
    ffprobe_path: str = Field(
        default="ffprobe",
        validation_alias=AliasChoices("FFPROBE_PATH", "KAYTIEE_FFPROBE_PATH", "ffprobe_path"),
    )
    video_encoder: VideoEncoderPreference = Field(
        default=VideoEncoderPreference.AUTO,
        validation_alias=AliasChoices("VIDEO_ENCODER", "KAYTIEE_VIDEO_ENCODER", "video_encoder"),
    )

    # AI Content Engine (defaults to offline mock so live API costs are never incurred implicitly)
    ai_provider: AIProviderName = Field(
        default=AIProviderName.MOCK,
        validation_alias=AliasChoices("AI_PROVIDER", "KAYTIEE_AI_PROVIDER", "ai_provider"),
    )
    gemini_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "KAYTIEE_GEMINI_API_KEY", "gemini_api_key"),
    )
    gemini_model: str = Field(
        default="gemini-4-hydrogen",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices("GEMINI_MODEL", "KAYTIEE_GEMINI_MODEL", "gemini_model"),
    )
    gemini_tts_model: str = Field(
        default="gemini-3.8-flash-tts",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices(
            "GEMINI_TTS_MODEL", "KAYTIEE_GEMINI_TTS_MODEL", "gemini_tts_model"
        ),
    )
    gemini_image_model: str = Field(
        default="gemini-nano-banana-2.1",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices(
            "GEMINI_IMAGE_MODEL", "KAYTIEE_GEMINI_IMAGE_MODEL", "gemini_image_model"
        ),
    )
    gemini_video_model: str = Field(
        default="gemini-omni-1.2-flash",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices(
            "GEMINI_VIDEO_MODEL", "KAYTIEE_GEMINI_VIDEO_MODEL", "gemini_video_model"
        ),
    )
    gemini_api_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1",
        min_length=1,
        validation_alias=AliasChoices(
            "GEMINI_API_BASE_URL", "KAYTIEE_GEMINI_API_BASE_URL", "gemini_api_base_url"
        ),
    )
    gemini_api_revision: str | None = Field(
        default=None,
        max_length=32,
        validation_alias=AliasChoices(
            "GEMINI_API_REVISION", "KAYTIEE_GEMINI_API_REVISION", "gemini_api_revision"
        ),
    )
    openai_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "KAYTIEE_OPENAI_API_KEY", "openai_api_key"),
    )
    openai_model: str = Field(
        default="gpt-4o-mini",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices("OPENAI_MODEL", "KAYTIEE_OPENAI_MODEL", "openai_model"),
    )
    openai_tts_model: str = Field(
        default="gpt-4o-mini-tts",
        min_length=1,
        max_length=100,
        validation_alias=AliasChoices(
            "OPENAI_TTS_MODEL", "KAYTIEE_OPENAI_TTS_MODEL", "openai_tts_model"
        ),
    )
    openai_api_base_url: str = Field(
        default="https://api.openai.com/v1",
        min_length=1,
        validation_alias=AliasChoices(
            "OPENAI_API_BASE_URL", "KAYTIEE_OPENAI_API_BASE_URL", "openai_api_base_url"
        ),
    )
    ai_timeout_seconds: float = Field(
        default=45.0,
        gt=0,
        le=300,
        validation_alias=AliasChoices(
            "AI_TIMEOUT_SECONDS", "KAYTIEE_AI_TIMEOUT_SECONDS", "ai_timeout_seconds"
        ),
    )
    media_timeout_seconds: float = Field(
        default=300.0,
        gt=0,
        le=1200,
        validation_alias=AliasChoices(
            "MEDIA_TIMEOUT_SECONDS", "KAYTIEE_MEDIA_TIMEOUT_SECONDS", "media_timeout_seconds"
        ),
    )
    ai_max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        validation_alias=AliasChoices("AI_MAX_RETRIES", "KAYTIEE_AI_MAX_RETRIES", "ai_max_retries"),
    )
    ai_retry_backoff_seconds: float = Field(
        default=1.0,
        ge=0,
        le=30,
        validation_alias=AliasChoices(
            "AI_RETRY_BACKOFF_SECONDS",
            "KAYTIEE_AI_RETRY_BACKOFF_SECONDS",
            "ai_retry_backoff_seconds",
        ),
    )
    ai_max_requests_per_run: int = Field(
        default=10,
        ge=1,
        le=50,
        validation_alias=AliasChoices(
            "AI_MAX_REQUESTS_PER_RUN",
            "KAYTIEE_AI_MAX_REQUESTS_PER_RUN",
            "ai_max_requests_per_run",
        ),
    )
    ai_max_output_tokens: int | None = Field(
        default=None,
        ge=256,
        le=65536,
        validation_alias=AliasChoices(
            "AI_MAX_OUTPUT_TOKENS", "KAYTIEE_AI_MAX_OUTPUT_TOKENS", "ai_max_output_tokens"
        ),
    )

    # Database (optional: defaults to local SQLite; supports MySQL via pymysql)
    # Example: mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:4406/kaas_db
    database_url: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("DATABASE_URL", "KAYTIEE_DATABASE_URL", "database_url"),
    )

    min_free_disk_gb: float = Field(
        default=5.0,
        ge=0,
        validation_alias=AliasChoices(
            "MIN_FREE_DISK_GB", "KAYTIEE_MIN_FREE_DISK_GB", "min_free_disk_gb"
        ),
    )
    # Comma-separated allowed Host headers (defaults to local-only; set e.g. 'studio.example.com'
    # or '*' when deploying behind a reverse proxy for multi-user public web hosting).
    allowed_hosts: str = Field(
        default="127.0.0.1,localhost,testserver",
        max_length=500,
        validation_alias=AliasChoices("ALLOWED_HOSTS", "KAYTIEE_ALLOWED_HOSTS", "allowed_hosts"),
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("gemini_api_revision", mode="before")
    @classmethod
    def _empty_revision_to_none(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped or None
        return v

    @field_validator("gemini_api_base_url", "gemini_model", mode="before")
    @classmethod
    def _strip_str(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _validate_security_constraints(self) -> Settings:
        url_lower = self.gemini_api_base_url.lower()
        if not url_lower.startswith(("https://", "http://")):
            raise ValueError("GEMINI_API_BASE_URL must start with https:// or http://")
        if self.env == "production" and not url_lower.startswith("https://"):
            raise ValueError("GEMINI_API_BASE_URL must use https:// in production")
        if self.database_url is not None:
            raw_db = self.database_url.get_secret_value().strip()
            if raw_db and not raw_db.lower().startswith(
                ("sqlite://", "mysql+pymysql://", "mysql://")
            ):
                raise ValueError(
                    "DATABASE_URL must start with sqlite://, mysql://, or mysql+pymysql://"
                )
        return self

    @property
    def masked_database_url(self) -> str:
        """Return a safe log/UI representation of the configured database URL."""
        if self.database_url is None or not self.database_url.get_secret_value().strip():
            return f"sqlite:///{(self.storage_root / 'kaytiee.sqlite3').as_posix()}"
        from urllib.parse import urlparse

        raw = self.database_url.get_secret_value().strip()
        parsed = urlparse(raw)
        if parsed.password:
            netloc = f"{parsed.username or ''}:****@{parsed.hostname or ''}"
            if parsed.port:
                netloc += f":{parsed.port}"
            return f"{parsed.scheme}://{netloc}{parsed.path}"
        return raw

    @cached_property
    def storage_root(self) -> Path:
        return (self.storage_dir or self.home / "storage").resolve()

    @property
    def projects_dir(self) -> Path:
        return self.storage_root / "projects"

    @property
    def exports_dir(self) -> Path:
        return self.storage_root / "exports"

    @property
    def temp_dir(self) -> Path:
        return self.storage_root / "temporary"

    @property
    def logs_dir(self) -> Path:
        return self.storage_root / "logs"

    @property
    def backgrounds_dir(self) -> Path:
        return self.storage_root / "assets" / "backgrounds"

    def runtime_dirs(self) -> list[Path]:
        return [
            self.projects_dir,
            self.exports_dir,
            self.temp_dir,
            self.logs_dir,
            self.backgrounds_dir,
        ]

    def ensure_directories(self) -> None:
        for d in self.runtime_dirs():
            d.mkdir(parents=True, exist_ok=True)


def load_settings(**overrides: object) -> Settings:
    """Load settings; keyword overrides win over environment (used by tests and CLI flags)."""
    return Settings(**overrides)  # type: ignore[arg-type]
