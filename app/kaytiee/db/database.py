"""Laragon MySQL & SQLite connection parsing, health diagnostics, and safe error mapping.

Never logs or returns plaintext database passwords.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from kaytiee.config.settings import Settings
from kaytiee.core.errors import ConfigurationError


@dataclass(frozen=True)
class ParsedMySQLConfig:
    host: str
    port: int
    user: str
    password: str
    database: str

    @property
    def masked_url(self) -> str:
        auth = f"{self.user}:****@" if self.password else (f"{self.user}@" if self.user else "")
        return f"mysql+pymysql://{auth}{self.host}:{self.port}/{self.database}"


@dataclass(frozen=True)
class DatabaseHealthResult:
    ok: bool
    dialect: str  # "sqlite" | "mysql"
    target: str  # always masked, never contains password
    database: str
    message: str
    error_kind: str | None = (
        None  # "missing_driver" | "auth_failed" | "missing_database" | "unreachable" | "error"
    )


def parse_mysql_url(raw_url: str) -> ParsedMySQLConfig:
    """Parse `mysql+pymysql://user:pass@host:port/db` without assuming a fixed port."""
    clean = raw_url.strip()
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in {"mysql", "mysql+pymysql"}:
        raise ConfigurationError("MySQL URL must use scheme 'mysql+pymysql://' or 'mysql://'.")
    host = (parsed.hostname or "127.0.0.1").strip()
    port = int(parsed.port or 3306)
    user = unquote(parsed.username or "root")
    password = unquote(parsed.password or "")
    database = parsed.path.lstrip("/").strip()
    if not database:
        raise ConfigurationError(
            "MySQL database name is missing in KAYTIEE_DATABASE_URL (expected e.g. /kaas_db)."
        )
    return ParsedMySQLConfig(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
    )


def open_mysql_connection(cfg: ParsedMySQLConfig, *, connect_timeout: int = 5) -> Any:
    """Open a pymysql DictCursor connection with UTF-8mb4 encoding."""
    try:
        import pymysql
        import pymysql.cursors
    except ImportError as exc:
        raise ConfigurationError(
            "MySQL driver 'pymysql' is not installed. Run: "
            r".\.venv\Scripts\python.exe -m pip install -e '.[web,mysql]'"
        ) from exc

    return pymysql.connect(
        host=cfg.host,
        port=cfg.port,
        user=cfg.user,
        password=cfg.password,
        database=cfg.database,
        charset="utf8mb4",
        connect_timeout=connect_timeout,
        autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    )


def check_database_connection(settings: Settings) -> DatabaseHealthResult:
    """Test configured database connectivity (SQLite or Laragon MySQL) with clear diagnostics."""
    raw_url = (
        settings.database_url.get_secret_value().strip()
        if settings.database_url is not None
        else ""
    )
    if not raw_url or raw_url.lower().startswith("sqlite://"):
        db_path = settings.storage_root / "kaytiee.sqlite3"
        if raw_url.lower().startswith("sqlite:///"):
            db_path = Path(raw_url[len("sqlite:///") :])
        return DatabaseHealthResult(
            ok=True,
            dialect="sqlite",
            target=f"sqlite:///{db_path.as_posix()}",
            database=db_path.name,
            message="SQLite cục bộ sẵn sàng (chưa cấu hình KAYTIEE_DATABASE_URL MySQL).",
        )

    try:
        cfg = parse_mysql_url(raw_url)
    except ConfigurationError as exc:
        return DatabaseHealthResult(
            ok=False,
            dialect="mysql",
            target=settings.masked_database_url,
            database="",
            message=str(exc),
            error_kind="config_error",
        )

    try:
        conn = open_mysql_connection(cfg, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION() AS ver")
                row = cur.fetchone()
                ver = row["ver"] if isinstance(row, dict) else str(row)
        finally:
            conn.close()
        return DatabaseHealthResult(
            ok=True,
            dialect="mysql",
            target=cfg.masked_url,
            database=cfg.database,
            message=(
                f"Kết nối Laragon MySQL thành công (MySQL {ver}, "
                f"DB '{cfg.database}' tại {cfg.host}:{cfg.port})."
            ),
        )
    except ConfigurationError as exc:
        return DatabaseHealthResult(
            ok=False,
            dialect="mysql",
            target=cfg.masked_url,
            database=cfg.database,
            message=str(exc),
            error_kind="missing_driver",
        )
    except Exception as exc:
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        if code == 1045:
            return DatabaseHealthResult(
                ok=False,
                dialect="mysql",
                target=cfg.masked_url,
                database=cfg.database,
                message=(
                    f"Sai tài khoản hoặc mật khẩu MySQL cho user '{cfg.user}' tại "
                    f"{cfg.host}:{cfg.port}. Kiểm tra lại KAYTIEE_DATABASE_URL trong .env."
                ),
                error_kind="auth_failed",
            )
        if code == 1049:
            return DatabaseHealthResult(
                ok=False,
                dialect="mysql",
                target=cfg.masked_url,
                database=cfg.database,
                message=(
                    f"Database '{cfg.database}' chưa tồn tại trên MySQL ({cfg.host}:{cfg.port}). "
                    f"Hãy tạo bằng lệnh SQL: CREATE DATABASE `{cfg.database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
                ),
                error_kind="missing_database",
            )
        if code in (2003, 2006) or "refused" in str(exc).lower() or "timed out" in str(exc).lower():
            return DatabaseHealthResult(
                ok=False,
                dialect="mysql",
                target=cfg.masked_url,
                database=cfg.database,
                message=(
                    f"Không thể kết nối tới MySQL tại {cfg.host}:{cfg.port}. "
                    "Hãy mở Laragon -> Start All (MySQL) và kiểm tra đúng cổng "
                    "(VD: 4406 hoặc 3306)."
                ),
                error_kind="unreachable",
            )
        return DatabaseHealthResult(
            ok=False,
            dialect="mysql",
            target=cfg.masked_url,
            database=cfg.database,
            message=f"Lỗi kết nối MySQL ({type(exc).__name__}): không thể mở phiên làm việc.",
            error_kind="error",
        )
