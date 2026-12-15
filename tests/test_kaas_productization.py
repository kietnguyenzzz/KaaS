"""Acceptance tests for KaaS productization: BYOK, Usage Ledger, Durable Queue, E2E & UI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaytiee.api.app import create_app  # noqa: E402
from kaytiee.api.store import LocalStore  # noqa: E402
from kaytiee.config.settings import Settings  # noqa: E402
from kaytiee.core.credentials import (  # noqa: E402
    BYOKCredentialManager,
    CredentialStorageError,
    MemoryCredentialStore,
    ReadOnlyUnavailableStore,
)
from kaytiee.providers.ai.gemini import HttpResult  # noqa: E402


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        home=tmp_path,
        storage_dir=tmp_path / "storage",
        log_to_file=False,
    )


def test_byok_credential_security_persistence_and_provider_tests(tmp_path: Path):
    mem_store = MemoryCredentialStore()
    fake_secret = "AIzaSyByokTestNeverLeakToClientOrSqlite5678"  # noqa: S105

    def ok_get(url, headers, timeout):
        assert headers.get("x-goog-api-key") == fake_secret
        return HttpResult(
            200,
            json.dumps(
                {
                    "name": "models/gemini-2.5-pro",
                    "displayName": "Gemini 2.5 Pro",
                    "inputTokenLimit": 1048576,
                    "outputTokenLimit": 65536,
                }
            ),
        )

    settings = _make_settings(tmp_path)
    app1 = create_app(
        settings,
        credential_store=mem_store,
        gemini_get_transport=ok_get,
        start_worker=False,
    )
    with TestClient(app1) as client:
        # 1. Save credential via BYOK endpoint
        save_resp = client.put(
            "/api/providers/gemini/credential",
            json={"api_key": fake_secret},
        )
        assert save_resp.status_code == 200, save_resp.text
        assert fake_secret not in save_resp.text
        assert save_resp.json()["configured"] is True
        assert save_resp.json()["masked_hint"] == "••••5678"

        # 2. Update selected text model (non-secret preference)
        cfg_resp = client.put(
            "/api/providers/gemini/config",
            json={"selected_models": {"text": "gemini-2.5-pro"}},
        )
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["selected_models"]["text"] == "gemini-2.5-pro"

        # 3. Verify frontend endpoints NEVER expose raw secret
        for path in ("/api/providers", "/api/ai/status", "/api/health"):
            r = client.get(path)
            assert r.status_code == 200
            assert fake_secret not in r.text

        # 4. Connection test uses stored credential + selected model without burning quota
        test_resp = client.post("/api/providers/gemini/test")
        assert test_resp.status_code == 200
        assert fake_secret not in test_resp.text
        assert test_resp.json()["ok"] is True
        assert test_resp.json()["consumes_generation_quota"] is False

        # 5. Local FFmpeg provider test works offline
        local_test = client.post("/api/providers/local_ffmpeg/test")
        assert local_test.status_code == 200
        assert local_test.json()["consumes_generation_quota"] is False

    # 6. Verify SQLite file on disk NEVER contains raw secret
    sqlite_bytes = (settings.storage_root / "kaytiee.sqlite3").read_bytes()
    assert fake_secret.encode("utf-8") not in sqlite_bytes

    # 7. Simulate app restart with same SQLite + credential store -> preferences & key persist
    app2 = create_app(
        settings,
        credential_store=mem_store,
        gemini_get_transport=ok_get,
        start_worker=False,
    )
    with TestClient(app2) as client:
        providers = client.get("/api/providers").json()["items"]
        gemini = next(p for p in providers if p["id"] == "gemini")
        assert gemini["credential"]["configured"] is True
        assert gemini["credential"]["masked_hint"] == "••••5678"
        assert gemini["selected_models"]["text"] == "gemini-2.5-pro"
        assert gemini["last_test"]["ok"] is True

        # 8. Delete credential cleanly
        del_resp = client.delete("/api/providers/gemini/credential")
        assert del_resp.status_code == 200
        assert del_resp.json()["removed"] is True
        assert del_resp.json()["configured"] is False


def test_unavailable_os_store_never_falls_back_to_plaintext():
    mgr = BYOKCredentialManager(os_store=ReadOnlyUnavailableStore(), env_fallbacks={})
    assert mgr.is_writable is False
    with pytest.raises(CredentialStorageError, match="environment variables"):
        mgr.save_secret("gemini", "AIzaSyShouldNeverWritePlaintext12345")


def test_durable_queue_recovery_cancel_and_retry(tmp_path: Path):
    settings = _make_settings(tmp_path)
    store = LocalStore(settings.storage_root / "kaytiee.sqlite3")
    out_mp4 = settings.exports_dir / "interrupted.mp4"

    # Simulate a job that was 'running' when the server crashed
    store.create_job(
        "job_crash_1",
        "sb_123",
        out_mp4,
        job_type="storyboard_render",
        render_mode="vector",
        title="Interrupted Video",
        payload={"storyboard_id": "sb_123", "render_mode": "vector"},
    )
    store.update_job(
        "job_crash_1", status="running", stage="rendering_vector_animation", progress=50
    )

    # Simulate a queued job that user cancels before execution
    store.create_job(
        "job_cancel_2",
        "sb_456",
        settings.exports_dir / "cancel.mp4",
        job_type="storyboard_render",
        render_mode="vector",
        title="Cancelled Video",
        payload={"storyboard_id": "sb_456", "render_mode": "vector"},
    )

    recovered = store.recover_interrupted_jobs()
    assert recovered == 1
    crashed = store.get_job("job_crash_1")
    assert crashed is not None
    assert crashed["status"] == "failed"
    assert crashed["stage"] == "interrupted"

    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
    )
    with TestClient(app) as client:
        # Cancel queued job
        cancel_resp = client.post("/api/renders/job_cancel_2/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        # Retry interrupted job
        retry_resp = client.post("/api/renders/job_crash_1/retry")
        assert retry_resp.status_code == 200
        assert retry_resp.json()["status"] == "queued"
        assert retry_resp.json()["attempt"] == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required for real MP4 render")
def test_offline_e2e_storytelling_and_affiliate_workflows(tmp_path: Path):
    settings = _make_settings(tmp_path)
    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
    )
    with TestClient(app) as client:
        # --- A. UI Contract Check ---
        html = client.get("/").text
        for nav_hash in ("#home", "#create", "#projects", "#assets", "#review", "#settings"):
            assert nav_hash in html
        assert "KaaS" in html

        # --- B. Storytelling End-to-End (Character -> Storyboard -> Review -> Render MP4) ---
        char_resp = client.post(
            "/api/characters/manual",
            json={
                "name": "Mochi Cat",
                "role": "Curious Storyteller",
                "species_type": "animal",
                "style": "2d_cartoon",
                "visual_style": "2d_cartoon",
            },
        )
        assert char_resp.status_code == 201, char_resp.text
        char_id = char_resp.json()["id"]

        sb_resp = client.post(
            "/api/storyboards",
            json={
                "topic": "Tại sao uống đủ nước giúp tỉnh táo hơn",
                "video_style": "2d_cartoon",
                "character_id": char_id,
                "voice_profile_id": "offline_windows_sapi",
                "aspect_ratio": "9:16",
                "language": "vi",
                "provider": "mock",
            },
        )
        assert sb_resp.status_code == 201, sb_resp.text
        sb_id = sb_resp.json()["id"]

        # Rendering before human approval MUST be rejected
        unapproved_render = client.post(
            f"/api/storyboards/{sb_id}/render",
            json={"render_mode": "vector", "fps": 12},
        )
        assert unapproved_render.status_code == 422

        # Approve storyboard
        rev_sb = client.post(
            f"/api/storyboards/{sb_id}/review",
            json={"action": "approve", "reviewer": "QA Lead", "note": "Ready for render"},
        )
        assert rev_sb.status_code == 200
        assert rev_sb.json()["status"] == "approved"

        # Enqueue durable render job and run worker once synchronously
        enq = client.post(
            f"/api/storyboards/{sb_id}/render",
            json={
                "render_mode": "vector",
                "voice_profile_id": "offline_windows_sapi",
                "encoder": "libx264",
                "fps": 12,
            },
        )
        assert enq.status_code == 202, enq.text
        job_id = enq.json()["id"]

        processed = app.state.worker.run_once()
        assert processed is True

        job_detail = client.get(f"/api/renders/{job_id}").json()
        assert job_detail["status"] == "completed", job_detail
        assert job_detail["progress"] == 100
        assert job_detail["result"]["qa"]["passed"] is True
        assert job_detail["download_url"] == f"/api/renders/{job_id}/download"

        # Stream / download rendered MP4
        mp4_resp = client.get(job_detail["download_url"])
        assert mp4_resp.status_code == 200
        assert mp4_resp.headers["content-type"] == "video/mp4"
        assert len(mp4_resp.content) > 1024

        # --- C. Affiliate End-to-End (Mock -> Verified Fact -> Human Review) ---
        aff_resp = client.post(
            "/api/projects",
            json={
                "product_name": "Đèn bàn học chống cận KaaS Demo",
                "niche": "home_office",
                "language": "vi",
                "platforms": ["tiktok", "youtube_shorts"],
                "provider": "mock",
                "provided_facts": [
                    {
                        "field": "power",
                        "value": "12W LED",
                        "status": "verified",
                        "source_url": "https://example.com/lamp",
                    }
                ],
            },
        )
        assert aff_resp.status_code == 201, aff_resp.text
        pkg_id = aff_resp.json()["id"]

        rev_aff = client.post(
            f"/api/projects/{pkg_id}/review",
            json={"action": "approve", "reviewer": "QA Lead", "note": "Verified facts OK"},
        )
        assert rev_aff.status_code == 200
        assert rev_aff.json()["status"] == "approved"

        # --- D. Verify Usage Ledger & Review Audit Trail ---
        usage = client.get("/api/usage").json()
        assert usage["summary"]["total_requests"] >= 3
        assert usage["summary"]["total_video_seconds"] > 0

        reviews = client.get("/api/reviews").json()
        assert reviews["count"] == 2

        # --- E. Delete Project & Storyboard -> removed from Projects, Storyboards & Reviews ---
        del_sb = client.delete(f"/api/storyboards/{sb_id}")
        assert del_sb.status_code == 200
        assert del_sb.json()["deleted"] is True
        assert client.get(f"/api/storyboards/{sb_id}").status_code == 404
        assert client.delete(f"/api/storyboards/{sb_id}").status_code == 404

        del_pkg = client.delete(f"/api/projects/{pkg_id}")
        assert del_pkg.status_code == 200
        assert del_pkg.json()["deleted"] is True
        assert client.get(f"/api/projects/{pkg_id}").status_code == 404
        assert client.delete(f"/api/projects/{pkg_id}").status_code == 404

        assert client.get("/api/projects").json()["count"] == 0
        assert client.get("/api/storyboards").json()["count"] == 0
        assert client.get("/api/reviews").json()["count"] == 0


def test_dynamic_model_discovery_and_custom_models(tmp_path: Path):
    mem_store = MemoryCredentialStore({"gemini": "AIzaSyDiscoverModelsSecretKey9876"})

    def fake_models_get(url, headers, timeout):
        assert "/models" in url
        return HttpResult(
            200,
            json.dumps(
                {
                    "models": [
                        {"name": "models/gemini-3.5-flash", "displayName": "Gemini 3.5 Flash"},
                        {"name": "models/imagen-4.0-fast", "displayName": "Imagen 4 Fast"},
                        {"name": "models/veo-3.0-preview", "displayName": "Veo 3 Preview"},
                        {"name": "models/gemini-3.8-flash-tts", "displayName": "Gemini 3.8 TTS"},
                        {"name": "models/text-embedding-004", "displayName": "Embedding"},
                    ]
                }
            ),
        )

    settings = _make_settings(tmp_path)
    app = create_app(
        settings,
        credential_store=mem_store,
        gemini_get_transport=fake_models_get,
        start_worker=False,
    )
    with TestClient(app) as client:
        # 1. Add custom model manually
        add_resp = client.post(
            "/api/providers/gemini/models",
            json={
                "id": "gemini-my-custom-v1",
                "capability": "text",
                "select_immediately": True,
            },
        )
        assert add_resp.status_code == 201, add_resp.text
        body = add_resp.json()
        assert body["selected_models"]["text"] == "gemini-my-custom-v1"
        assert any(m["id"] == "gemini-my-custom-v1" for m in body["models"])

        # 2. Discover remote models from Gemini API
        disc_resp = client.post("/api/providers/gemini/discover-models")
        assert disc_resp.status_code == 200, disc_resp.text
        disc_data = disc_resp.json()
        assert disc_data["discovered_count"] == 4  # embedding filtered out
        models = disc_data["provider"]["models"]
        by_id = {m["id"]: m["capability"] for m in models}
        assert by_id["gemini-3.5-flash"] == "text"
        assert by_id["imagen-4.0-fast"] == "image"
        assert by_id["veo-3.0-preview"] == "video"
        assert by_id["gemini-my-custom-v1"] == "text"  # manual custom preserved

        # 3. Delete custom model
        del_resp = client.delete("/api/providers/gemini/models/gemini-my-custom-v1")
        assert del_resp.status_code == 200
        assert not any(m["id"] == "gemini-my-custom-v1" for m in del_resp.json()["models"])


def test_skills_crud_lifecycle_in_isolated_dir(tmp_path: Path):
    settings = _make_settings(tmp_path)
    skills_dir = tmp_path / "custom_skills"
    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        skills_dir=skills_dir,
        start_worker=False,
    )
    with TestClient(app) as client:
        # 1. Create a new skill
        create_resp = client.post(
            "/api/skills",
            json={
                "id": "viral_hook_vn",
                "name": "Vietnamese Viral Hook",
                "description": "Write punchy 3-second opening hooks in Vietnamese.",
                "supported_styles": ["stickman_explainer", "2d_cartoon"],
                "pipeline_stage": "storyboard",
                "enabled": True,
                "instructions": "Always start Scene 1 with a strong curiosity question.",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        assert (skills_dir / "viral_hook_vn" / "SKILL.md").is_file()

        # 2. Read detail
        detail = client.get("/api/skills/viral_hook_vn")
        assert detail.status_code == 200
        assert "curiosity question" in detail.json()["instructions"]

        # 3. Update & toggle disabled
        upd = client.put(
            "/api/skills/viral_hook_vn",
            json={
                "name": "Vietnamese Viral Hook v2",
                "version": "1.1.0",
                "description": "Updated hook rule.",
                "supported_styles": ["stickman_explainer"],
                "pipeline_stage": "storyboard",
                "enabled": False,
                "instructions": "Use contrast hooks under 12 words in Scene 1.",
            },
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["enabled"] is False
        assert "contrast hooks" in upd.json()["instructions"]

        # 4. Delete skill cleanly
        del_resp = client.delete("/api/skills/viral_hook_vn")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        assert client.get("/api/skills/viral_hook_vn").status_code == 404
        assert not (skills_dir / "viral_hook_vn" / "SKILL.md").exists()
