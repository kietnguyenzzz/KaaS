import json
import logging

from kaytiee.core.logging import REDACTED, get_logger, setup_logging, shutdown_logging


def test_json_log_with_redaction(tmp_path):
    setup_logging("DEBUG", tmp_path)
    get_logger("t").info(
        "calling key=AIzaSyA1234567890abcdefghijklmnopqrstu",
        extra={"api_key": "plain-secret", "product": "mouse"},
    )
    shutdown_logging()
    record = json.loads((tmp_path / "kaytiee.log").read_text(encoding="utf-8").strip())
    assert record["level"] == "INFO"
    assert record["logger"] == "kaytiee.t"
    assert record["api_key"] == REDACTED
    assert record["product"] == "mouse"
    assert "AIza" not in record["msg"]


def test_shutdown_releases_file_lock(tmp_path):
    """Regression guard for WinError 32: the log file must be deletable after shutdown."""
    setup_logging("INFO", tmp_path)
    get_logger().info("hello")
    shutdown_logging()
    log_file = tmp_path / "kaytiee.log"
    log_file.unlink()  # raises PermissionError on Windows if a handle is still open
    assert not log_file.exists()
    assert logging.getLogger("kaytiee").handlers == []


def test_setup_is_idempotent(tmp_path):
    setup_logging("INFO", tmp_path)
    setup_logging("INFO", tmp_path)
    assert len(logging.getLogger("kaytiee").handlers) == 2  # console + file, not stacked
