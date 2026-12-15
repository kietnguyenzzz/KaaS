"""Structured (JSON lines) logging with secret redaction and explicit handler shutdown.

Windows note: an open FileHandler keeps the log file locked (WinError 32 on delete/rename).
`shutdown_logging()` must run when the CLI exits; `cli.main` guarantees this via try/finally.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

_LOGGER_NAME = "kaytiee"
_SECRET_KEY_HINTS = ("secret", "token", "password", "passwd", "api_key", "apikey", "authorization")
# Google API keys and generic bearer tokens that might slip into messages.
_SECRET_VALUE_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"(?i)bearer\s+[0-9a-z._\-]{16,}"),
]
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message"}
REDACTED = "***REDACTED***"


def redact_text(text: str) -> str:
    for pattern in _SECRET_VALUE_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def _redact_value(key: str, value: object) -> object:
    if any(hint in key.lower() for hint in _SECRET_KEY_HINTS):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_text(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = _redact_value(key, value)
        if record.exc_info:
            payload["exc"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(f"{_LOGGER_NAME}.{name}" if name else _LOGGER_NAME)


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> logging.Logger:
    """Configure the `kaytiee` logger: JSON to stderr (WARNING+) and to a file (all levels)."""
    shutdown_logging()  # idempotent: never stack handlers or leak file handles
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    formatter = JsonFormatter()

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.WARNING)
    console.setFormatter(formatter)
    logger.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        # shortcut: single append-only file, no rotation; add per-day files when it grows large.
        file_handler = logging.FileHandler(log_dir / "kaytiee.log", encoding="utf-8", delay=True)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    return logger


def shutdown_logging() -> None:
    """Flush, close and detach all handlers so no file stays locked after the CLI exits."""
    logger = logging.getLogger(_LOGGER_NAME)
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        finally:
            logger.removeHandler(handler)
