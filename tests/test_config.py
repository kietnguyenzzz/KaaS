import pytest
from pydantic import ValidationError

from kaytiee.config.settings import VideoEncoderPreference, load_settings


def test_defaults(tmp_path):
    s = load_settings(home=tmp_path)
    assert s.env == "development"
    assert s.video_encoder is VideoEncoderPreference.AUTO
    assert s.storage_root == (tmp_path / "storage").resolve()
    assert s.exports_dir == s.storage_root / "exports"


def test_env_variables_override(monkeypatch, tmp_path):
    monkeypatch.setenv("KAYTIEE_VIDEO_ENCODER", "libx264")
    monkeypatch.setenv("KAYTIEE_LOG_LEVEL", "debug")
    monkeypatch.setenv("KAYTIEE_STORAGE_DIR", str(tmp_path / "data"))
    s = load_settings()
    assert s.video_encoder is VideoEncoderPreference.CPU
    assert s.log_level == "DEBUG"
    assert s.storage_root == (tmp_path / "data").resolve()


def test_dotenv_file_is_read(tmp_path):
    (tmp_path / ".env").write_text(
        "KAYTIEE_ENV=test\nKAYTIEE_GEMINI_MODEL=gemini-4-neon\nKAYTIEE_GEMINI_API_REVISION=\n",
        encoding="utf-8",
    )
    s = load_settings()
    assert s.env == "test"
    assert s.gemini_model == "gemini-4-neon"
    assert s.gemini_api_revision is None


def test_production_requires_https_gemini_base_url(monkeypatch):
    monkeypatch.setenv("KAYTIEE_ENV", "production")
    monkeypatch.setenv("KAYTIEE_GEMINI_API_BASE_URL", "http://generativelanguage.googleapis.com/v1")
    with pytest.raises(ValidationError, match="https://"):
        load_settings()


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("KAYTIEE_VIDEO_ENCODER", "h265_magic"),
        ("KAYTIEE_ENV", "staging"),
        ("KAYTIEE_MIN_FREE_DISK_GB", "-1"),
    ],
)
def test_invalid_values_rejected(monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ValidationError):
        load_settings()


def test_ensure_directories(settings):
    settings.ensure_directories()
    assert all(d.is_dir() for d in settings.runtime_dirs())


def test_standard_env_names_without_prefix(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VIDEO_ENCODER", "libx264")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaTestStandardKey123")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-standard-key")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///local.db")
    monkeypatch.setenv("ALLOWED_HOSTS", "*")
    s = load_settings(home=tmp_path)
    assert s.env == "test"
    assert s.video_encoder is VideoEncoderPreference.CPU
    assert s.gemini_api_key is not None
    assert s.gemini_api_key.get_secret_value() == "AIzaTestStandardKey123"
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == "sk-test-standard-key"
    assert s.allowed_hosts == "*"
