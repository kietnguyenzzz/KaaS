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
from kaytiee.modules.video.edit_schemas import EditProject, EditTemplate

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
                self._ensure_credit_tables(db)
        else:
            with self._session() as conn:
                run_migrations(conn, dialect="mysql")
                self._ensure_credit_tables(conn)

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

    def _ensure_credit_tables(self, conn: Any) -> None:
        """Create commercial-ready credit wallet, ledger, and billing config tables."""
        self._exec(
            conn,
            """CREATE TABLE IF NOT EXISTS credit_wallets (
                account_id VARCHAR(64) PRIMARY KEY,
                balance INTEGER NOT NULL DEFAULT 0,
                updated_at VARCHAR(64) NOT NULL
            )""",
        )
        self._exec(
            conn,
            """CREATE TABLE IF NOT EXISTS credit_ledger (
                id VARCHAR(64) PRIMARY KEY,
                account_id VARCHAR(64) NOT NULL,
                delta INTEGER NOT NULL,
                balance_after INTEGER NOT NULL,
                tx_type VARCHAR(32) NOT NULL,
                job_id VARCHAR(64),
                note TEXT,
                created_at VARCHAR(64) NOT NULL
            )""",
        )
        self._exec(
            conn,
            """CREATE TABLE IF NOT EXISTS billing_config (
                id VARCHAR(32) PRIMARY KEY,
                mode VARCHAR(32) NOT NULL DEFAULT 'byok_free',
                rates_json TEXT NOT NULL,
                updated_at VARCHAR(64) NOT NULL
            )""",
        )
        now = self.now()
        row = self._exec(
            conn, "SELECT account_id FROM credit_wallets WHERE account_id=?", ("default",)
        ).fetchone()
        if row is None:
            self._exec(
                conn,
                "INSERT INTO credit_wallets (account_id, balance, updated_at) VALUES (?, ?, ?)",
                ("default", 100, now),
            )
        cfg_row = self._exec(
            conn, "SELECT id FROM billing_config WHERE id=?", ("default",)
        ).fetchone()
        if cfg_row is None:
            default_rates = {
                "vector_per_scene": 0,
                "keyframe_motion_per_scene": 2,
                "omni_video_per_scene": 5,
                "tts_per_30s": 1,
            }
            self._exec(
                conn,
                "INSERT INTO billing_config (id, mode, rates_json, updated_at) VALUES (?, ?, ?, ?)",
                ("default", "byok_free", json.dumps(default_rates), now),
            )

    def delete_reviews(self, *, entity_type: str, entity_id: str) -> int:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM review_records WHERE entity_type=? AND entity_id=?",
                (entity_type, entity_id),
            )
            return int(cur.rowcount)

    # -------------------- Bulk Queue Management --------------------

    def bulk_delete_jobs(self, *, scope: str = "finished") -> tuple[int, list[dict[str, Any]]]:
        """Delete multiple non-running render jobs safely; never deletes 'running' jobs.

        scope:
        - 'finished': completed, failed, cancelled
        - 'failed': failed, cancelled
        - 'all': queued, completed, failed, cancelled (everything except 'running')
        """
        allowed_statuses = {
            "finished": ("completed", "failed", "cancelled"),
            "failed": ("failed", "cancelled"),
            "all": ("queued", "completed", "failed", "cancelled"),
        }.get(scope, ("completed", "failed", "cancelled"))
        placeholders = ",".join("?" for _ in allowed_statuses)
        with self._session() as conn:
            rows = self._exec(
                conn,
                f"SELECT * FROM render_jobs WHERE status IN ({placeholders})",  # noqa: S608
                allowed_statuses,
            ).fetchall()
            deleted_jobs = []
            for r in rows:
                item = dict(r)
                raw_res = item.pop("result_json", None)
                item["result"] = json.loads(raw_res) if raw_res else None
                raw_pl = item.pop("payload_json", None)
                item["payload"] = json.loads(raw_pl) if raw_pl else None
                deleted_jobs.append(item)
            if deleted_jobs:
                self._exec(
                    conn,
                    f"DELETE FROM render_jobs WHERE status IN ({placeholders})",  # noqa: S608
                    allowed_statuses,
                )
        return len(deleted_jobs), deleted_jobs

    # -------------------- Commercial Credit Wallet & Ledger --------------------

    def get_billing_config(self) -> dict[str, Any]:
        with self._session() as conn:
            row = self._exec(
                conn, "SELECT * FROM billing_config WHERE id=?", ("default",)
            ).fetchone()
        if row is None:
            return {
                "mode": "byok_free",
                "rates": {
                    "vector_per_scene": 0,
                    "keyframe_motion_per_scene": 2,
                    "omni_video_per_scene": 5,
                    "tts_per_30s": 1,
                },
            }
        d = dict(row)
        rates = json.loads(d["rates_json"]) if d.get("rates_json") else {}
        return {
            "mode": d.get("mode", "byok_free"),
            "rates": rates,
            "updated_at": d.get("updated_at"),
        }

    def update_billing_config(
        self, *, mode: str | None = None, rates: dict[str, int] | None = None
    ) -> dict[str, Any]:
        current = self.get_billing_config()
        new_mode = mode if mode in {"byok_free", "credit_enforced"} else current["mode"]
        merged_rates = {**current["rates"]}
        if rates:
            for k in (
                "vector_per_scene",
                "keyframe_motion_per_scene",
                "omni_video_per_scene",
                "tts_per_30s",
            ):
                if k in rates:
                    merged_rates[k] = max(0, min(1000, int(rates[k])))
        now = self.now()
        with self._session() as conn:
            self._exec(
                conn,
                "UPDATE billing_config SET mode=?, rates_json=?, updated_at=? WHERE id=?",
                (new_mode, json.dumps(merged_rates), now, "default"),
            )
        return {"mode": new_mode, "rates": merged_rates, "updated_at": now}

    def estimate_render_credits(
        self,
        *,
        render_mode: str,
        scenes_count: int,
        duration_seconds: float,
        use_live_gemini: bool,
        uses_ai_tts: bool = False,
    ) -> dict[str, Any]:
        cfg = self.get_billing_config()
        rates = cfg["rates"]
        n_scenes = max(1, int(scenes_count))
        if render_mode == "vector" or not use_live_gemini:
            per_scene = int(rates.get("vector_per_scene", 0))
            visual_credits = per_scene * n_scenes
        elif render_mode == "omni_video":
            per_scene = int(rates.get("omni_video_per_scene", 5))
            visual_credits = per_scene * n_scenes
        else:
            per_scene = int(rates.get("keyframe_motion_per_scene", 2))
            visual_credits = per_scene * n_scenes
        tts_units = max(1, int((max(1.0, float(duration_seconds)) + 29.0) // 30.0))
        tts_credits = int(rates.get("tts_per_30s", 1)) * tts_units if uses_ai_tts else 0
        total = visual_credits + tts_credits
        return {
            "mode": cfg["mode"],
            "estimated_credits": total,
            "visual_credits": visual_credits,
            "tts_credits": tts_credits,
            "scenes_count": n_scenes,
            "render_mode": render_mode,
            "use_live_gemini": use_live_gemini,
            "charged_in_current_mode": total if cfg["mode"] == "credit_enforced" else 0,
        }

    def get_credit_wallet(self, account_id: str = "default", *, limit: int = 30) -> dict[str, Any]:
        cfg = self.get_billing_config()
        with self._session() as conn:
            w = self._exec(
                conn, "SELECT * FROM credit_wallets WHERE account_id=?", (account_id,)
            ).fetchone()
            txs = self._exec(
                conn,
                "SELECT * FROM credit_ledger WHERE account_id=? ORDER BY created_at DESC LIMIT ?",
                (account_id, max(1, min(200, limit))),
            ).fetchall()
        balance = int(dict(w)["balance"]) if w else 0
        return {
            "account_id": account_id,
            "balance": balance,
            "mode": cfg["mode"],
            "rates": cfg["rates"],
            "transactions": [dict(r) for r in txs],
        }

    def topup_credits(
        self,
        amount: int,
        *,
        account_id: str = "default",
        note: str = "Nạp credit thủ công (Admin/Local)",
    ) -> dict[str, Any]:
        if amount <= 0:
            raise ValueError("Số credit nạp phải lớn hơn 0.")
        now = self.now()
        tx_id = uuid4().hex
        with self._session() as conn:
            row = self._exec(
                conn, "SELECT balance FROM credit_wallets WHERE account_id=?", (account_id,)
            ).fetchone()
            cur_bal = int(dict(row)["balance"]) if row else 0
            new_bal = cur_bal + int(amount)
            if row is None:
                self._exec(
                    conn,
                    "INSERT INTO credit_wallets (account_id, balance, updated_at) VALUES (?, ?, ?)",
                    (account_id, new_bal, now),
                )
            else:
                self._exec(
                    conn,
                    "UPDATE credit_wallets SET balance=?, updated_at=? WHERE account_id=?",
                    (new_bal, now, account_id),
                )
            self._exec(
                conn,
                """INSERT INTO credit_ledger
                   (id, account_id, delta, balance_after, tx_type, job_id, note, created_at)
                   VALUES (?, ?, ?, ?, ?, NULL, ?, ?)""",
                (tx_id, account_id, int(amount), new_bal, "topup", note[:300], now),
            )
        return self.get_credit_wallet(account_id)

    def reserve_credits_for_job(
        self,
        *,
        job_id: str,
        amount: int,
        account_id: str = "default",
        note: str = "Tạm giữ credit cho render job",
    ) -> tuple[bool, int]:
        """Atomically deduct `amount` credits if sufficient; returns `(ok, new_balance)`."""
        if amount <= 0:
            wallet = self.get_credit_wallet(account_id, limit=1)
            return True, int(wallet["balance"])
        now = self.now()
        tx_id = uuid4().hex
        with self._session() as conn:
            row = self._exec(
                conn, "SELECT balance FROM credit_wallets WHERE account_id=?", (account_id,)
            ).fetchone()
            cur_bal = int(dict(row)["balance"]) if row else 0
            if cur_bal < amount:
                return False, cur_bal
            new_bal = cur_bal - int(amount)
            self._exec(
                conn,
                "UPDATE credit_wallets SET balance=?, updated_at=? WHERE account_id=?",
                (new_bal, now, account_id),
            )
            self._exec(
                conn,
                """INSERT INTO credit_ledger
                   (id, account_id, delta, balance_after, tx_type, job_id, note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (tx_id, account_id, -int(amount), new_bal, "reserve", job_id, note[:300], now),
            )
        return True, new_bal

    def refund_job_credits(
        self,
        *,
        job_id: str,
        account_id: str = "default",
        reason: str = "Hoàn credit tự động do job lỗi/hủy",
    ) -> int:
        """Idempotently refund any reserved credits for `job_id` (never double-refunds)."""
        now = self.now()
        with self._session() as conn:
            rows = self._exec(
                conn,
                "SELECT delta, tx_type FROM credit_ledger WHERE account_id=? AND job_id=?",
                (account_id, job_id),
            ).fetchall()
            if not rows:
                return 0
            already_refunded = any(dict(r)["tx_type"] == "refund" for r in rows)
            if already_refunded:
                return 0
            reserved_total = sum(
                -int(dict(r)["delta"]) for r in rows if dict(r)["tx_type"] == "reserve"
            )
            if reserved_total <= 0:
                return 0
            w = self._exec(
                conn, "SELECT balance FROM credit_wallets WHERE account_id=?", (account_id,)
            ).fetchone()
            cur_bal = int(dict(w)["balance"]) if w else 0
            new_bal = cur_bal + reserved_total
            self._exec(
                conn,
                "UPDATE credit_wallets SET balance=?, updated_at=? WHERE account_id=?",
                (new_bal, now, account_id),
            )
            self._exec(
                conn,
                """INSERT INTO credit_ledger
                   (id, account_id, delta, balance_after, tx_type, job_id, note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    uuid4().hex,
                    account_id,
                    reserved_total,
                    new_bal,
                    "refund",
                    job_id,
                    reason[:300],
                    now,
                ),
            )
            return reserved_total

    # -------------------- Essential Video Edit Projects --------------------

    def create_edit_project(self, project: EditProject) -> EditProject:
        now = self.now()
        stored = project.model_copy(
            update={
                "created_at": project.created_at or now,
                "updated_at": now,
            }
        )
        payload = stored.model_dump_json()
        with self._session() as conn:
            self._exec(
                conn,
                """INSERT INTO edit_projects
                   (id, title, status, project_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    stored.id,
                    stored.title,
                    stored.status,
                    payload,
                    stored.created_at,
                    stored.updated_at,
                ),
            )
        return stored

    def get_edit_project(self, edit_id: str) -> EditProject | None:
        with self._session() as conn:
            row = self._exec(
                conn,
                "SELECT project_json FROM edit_projects WHERE id=?",
                (edit_id,),
            ).fetchone()
        if row is None:
            return None
        raw = dict(row)["project_json"]
        return EditProject.model_validate_json(raw)

    def list_edit_projects(self, limit: int = 100) -> list[EditProject]:
        with self._session() as conn:
            rows = self._exec(
                conn,
                "SELECT project_json FROM edit_projects ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [EditProject.model_validate_json(dict(r)["project_json"]) for r in rows]

    def update_edit_project(self, project: EditProject) -> EditProject:
        now = self.now()
        updated = project.model_copy(update={"updated_at": now})
        payload = updated.model_dump_json()
        with self._session() as conn:
            cur = self._exec(
                conn,
                """UPDATE edit_projects
                   SET title=?, status=?, project_json=?, updated_at=?
                   WHERE id=?""",
                (
                    updated.title,
                    updated.status,
                    payload,
                    updated.updated_at,
                    updated.id,
                ),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Edit project '{updated.id}' not found")
        return updated

    def delete_edit_project(self, edit_id: str) -> bool:
        with self._session() as conn:
            cur = self._exec(conn, "DELETE FROM edit_projects WHERE id=?", (edit_id,))
            return bool(cur.rowcount > 0)

    # -------------------- Reusable Render Templates --------------------

    def create_edit_template(self, template: EditTemplate) -> EditTemplate:
        now = self.now()
        stored = template.model_copy(
            update={"created_at": template.created_at or now, "updated_at": now}
        )
        payload = stored.model_dump_json()
        with self._session() as conn:
            self._exec(
                conn,
                """INSERT INTO edit_templates
                   (id, name, template_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (stored.id, stored.name, payload, stored.created_at, stored.updated_at),
            )
        return stored

    def get_edit_template(self, template_id: str) -> EditTemplate | None:
        with self._session() as conn:
            row = self._exec(
                conn,
                "SELECT template_json FROM edit_templates WHERE id=?",
                (template_id,),
            ).fetchone()
        if row is None:
            return None
        return EditTemplate.model_validate_json(dict(row)["template_json"])

    def list_edit_templates(self, limit: int = 100) -> list[EditTemplate]:
        with self._session() as conn:
            rows = self._exec(
                conn,
                "SELECT template_json FROM edit_templates ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [EditTemplate.model_validate_json(dict(r)["template_json"]) for r in rows]

    def delete_edit_template(self, template_id: str) -> bool:
        with self._session() as conn:
            cur = self._exec(conn, "DELETE FROM edit_templates WHERE id=?", (template_id,))
            return bool(cur.rowcount > 0)
