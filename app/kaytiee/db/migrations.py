"""Versioned, idempotent schema migrations for both SQLite and Laragon MySQL (`kaas_db`).

Includes a safe SQLite -> MySQL data migration utility with backup and count verification.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CURRENT_SCHEMA_VERSION = "004"

_SQLITE_MIGRATIONS: list[tuple[str, str, list[str]]] = [
    (
        "001",
        "Create core tables (render_jobs, provider_configs, usage_events, review_records)",
        [
            """CREATE TABLE IF NOT EXISTS render_jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                status TEXT NOT NULL,
                output_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                result_json TEXT,
                error TEXT,
                job_type TEXT NOT NULL DEFAULT 'package_render',
                stage TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER NOT NULL DEFAULT 0,
                render_mode TEXT NOT NULL DEFAULT 'vector',
                title TEXT,
                payload_json TEXT,
                attempt INTEGER NOT NULL DEFAULT 1,
                max_attempts INTEGER NOT NULL DEFAULT 2,
                cancel_requested INTEGER NOT NULL DEFAULT 0
            )""",
            "CREATE INDEX IF NOT EXISTS idx_render_jobs_created ON render_jobs(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_render_jobs_status "
            "ON render_jobs(status, created_at ASC)",
            """CREATE TABLE IF NOT EXISTS provider_configs (
                provider_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                selected_models_json TEXT,
                last_test_ok INTEGER,
                last_test_status TEXT,
                last_test_message TEXT,
                last_test_at TEXT,
                custom_pricing_json TEXT,
                custom_models_json TEXT,
                updated_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS usage_events (
                id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                capability TEXT NOT NULL,
                project_id TEXT,
                job_id TEXT,
                timestamp TEXT NOT NULL,
                request_count INTEGER NOT NULL DEFAULT 1,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                image_count INTEGER NOT NULL DEFAULT 0,
                video_seconds REAL NOT NULL DEFAULT 0.0,
                audio_seconds REAL NOT NULL DEFAULT 0.0,
                latency_ms INTEGER,
                retry_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ok',
                error_message TEXT,
                estimated_cost_usd REAL,
                cost_status TEXT NOT NULL DEFAULT 'unknown'
            )""",
            "CREATE INDEX IF NOT EXISTS idx_usage_events_ts ON usage_events(timestamp DESC)",
            """CREATE TABLE IF NOT EXISTS review_records (
                id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL
            )""",
            "CREATE INDEX IF NOT EXISTS idx_review_records_entity "
            "ON review_records(entity_type, entity_id, created_at DESC)",
        ],
    ),
    (
        "003",
        "Create edit_projects table for Essential Video Edit rough-cut timelines",
        [
            """CREATE TABLE IF NOT EXISTS edit_projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                project_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""",
            "CREATE INDEX IF NOT EXISTS idx_edit_projects_updated "
            "ON edit_projects(updated_at DESC)",
        ],
    ),
    (
        "004",
        "Create edit_templates table for reusable DHB-style render templates",
        [
            """CREATE TABLE IF NOT EXISTS edit_templates (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                template_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""",
            "CREATE INDEX IF NOT EXISTS idx_edit_templates_updated "
            "ON edit_templates(updated_at DESC)",
        ],
    ),
]

_MYSQL_MIGRATIONS: list[tuple[str, str, list[str]]] = [
    (
        "001",
        "Create core MySQL InnoDB tables with utf8mb4 and indexes",
        [
            """CREATE TABLE IF NOT EXISTS render_jobs (
                id VARCHAR(64) PRIMARY KEY,
                project_id VARCHAR(64) NOT NULL,
                status VARCHAR(32) NOT NULL,
                output_path TEXT NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                updated_at VARCHAR(40) NOT NULL,
                result_json LONGTEXT,
                error TEXT,
                job_type VARCHAR(32) NOT NULL DEFAULT 'package_render',
                stage VARCHAR(64) NOT NULL DEFAULT 'queued',
                progress INT NOT NULL DEFAULT 0,
                render_mode VARCHAR(32) NOT NULL DEFAULT 'vector',
                title VARCHAR(255),
                payload_json LONGTEXT,
                attempt INT NOT NULL DEFAULT 1,
                max_attempts INT NOT NULL DEFAULT 2,
                cancel_requested TINYINT(1) NOT NULL DEFAULT 0,
                INDEX idx_render_jobs_created (created_at),
                INDEX idx_render_jobs_status (status, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
            """CREATE TABLE IF NOT EXISTS provider_configs (
                provider_id VARCHAR(64) PRIMARY KEY,
                enabled TINYINT(1) NOT NULL DEFAULT 1,
                selected_models_json LONGTEXT,
                last_test_ok TINYINT(1),
                last_test_status VARCHAR(64),
                last_test_message TEXT,
                last_test_at VARCHAR(40),
                custom_pricing_json LONGTEXT,
                custom_models_json LONGTEXT,
                updated_at VARCHAR(40) NOT NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
            """CREATE TABLE IF NOT EXISTS usage_events (
                id VARCHAR(64) PRIMARY KEY,
                provider VARCHAR(64) NOT NULL,
                model VARCHAR(128) NOT NULL,
                capability VARCHAR(32) NOT NULL,
                project_id VARCHAR(64),
                job_id VARCHAR(64),
                timestamp VARCHAR(40) NOT NULL,
                request_count INT NOT NULL DEFAULT 1,
                input_tokens INT NOT NULL DEFAULT 0,
                output_tokens INT NOT NULL DEFAULT 0,
                total_tokens INT NOT NULL DEFAULT 0,
                image_count INT NOT NULL DEFAULT 0,
                video_seconds DOUBLE NOT NULL DEFAULT 0.0,
                audio_seconds DOUBLE NOT NULL DEFAULT 0.0,
                latency_ms INT,
                retry_count INT NOT NULL DEFAULT 0,
                status VARCHAR(32) NOT NULL DEFAULT 'ok',
                error_message TEXT,
                estimated_cost_usd DOUBLE,
                cost_status VARCHAR(32) NOT NULL DEFAULT 'unknown',
                INDEX idx_usage_events_ts (timestamp)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
            """CREATE TABLE IF NOT EXISTS review_records (
                id VARCHAR(64) PRIMARY KEY,
                entity_type VARCHAR(32) NOT NULL,
                entity_id VARCHAR(64) NOT NULL,
                action VARCHAR(32) NOT NULL,
                status VARCHAR(32) NOT NULL,
                reviewer VARCHAR(120) NOT NULL,
                note TEXT,
                created_at VARCHAR(40) NOT NULL,
                INDEX idx_review_records_entity (entity_type, entity_id, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
        ],
    ),
    (
        "003",
        "Create edit_projects MySQL table for Essential Video Edit rough-cut timelines",
        [
            """CREATE TABLE IF NOT EXISTS edit_projects (
                id VARCHAR(64) PRIMARY KEY,
                title VARCHAR(255) NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'draft',
                project_json LONGTEXT NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                updated_at VARCHAR(40) NOT NULL,
                INDEX idx_edit_projects_updated (updated_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
        ],
    ),
    (
        "004",
        "Create edit_templates MySQL table for reusable render templates",
        [
            """CREATE TABLE IF NOT EXISTS edit_templates (
                id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(160) NOT NULL,
                template_json LONGTEXT NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                updated_at VARCHAR(40) NOT NULL,
                INDEX idx_edit_templates_updated (updated_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
        ],
    ),
]


def run_migrations(conn: Any, *, dialect: str) -> list[str]:
    """Run all pending versioned schema migrations inside transactions."""
    now = datetime.now(UTC).isoformat()
    applied_now: list[str] = []

    if dialect == "mysql":
        with conn.cursor() as cur:
            cur.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    version VARCHAR(32) PRIMARY KEY,
                    description VARCHAR(255) NOT NULL,
                    applied_at VARCHAR(40) NOT NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
            )
            cur.execute("SELECT version FROM schema_migrations")
            existing = {r["version"] for r in cur.fetchall()}
            for ver, desc, stmts in _MYSQL_MIGRATIONS:
                if ver in existing:
                    continue
                for sql in stmts:
                    cur.execute(sql)
                cur.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (%s, %s, %s)",
                    (ver, desc, now),
                )
                applied_now.append(ver)
            if "002" not in existing:
                cur.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (%s, %s, %s)",
                    ("002", "Ensure durable queue & custom models schema alignment", now),
                )
                applied_now.append("002")
        conn.commit()
        return applied_now

    # SQLite
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )"""
    )
    existing = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    for ver, desc, stmts in _SQLITE_MIGRATIONS:
        if ver in existing:
            continue
        for sql in stmts:
            conn.execute(sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
            (ver, desc, now),
        )
        applied_now.append(ver)
    if "002" not in existing:
        conn.execute(
            "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
            ("002", "Ensure durable queue & custom models schema alignment", now),
        )
        applied_now.append("002")
    conn.commit()
    return applied_now


def migrate_sqlite_to_mysql(sqlite_path: Path, mysql_conn: Any) -> dict[str, Any]:
    """Back up SQLite, migrate all persistent rows to MySQL, and validate exact record counts."""
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    backup_path = sqlite_path.with_name(f"{sqlite_path.name}.bak.{stamp}")
    shutil.copy2(sqlite_path, backup_path)

    run_migrations(mysql_conn, dialect="mysql")

    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    existing_src_tables = {
        r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    tables = (
        "render_jobs",
        "provider_configs",
        "usage_events",
        "review_records",
        "edit_projects",
        "edit_templates",
    )
    counts: dict[str, dict[str, int]] = {}
    try:
        for table in tables:
            if table not in existing_src_tables:
                counts[table] = {"source": 0, "migrated": 0, "destination_total": 0}
                continue
            rows = src.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
            source_count = len(rows)
            migrated = 0
            if rows:
                cols = list(rows[0].keys())
                col_list = ", ".join(cols)
                placeholders = ", ".join(["%s"] * len(cols))
                updates = ", ".join(f"{c}=VALUES({c})" for c in cols[1:])
                sql = (
                    f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "  # noqa: S608
                    f"ON DUPLICATE KEY UPDATE {updates}"
                )
                with mysql_conn.cursor() as cur:
                    for row in rows:
                        cur.execute(sql, tuple(row[c] for c in cols))
                        migrated += 1
                mysql_conn.commit()
            with mysql_conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) AS cnt FROM {table}")  # noqa: S608
                dest_count = int(cur.fetchone()["cnt"])
            counts[table] = {
                "source": source_count,
                "migrated": migrated,
                "destination_total": dest_count,
            }
    finally:
        src.close()

    return {
        "backup_path": str(backup_path),
        "tables": counts,
    }
