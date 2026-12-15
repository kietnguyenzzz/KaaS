"""Database abstraction, Laragon MySQL connectivity, and versioned schema migrations."""

from kaytiee.db.database import (
    DatabaseHealthResult,
    ParsedMySQLConfig,
    check_database_connection,
    parse_mysql_url,
)
from kaytiee.db.migrations import (
    CURRENT_SCHEMA_VERSION,
    migrate_sqlite_to_mysql,
    run_migrations,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "DatabaseHealthResult",
    "ParsedMySQLConfig",
    "check_database_connection",
    "migrate_sqlite_to_mysql",
    "parse_mysql_url",
    "run_migrations",
]
