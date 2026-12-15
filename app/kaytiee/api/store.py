"""SQLite persistence adapter for durable render jobs, usage ledger, provider prefs, and reviews.

Security invariant:
- NEVER stores plaintext API keys or credentials. Only non-secret provider metadata
  (selected models, enabled flags, last test status, optional user-entered unit prices).
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from kaytiee.db.database import open_mysql_connection, parse_mysql_url
from kaytiee.db.migrations import run_migrations

_JOB_EXTRA_COLUMNS: dict[str, str] = {
    "job_type": "TEXT NOT NULL DEFAULT 'package_render'",
    "stage": "TEXT NOT NULL DEFAULT 'queued'",
    "progress": "INTEGER NOT NULL DEFAULT 0",
    "render_mode": "TEXT NOT NULL DEFAULT 'vector'",
    "title": "TEXT",
    "payload_json": "TEXT",
    "attempt": "INTEGER NOT NULL DEFAULT 1",
    "max_attempts": "INTEGER NOT NULL DEFAULT 2",
    "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
}


class LocalStore:
    def __init__(self, database: Path, *, database_url: str | None = None) -> None:
        self.database = database
        self._raw_url = (database_url or "").strip()
        self.dialect = (
            "mysql"
            if self._raw_url.lower().startswith(("mysql://", "mysql+pymysql://"))
            else "sqlite"
        )
        self._mysql_cfg = parse_mysql_url(self._raw_url) if self.dialect == "mysql" else None
        if self.dialect == "sqlite":
            self.database.parent.mkdir(parents=True, exist_ok=True)
            with self.connect() as db:
                db.execute("PRAGMA journal_mode=WAL")
                run_migrations(db, dialect="sqlite")
                self._migrate_render_jobs(db)
                self._migrate_provider_configs(db)
        else:
            with self._session() as conn:
                run_migrations(conn, dialect="mysql")

    @property
    def _ph(self) -> str:
        return "%s" if self.dialect == "mysql" else "?"

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.dialect == "mysql" else query

    @contextmanager
    def _session(self):
        if self.dialect == "mysql":
            assert self._mysql_cfg is not None  # noqa: S101
            conn = open_mysql_connection(self._mysql_cfg)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        else:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _exec(self, conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
        q = self._sql(sql)
        if self.dialect == "mysql":
            cur = conn.cursor()
            cur.execute(q, params)
            return cur
        return conn.execute(q, params)

    @staticmethod
    def _migrate_render_jobs(db: sqlite3.Connection) -> None:
        existing = {row["name"] for row in db.execute("PRAGMA table_info(render_jobs)").fetchall()}
        for col, ddl in _JOB_EXTRA_COLUMNS.items():
            if col not in existing:
                db.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} {ddl}")

    @staticmethod
    def _migrate_provider_configs(db: sqlite3.Connection) -> None:
        existing = {
            row["name"] for row in db.execute("PRAGMA table_info(provider_configs)").fetchall()
        }
        if "custom_models_json" not in existing:
            db.execute("ALTER TABLE provider_configs ADD COLUMN custom_models_json TEXT")

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def now() -> str:
        return datetime.now(UTC).isoformat()

    # -------------------- Durable Render Jobs --------------------

    def create_job(
        self,
        job_id: str,
        project_id: str,
        output_path: Path,
        *,
        job_type: str = "package_render",
        render_mode: str = "vector",
        title: str | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 2,
    ) -> dict[str, Any]:
        now = self.now()
        payload_json = json.dumps(payload, ensure_ascii=False) if payload else None
        with self.connect() as db:
            db.execute(
                """INSERT INTO render_jobs (
                    id, project_id, status, output_path, created_at, updated_at,
                    result_json, error, job_type, stage, progress, render_mode,
                    title, payload_json, attempt, max_attempts, cancel_requested
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, 1, ?, 0)""",
                (
                    job_id,
                    project_id,
                    "queued",
                    str(output_path),
                    now,
                    now,
                    job_type,
                    "queued",
                    0,
                    render_mode,
                    title,
                    payload_json,
                    max_attempts,
                ),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def update_job(
        self,
        job_id: str,
        *,
        status: str,
        stage: str | None = None,
        progress: int | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        result_json = json.dumps(result, ensure_ascii=False) if result else None
        eff_stage = stage or status
        if progress is None:
            if status == "completed":
                eff_progress = 100
            elif status == "running":
                eff_progress = 20
            elif status in {"failed", "cancelled"}:
                eff_progress = 0
            else:
                eff_progress = 0
        else:
            eff_progress = max(0, min(100, int(progress)))
        with self.connect() as db:
            db.execute(
                """UPDATE render_jobs
                   SET status=?, stage=?, progress=?, updated_at=?, result_json=?, error=?
                   WHERE id=?""",
                (status, eff_stage, eff_progress, self.now(), result_json, error, job_id),
            )

    def update_stage(self, job_id: str, *, stage: str, progress: int) -> None:
        clamped = max(0, min(100, int(progress)))
        with self.connect() as db:
            db.execute(
                "UPDATE render_jobs SET stage=?, progress=?, updated_at=? WHERE id=?",
                (stage, clamped, self.now(), job_id),
            )

    def claim_next_queued_job(self) -> dict[str, Any] | None:
        """Atomically claim the oldest queued job that has not been cancelled."""
        with self.connect() as db:
            row = db.execute(
                """SELECT id FROM render_jobs
                   WHERE status='queued' AND cancel_requested=0
                   ORDER BY created_at ASC LIMIT 1"""
            ).fetchone()
            if row is None:
                return None
            job_id = row["id"]
            cur = db.execute(
                """UPDATE render_jobs
                   SET status='running', stage='preparing', progress=10, updated_at=?
                   WHERE id=? AND status='queued' AND cancel_requested=0""",
                (self.now(), job_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_job(job_id)

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job["status"] == "queued":
            with self.connect() as db:
                db.execute(
                    """UPDATE render_jobs
                       SET status='cancelled', stage='cancelled', cancel_requested=1,
                           updated_at=?, error='Cancelled by user before execution'
                       WHERE id=? AND status='queued'""",
                    (self.now(), job_id),
                )
        elif job["status"] == "running":
            with self.connect() as db:
                db.execute(
                    "UPDATE render_jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                    (self.now(), job_id),
                )
        return self.get_job(job_id)

    def is_cancel_requested(self, job_id: str) -> bool:
        with self.connect() as db:
            row = db.execute(
                "SELECT cancel_requested FROM render_jobs WHERE id=?", (job_id,)
            ).fetchone()
        return bool(row and row["cancel_requested"])

    def retry_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job["status"] not in {"failed", "cancelled"}:
            return job
        if not job.get("payload"):
            return None
        with self.connect() as db:
            db.execute(
                """UPDATE render_jobs
                   SET status='queued', stage='queued', progress=0, error=NULL,
                       result_json=NULL, cancel_requested=0, attempt=attempt+1, updated_at=?
                   WHERE id=?""",
                (self.now(), job_id),
            )
        return self.get_job(job_id)

    def recover_interrupted_jobs(self) -> int:
        """On startup, recover any jobs left in 'running' state from an abrupt shutdown."""
        now = self.now()
        with self.connect() as db:
            cur = db.execute(
                """UPDATE render_jobs
                   SET status='failed', stage='interrupted',
                       error='Worker restarted while job was running. Use Retry to re-run safely.',
                       updated_at=?
                   WHERE status='running'""",
                (now,),
            )
            return int(cur.rowcount)

    def delete_job(self, job_id: str) -> tuple[str, dict[str, Any] | None]:
        """Safely delete a render queue record without deleting exported files or projects.

        Returns `(outcome, job_snapshot)` where outcome is:
        - `'not_found'`: job does not exist.
        - `'running_blocked'`: job is currently running (must cancel first to avoid worker races).
        - `'deleted'`: database record was safely deleted.
        """
        job = self.get_job(job_id)
        if job is None:
            return "not_found", None
        if job["status"] == "running":
            return "running_blocked", job
        with self._session() as conn:
            if job["status"] == "queued":
                cur = self._exec(
                    conn,
                    "DELETE FROM render_jobs WHERE id=? AND status='queued'",
                    (job_id,),
                )
            else:
                cur = self._exec(
                    conn,
                    "DELETE FROM render_jobs WHERE id=? AND status != 'running'",
                    (job_id,),
                )
            if cur.rowcount == 0:
                return "running_blocked", self.get_job(job_id)
        return "deleted", job

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM render_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
        raw_payload = item.pop("payload_json", None)
        item["payload"] = json.loads(raw_payload) if raw_payload else None
        item["cancel_requested"] = bool(item.get("cancel_requested"))
        return item

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT id FROM render_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [item for row in rows if (item := self.get_job(row["id"])) is not None]

    # -------------------- Non-Secret Provider Preferences --------------------

    def get_provider_config(self, provider_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM provider_configs WHERE provider_id=?", (provider_id,)
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["enabled"] = bool(data.get("enabled", 1))
        data["last_test_ok"] = None if data["last_test_ok"] is None else bool(data["last_test_ok"])
        data["selected_models"] = (
            json.loads(data.pop("selected_models_json")) if data.get("selected_models_json") else {}
        )
        data["custom_pricing"] = (
            json.loads(data.pop("custom_pricing_json")) if data.get("custom_pricing_json") else {}
        )
        raw_cm = data.pop("custom_models_json", None)
        data["custom_models"] = json.loads(raw_cm) if raw_cm else []
        return data

    def upsert_provider_config(
        self,
        provider_id: str,
        *,
        enabled: bool | None = None,
        selected_models: dict[str, str] | None = None,
        custom_pricing: dict[str, float] | None = None,
        custom_models: list[dict[str, Any]] | None = None,
        last_test_ok: bool | None = None,
        last_test_status: str | None = None,
        last_test_message: str | None = None,
        last_test_at: str | None = None,
    ) -> dict[str, Any]:
        existing = self.get_provider_config(provider_id) or {}
        eff_enabled = existing.get("enabled", True) if enabled is None else enabled
        eff_models = {**(existing.get("selected_models") or {}), **(selected_models or {})}
        eff_pricing = {**(existing.get("custom_pricing") or {}), **(custom_pricing or {})}
        eff_custom_models = (
            existing.get("custom_models") or [] if custom_models is None else custom_models
        )
        eff_test_ok = existing.get("last_test_ok") if last_test_ok is None else last_test_ok
        eff_test_status = (
            existing.get("last_test_status") if last_test_status is None else last_test_status
        )
        eff_test_msg = (
            existing.get("last_test_message") if last_test_message is None else last_test_message
        )
        eff_test_at = existing.get("last_test_at") if last_test_at is None else last_test_at
        now = self.now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO provider_configs (
                    provider_id, enabled, selected_models_json, last_test_ok,
                    last_test_status, last_test_message, last_test_at,
                    custom_pricing_json, custom_models_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    selected_models_json=excluded.selected_models_json,
                    last_test_ok=excluded.last_test_ok,
                    last_test_status=excluded.last_test_status,
                    last_test_message=excluded.last_test_message,
                    last_test_at=excluded.last_test_at,
                    custom_pricing_json=excluded.custom_pricing_json,
                    custom_models_json=excluded.custom_models_json,
                    updated_at=excluded.updated_at""",
                (
                    provider_id,
                    1 if eff_enabled else 0,
                    json.dumps(eff_models, ensure_ascii=False),
                    None if eff_test_ok is None else (1 if eff_test_ok else 0),
                    eff_test_status,
                    eff_test_msg,
                    eff_test_at,
                    json.dumps(eff_pricing, ensure_ascii=False),
                    json.dumps(eff_custom_models, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_provider_config(provider_id)  # type: ignore[return-value]

    # -------------------- BYOK Usage & Cost Transparency --------------------

    def record_usage(
        self,
        *,
        provider: str,
        model: str,
        capability: str,
        project_id: str | None = None,
        job_id: str | None = None,
        request_count: int = 1,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        image_count: int = 0,
        video_seconds: float = 0.0,
        audio_seconds: float = 0.0,
        latency_ms: int | None = None,
        retry_count: int = 0,
        status: str = "ok",
        error_message: str | None = None,
        estimated_cost_usd: float | None = None,
        cost_status: str = "unknown",
    ) -> str:
        event_id = uuid4().hex
        eff_total = total_tokens or (input_tokens + output_tokens)
        if provider in {"local_ffmpeg", "mock", "windows_sapi"} and cost_status == "unknown":
            cost_status = "zero_local"
            estimated_cost_usd = 0.0
        with self.connect() as db:
            db.execute(
                """INSERT INTO usage_events (
                    id, provider, model, capability, project_id, job_id, timestamp,
                    request_count, input_tokens, output_tokens, total_tokens,
                    image_count, video_seconds, audio_seconds, latency_ms, retry_count,
                    status, error_message, estimated_cost_usd, cost_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id,
                    provider,
                    model,
                    capability,
                    project_id,
                    job_id,
                    self.now(),
                    request_count,
                    input_tokens,
                    output_tokens,
                    eff_total,
                    image_count,
                    video_seconds,
                    audio_seconds,
                    latency_ms,
                    retry_count,
                    status,
                    error_message[:500] if error_message else None,
                    estimated_cost_usd,
                    cost_status,
                ),
            )
        return event_id

    def list_usage(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM usage_events ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def summarize_usage(self) -> dict[str, Any]:
        with self.connect() as db:
            totals = db.execute(
                """SELECT
                    COUNT(*) AS event_count,
                    COALESCE(SUM(request_count), 0) AS total_requests,
                    COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS total_output_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(image_count), 0) AS total_images,
                    COALESCE(SUM(video_seconds), 0.0) AS total_video_seconds,
                    COALESCE(SUM(audio_seconds), 0.0) AS total_audio_seconds,
                    COALESCE(SUM(CASE WHEN estimated_cost_usd IS NOT NULL
                        THEN estimated_cost_usd ELSE 0.0 END), 0.0) AS known_cost_usd,
                    SUM(CASE WHEN cost_status = 'unknown' THEN 1 ELSE 0 END) AS unknown_cost_events
                FROM usage_events"""
            ).fetchone()
            by_provider_rows = db.execute(
                """SELECT
                    provider,
                    capability,
                    COUNT(*) AS events,
                    COALESCE(SUM(request_count), 0) AS requests,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(image_count), 0) AS images,
                    COALESCE(SUM(video_seconds), 0.0) AS video_seconds,
                    COALESCE(SUM(audio_seconds), 0.0) AS audio_seconds
                FROM usage_events
                GROUP BY provider, capability
                ORDER BY provider, capability"""
            ).fetchall()
        summary = dict(totals) if totals else {}
        summary["unknown_cost_events"] = int(summary.get("unknown_cost_events") or 0)
        summary["by_provider"] = [dict(r) for r in by_provider_rows]
        summary["pricing_notice"] = (
            "KaaS chỉ ghi nhận usage thực tế từ provider. Chi phí chỉ được ước tính khi bạn "
            "cấu hình đơn giá; các sự kiện chưa có đơn giá được đánh dấu 'unknown' "
            "và không tự bịa số tiền."
        )
        return summary

    # -------------------- Review Audit Trail --------------------

    def record_review(
        self,
        *,
        entity_type: str,
        entity_id: str,
        action: str,
        status: str,
        reviewer: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        rec_id = uuid4().hex
        now = self.now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO review_records
                   (id, entity_type, entity_id, action, status, reviewer, note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (rec_id, entity_type, entity_id, action, status, reviewer, note, now),
            )
        return {
            "id": rec_id,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "action": action,
            "status": status,
            "reviewer": reviewer,
            "note": note,
            "created_at": now,
        }

    def list_reviews(
        self,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if entity_type:
            clauses.append("entity_type=?")
            params.append(entity_type)
        if entity_id:
            clauses.append("entity_id=?")
            params.append(entity_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.connect() as db:
            rows = db.execute(
                f"SELECT * FROM review_records {where} ORDER BY created_at DESC LIMIT ?",  # noqa: S608
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_reviews(self, *, entity_type: str, entity_id: str) -> int:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM review_records WHERE entity_type=? AND entity_id=?",
                (entity_type, entity_id),
            )
            return int(cur.rowcount)
