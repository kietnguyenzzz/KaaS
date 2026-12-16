"""Centralized configuration loaded from environment variables and an optional `.env` file.

All variables use the `KAYTIEE_` prefix. Secrets (added in later phases) must be typed as
`SecretStr` so they never appear in logs or reprs.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="KAYTIEE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    home: Path = Field(default_factory=_default_home)
    storage_dir: Path | None = None  # defaults to <home>/storage
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_to_file: bool = True

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    video_encoder: VideoEncoderPreference = VideoEncoderPreference.AUTO

    # AI Content Engine (defaults to offline mock so live API costs are never incurred implicitly)
    ai_provider: AIProviderName = AIProviderName.MOCK
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-4-hydrogen", min_length=1, max_length=100)
    gemini_tts_model: str = Field(default="gemini-3.8-flash-tts", min_length=1, max_length=100)
    gemini_image_model: str = Field(default="gemini-nano-banana-2.1", min_length=1, max_length=100)
    gemini_video_model: str = Field(default="gemini-omni-1.2-flash", min_length=1, max_length=100)
    gemini_api_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1",
        min_length=1,
    )
    gemini_api_revision: str | None = Field(default=None, max_length=32)
    ai_timeout_seconds: float = Field(default=45.0, gt=0, le=300)
    media_timeout_seconds: float = Field(default=300.0, gt=0, le=1200)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_retry_backoff_seconds: float = Field(default=1.0, ge=0, le=30)
    ai_max_requests_per_run: int = Field(default=10, ge=1, le=50)
    ai_max_output_tokens: int | None = Field(default=None, ge=256, le=65536)

    # Database (optional: defaults to local SQLite; supports Laragon MySQL via pymysql)
    # Example: mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:4406/kaas_db
    database_url: SecretStr | None = None

    min_free_disk_gb: float = Field(default=5.0, ge=0)
    # Comma-separated allowed Host headers (defaults to local-only; set e.g. 'studio.example.com'
    # or '*' when deploying behind a reverse proxy for multi-user public web hosting).
    allowed_hosts: str = Field(default="127.0.0.1,localhost,testserver", max_length=500)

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
            raise ValueError("KAYTIEE_GEMINI_API_BASE_URL must start with https:// or http://")
        if self.env == "production" and not url_lower.startswith("https://"):
            raise ValueError("KAYTIEE_GEMINI_API_BASE_URL must use https:// in production")
        if self.database_url is not None:
            raw_db = self.database_url.get_secret_value().strip()
            if raw_db and not raw_db.lower().startswith(
                ("sqlite://", "mysql+pymysql://", "mysql://")
            ):
                raise ValueError(
                    "KAYTIEE_DATABASE_URL must start with sqlite://, mysql://, or mysql+pymysql://"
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
