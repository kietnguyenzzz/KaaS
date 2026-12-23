"""Secure BYOK credential storage abstraction (OS credential store + env fallback).

Security invariants:
- Never persists plaintext API keys to SQLite, JSON settings, logs, or frontend storage.
- On Windows, uses Windows Credential Manager (`advapi32.dll` CredWriteW/CredReadW/CredDeleteW),
  encrypted by Windows DPAPI for the current user account.
- Falls back to reading environment variables (`KAYTIEE_*`) when no OS credential is stored.
- Never silently falls back to plaintext disk storage when an OS store is unavailable.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from pydantic import SecretStr

from kaytiee.core.errors import ConfigurationError

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168
_TARGET_PREFIX = "KaaS:AIStudio:"


class CredentialStorageError(ConfigurationError):
    """Raised when secure credential storage is unavailable or fails."""


def mask_secret(raw: str | None) -> str | None:
    """Return a safe masked hint (never exposes the real credential)."""
    if not raw:
        return None
    clean = raw.strip()
    if len(clean) <= 8:
        return "••••"
    return f"••••{clean[-4:]}"


@dataclass(frozen=True)
class CredentialStatus:
    provider_id: str
    configured: bool
    source: str  # "windows_credential_manager", "environment", "memory", "none"
    masked_hint: str | None
    writable: bool


class CredentialStore(ABC):
    """Abstract interface for secure credential storage."""

    @property
    @abstractmethod
    def backend_name(self) -> str: ...

    @property
    def is_writable(self) -> bool:
        return True

    @abstractmethod
    def get_secret(self, provider_id: str) -> SecretStr | None: ...

    @abstractmethod
    def set_secret(self, provider_id: str, secret: str) -> None: ...

    @abstractmethod
    def delete_secret(self, provider_id: str) -> bool: ...


class MemoryCredentialStore(CredentialStore):
    """In-memory credential store for isolated unit/API tests (never writes to OS or disk)."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._secrets: dict[str, str] = {
            k: v.strip() for k, v in (initial or {}).items() if v and v.strip()
        }

    @property
    def backend_name(self) -> str:
        return "memory"

    def get_secret(self, provider_id: str) -> SecretStr | None:
        val = self._secrets.get(provider_id)
        return SecretStr(val) if val else None

    def set_secret(self, provider_id: str, secret: str) -> None:
        clean = secret.strip()
        if not clean:
            raise CredentialStorageError("API key cannot be empty.")
        self._secrets[provider_id] = clean

    def delete_secret(self, provider_id: str) -> bool:
        return self._secrets.pop(provider_id, None) is not None


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class WindowsCredentialStore(CredentialStore):
    """Stores BYOK API keys in Windows Credential Manager (DPAPI-protected per user)."""

    def __init__(self, target_prefix: str = _TARGET_PREFIX) -> None:
        if sys.platform != "win32":
            raise CredentialStorageError("Windows Credential Manager is only available on Windows.")
        self._prefix = target_prefix
        self._blocked_by_os = False
        self._advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self._advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
        self._advapi.CredWriteW.restype = wintypes.BOOL
        self._advapi.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
        ]
        self._advapi.CredReadW.restype = wintypes.BOOL
        self._advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._advapi.CredDeleteW.restype = wintypes.BOOL
        self._advapi.CredFree.argtypes = [ctypes.c_void_p]
        self._advapi.CredFree.restype = None

    @property
    def backend_name(self) -> str:
        return "environment_only" if self._blocked_by_os else "windows_credential_manager"

    @property
    def is_writable(self) -> bool:
        return not self._blocked_by_os

    def _target(self, provider_id: str) -> str:
        safe = "".join(ch for ch in provider_id if ch.isalnum() or ch in {"_", "-"})
        if not safe:
            raise CredentialStorageError("Invalid provider identifier.")
        return f"{self._prefix}{safe}"

    def get_secret(self, provider_id: str) -> SecretStr | None:
        target = self._target(provider_id)
        cred_ptr = ctypes.POINTER(_CREDENTIALW)()
        ok = self._advapi.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(cred_ptr))
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return None
            if err == 5:  # ERROR_ACCESS_DENIED (restricted sandbox / service session)
                self._blocked_by_os = True
                return None
            raise CredentialStorageError(
                f"Failed to read credential from Windows Credential Manager (WinError {err})."
            )
        try:
            cred = cred_ptr.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return None
            raw_bytes = ctypes.string_at(cred.CredentialBlob, size)
            value = raw_bytes.decode("utf-16-le").strip()
            return SecretStr(value) if value else None
        finally:
            self._advapi.CredFree(cred_ptr)

    def set_secret(self, provider_id: str, secret: str) -> None:
        clean = secret.strip()
        if not clean:
            raise CredentialStorageError("API key cannot be empty.")
        target = self._target(provider_id)
        blob = clean.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = _CREDENTIALW()
        cred.Flags = 0
        cred.Type = _CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.Comment = "KaaS AI Creative Studio BYOK API Credential"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = buf
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = provider_id
        ok = self._advapi.CredWriteW(ctypes.byref(cred), 0)
        if not ok:
            err = ctypes.get_last_error()
            raise CredentialStorageError(
                f"Failed to store credential in Windows Credential Manager (WinError {err})."
            )

    def delete_secret(self, provider_id: str) -> bool:
        target = self._target(provider_id)
        ok = self._advapi.CredDeleteW(target, _CRED_TYPE_GENERIC, 0)
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return False
            raise CredentialStorageError(
                f"Failed to delete credential from Windows Credential Manager (WinError {err})."
            )
        return True


