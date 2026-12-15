import os

import pytest

from kaytiee.config.settings import Settings, load_settings
from kaytiee.core.logging import shutdown_logging


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Strip KAYTIEE_* variables, point KAYTIEE_HOME to tmp_path, and chdir there."""
    for key in list(os.environ):
        if key.startswith("KAYTIEE_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("KAYTIEE_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield
    shutdown_logging()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return load_settings(home=tmp_path, log_to_file=False)
