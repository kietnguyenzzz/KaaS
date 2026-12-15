"""Minimal cloud-ready infrastructure protocols (storage and background execution).

Local implementations live in their respective modules today; cloud adapters (e.g. GCS/S3,
Cloud Tasks/Celery) can implement these protocols later without changing domain or use-case code.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol, TypeVar

T = TypeVar("T")


class BlobStore(Protocol):
    """Abstraction over local filesystem storage or cloud object storage."""

    def write_bytes(self, key: str, data: bytes) -> Path | str: ...
    def read_bytes(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class JobRunner(Protocol):
    """Abstraction over synchronous local execution or queued cloud workers."""

    def submit(self, fn: Callable[[], T]) -> T: ...
