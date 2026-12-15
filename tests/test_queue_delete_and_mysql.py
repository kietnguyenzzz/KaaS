"""Tests for Render Queue safe deletion, Laragon MySQL config/migrations, Search & Hero UI."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaytiee.api.app import create_app  # noqa: E402
from kaytiee.api.store import LocalStore  # noqa: E402
from kaytiee.config.settings import Settings  # noqa: E402
from kaytiee.core.credentials import MemoryCredentialStore  # noqa: E402
from kaytiee.core.errors import ConfigurationError  # noqa: E402
from kaytiee.db import check_database_connection, parse_mysql_url  # noqa: E402


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        home=tmp_path,
        storage_dir=tmp_path / "storage",
        log_to_file=False,
        **overrides,
    )


def test_render_queue_state_safe_deletion_and_file_preservation(tmp_path: Path):
    settings = _make_settings(tmp_path)
    app = create_app(settings, credential_store=MemoryCredentialStore(), start_worker=False)
    store: LocalStore = app.state.store

    # Seed jobs across all key lifecycle states
    queued_mp4 = settings.exports_dir / "queued.mp4"
    running_mp4 = settings.exports_dir / "running.mp4"
    failed_mp4 = settings.exports_dir / "failed.mp4"
    completed_mp4 = settings.exports_dir / "completed.mp4"
    completed_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42kept-safely")

    store.create_job("job_q", "proj_1", queued_mp4, title="Queued Job")
    store.create_job("job_r", "proj_1", running_mp4, title="Running Job")
    store.update_job("job_r", status="running", stage="rendering_ffmpeg", progress=45)
    store.create_job("job_f", "proj_1", failed_mp4, title="Failed Job")
    store.update_job("job_f", status="failed", error="Simulated failure")
    store.create_job("job_c", "proj_1", completed_mp4, title="Completed Job")
    store.update_job("job_c", status="completed", result={"ok": True})

    with TestClient(app) as client:
        # 1. Running job MUST NOT be unsafely deleted
        res_run = client.delete("/api/renders/job_r")
        assert res_run.status_code == 409
        assert client.get("/api/renders/job_r").status_code == 200

        # 2. Queued job can be safely deleted
        res_q = client.delete("/api/renders/job_q")
        assert res_q.status_code == 200
        assert res_q.json()["deleted"] is True
        assert client.get("/api/renders/job_q").status_code == 404

        # 3. Failed job can be safely deleted
        res_f = client.delete("/api/renders/job_f")
        assert res_f.status_code == 200
        assert client.get("/api/renders/job_f").status_code == 404

        # 4. Completed job record deletion MUST preserve exported MP4 file on disk
        res_c = client.delete("/api/renders/job_c")
        assert res_c.status_code == 200
        assert res_c.json()["exported_file_preserved"] is True
        assert client.get("/api/renders/job_c").status_code == 404
        assert completed_mp4.is_file()  # Exported MP4 untouched!

        # 5. Separate explicit exported file deletion works when requested
        file_only_mp4 = settings.exports_dir / "explicit_del.mp4"
        file_only_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42delete-me")
        store.create_job("job_c2", "proj_1", file_only_mp4, title="Completed 2")
        store.update_job("job_c2", status="completed", result={"ok": True})
        res_file = client.delete("/api/renders/job_c2/file")
        assert res_file.status_code == 200
        assert res_file.json()["deleted_file"] is True
        assert not file_only_mp4.exists()

        # 6. Deleting missing job returns 404
        assert client.delete("/api/renders/does_not_exist").status_code == 404


def test_laragon_mysql_url_parsing_secret_masking_and_migrations(tmp_path: Path):
    raw_url = "mysql+pymysql://root:SuperSecretLaragonPass@127.0.0.1:4406/kaas_db"
    cfg = parse_mysql_url(raw_url)
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 4406
    assert cfg.user == "root"
    assert cfg.database == "kaas_db"
    assert "SuperSecretLaragonPass" not in cfg.masked_url
    assert ":****@" in cfg.masked_url

    settings = _make_settings(tmp_path, database_url=SecretStr(raw_url))
    assert "SuperSecretLaragonPass" not in settings.masked_database_url
    assert "127.0.0.1:4406/kaas_db" in settings.masked_database_url

    # Missing database name must fail cleanly
    with pytest.raises(ConfigurationError, match="database name"):
        parse_mysql_url("mysql+pymysql://root:pass@127.0.0.1:4406/")

    # SQLite default check & versioned schema_migrations table
    sqlite_settings = _make_settings(tmp_path)
    health = check_database_connection(sqlite_settings)
    assert health.ok is True
    assert health.dialect == "sqlite"

    store = LocalStore(sqlite_settings.storage_root / "kaytiee.sqlite3")
    with store.connect() as conn:
        vers = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert {"001", "002"}.issubset(vers)


def test_hero_banner_unified_search_and_three_dot_menu_contracts(tmp_path: Path):
    app = create_app(
        _make_settings(tmp_path), credential_store=MemoryCredentialStore(), start_worker=False
    )
    with TestClient(app) as client:
        html = client.get("/").text
        assert "hero-banner" in html
        assert "KaaS AI CREATIVE STUDIO" in html
        assert "Biến ý tưởng thành video đáng xem." in html
        assert "homeStartCreateBtn" in html
        assert "Khám phá dự án" in html
        assert "search-field" in html
        assert 'data-clear-input="projectSearchInput"' in html

        js = client.get("/static/app.js").text
        assert "data-job-menu-trigger" in js
        assert "closeAllJobMenus" in js
        assert "confirmDeleteRenderJob" in js
        assert "confirmDeleteRenderFile" in js
        assert "alert(" not in js
        assert "prompt(" not in js

        db_status = client.get("/api/database/status")
        assert db_status.status_code == 200
        assert db_status.json()["dialect"] == "sqlite"