class ReadOnlyUnavailableStore(CredentialStore):
    """Explicit non-plaintext store used on platforms without an OS keyring adapter."""

    @property
    def backend_name(self) -> str:
        return "environment_only"

    @property
    def is_writable(self) -> bool:
        return False

    def get_secret(self, provider_id: str) -> SecretStr | None:
        return None

    def set_secret(self, provider_id: str, secret: str) -> None:
        raise CredentialStorageError(
            "OS credential store is not available on this host. "
            "Configure your API key via environment variables (e.g. KAYTIEE_GEMINI_API_KEY) "
            "instead of plaintext files."
        )

    def delete_secret(self, provider_id: str) -> bool:
        return False


class BYOKCredentialManager:
    """Resolves credentials from OS credential store first, then environment/Settings."""

    _ENV_VAR_MAP: ClassVar[dict[str, tuple[str, ...]]] = {
        "gemini": ("GEMINI_API_KEY", "KAYTIEE_GEMINI_API_KEY"),
        "openai": ("OPENAI_API_KEY", "KAYTIEE_OPENAI_API_KEY"),
    }

    def __init__(
        self,
        *,
        os_store: CredentialStore | None = None,
        env_fallbacks: dict[str, SecretStr | None] | None = None,
    ) -> None:
        if os_store is not None:
            self._os_store = os_store
        elif sys.platform == "win32":
            self._os_store = WindowsCredentialStore()
        else:
            self._os_store = ReadOnlyUnavailableStore()
        self._env_fallbacks = dict(env_fallbacks or {})

    @property
    def backend_name(self) -> str:
        return self._os_store.backend_name

    @property
    def is_writable(self) -> bool:
        return self._os_store.is_writable

    def _get_env_secret(self, provider_id: str) -> SecretStr | None:
        fallback = self._env_fallbacks.get(provider_id)
        if fallback is not None and fallback.get_secret_value().strip():
            return SecretStr(fallback.get_secret_value().strip())
        for env_var in self._ENV_VAR_MAP.get(provider_id, ()):
            val = os.environ.get(env_var, "").strip()
            if val:
                return SecretStr(val)
        return None

    def resolve_secret(self, provider_id: str) -> SecretStr | None:
        try:
            stored = self._os_store.get_secret(provider_id)
        except CredentialStorageError:
            stored = None
        if stored is not None and stored.get_secret_value().strip():
            return stored
        return self._get_env_secret(provider_id)

    def get_status(self, provider_id: str) -> CredentialStatus:
        try:
            stored = self._os_store.get_secret(provider_id)
        except CredentialStorageError:
            stored = None
        if stored is not None and stored.get_secret_value().strip():
            return CredentialStatus(
                provider_id=provider_id,
                configured=True,
                source=self._os_store.backend_name,
                masked_hint=mask_secret(stored.get_secret_value()),
                writable=self._os_store.is_writable,
            )
        env_secret = self._get_env_secret(provider_id)
        if env_secret is not None:
            return CredentialStatus(
                provider_id=provider_id,
                configured=True,
                source="environment",
                masked_hint=mask_secret(env_secret.get_secret_value()),
                writable=self._os_store.is_writable,
            )
        return CredentialStatus(
            provider_id=provider_id,
            configured=False,
            source="none",
            masked_hint=None,
            writable=self._os_store.is_writable,
        )

    def save_secret(self, provider_id: str, secret: str) -> CredentialStatus:
        self._os_store.set_secret(provider_id, secret)
        return self.get_status(provider_id)

    def remove_secret(self, provider_id: str) -> tuple[bool, CredentialStatus]:
        removed = self._os_store.delete_secret(provider_id)
        return removed, self.get_status(provider_id)
