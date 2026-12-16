"""Tests for Commercial Credit Wallet, Pre-Render Enforcement, Auto-Refund,
Bulk Delete Operations, and Public Host Configuration.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from fastapi.testclient import TestClient

from kaytiee.api.app import create_app
from kaytiee.config.settings import AIProviderName, Settings
from kaytiee.core.credentials import MemoryCredentialStore


def _make_png(width: int = 32, height: int = 32) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = (b"\x00" + b"\x40\x70\xa0" * width) * height
    idat = zlib.compress(raw)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def _make_app_client(tmp_path: Path, *, allowed_hosts: str = "127.0.0.1,localhost,testserver"):
    cfg = Settings(
        home=tmp_path,
        ai_provider=AIProviderName.MOCK,
        database_url="",
        allowed_hosts=allowed_hosts,
    )
    app = create_app(settings=cfg, credential_store=MemoryCredentialStore({}), start_worker=False)
    return TestClient(app), app, cfg


def test_commercial_credit_wallet_enforcement_and_auto_refund(tmp_path: Path):
    client, app, _ = _make_app_client(tmp_path)

    # 1. Default wallet starts in byok_free with 100 initial credits
    w0 = client.get("/api/billing/credits").json()
    assert w0["mode"] == "byok_free"
    assert w0["balance"] == 100

    # 2. Switch to commercial credit_enforced mode with explicit rates
    cfg_res = client.put(
        "/api/billing/config",
        json={
            "mode": "credit_enforced",
            "rates": {
                "keyframe_motion_per_scene": 40,
                "omni_video_per_scene": 50,
                "tts_per_30s": 5,
            },
        },
    )
    assert cfg_res.status_code == 200
    assert cfg_res.json()["mode"] == "credit_enforced"

    # 3. Create & approve a 3-scene storyboard
    sb = client.post(
        "/api/storyboards",
        json={
            "topic": "Căn phòng bí ẩn lúc 3:17 sáng",
            "video_style": "2d_cartoon",
            "content_mode": "storytelling",
            "visual_style": "2d_cartoon",
            "character_id": "milo_cartoon",
            "target_duration_seconds": 15.0,
            "provider": "mock",
        },
    ).json()
    sb_id = sb["id"]
    n_scenes = len(sb["scenes"])
    client.post(f"/api/storyboards/{sb_id}/review", json={"action": "approve", "reviewer": "QA"})

    # 4. Estimate shows > 100 credits needed -> Render returns 402 Payment Required
    est = client.post(
        "/api/billing/estimate",
        json={
            "render_mode": "omni_video",
            "scenes_count": n_scenes,
            "duration_seconds": 15.0,
            "use_live_gemini": True,
        },
    ).json()
    assert est["estimated_credits"] == n_scenes * 50
    assert est["sufficient"] is False

    blocked = client.post(
        f"/api/storyboards/{sb_id}/render",
        json={"render_mode": "omni_video", "use_live_gemini": True},
    )
    assert blocked.status_code == 402
    assert "Không đủ credit" in blocked.json()["detail"]

    # 5. Top up +500 credits -> Render succeeds and reserves exact credits
    top = client.post("/api/billing/topup", json={"amount": 500, "note": "Gói Pro"}).json()
    assert top["balance"] == 600

    ok_ren = client.post(
        f"/api/storyboards/{sb_id}/render",
        json={"render_mode": "omni_video", "use_live_gemini": True},
    )
    assert ok_ren.status_code == 202, ok_ren.text
    job_id = ok_ren.json()["id"]
    charged = ok_ren.json()["credits_charged"]
    assert charged > 0
    assert ok_ren.json()["credit_balance"] == 600 - charged

    # 6. Execute worker -> fails because no Gemini API key (strict no-silent-fallback)
    # -> Worker MUST automatically refund 100% of reserved credits!
    processed = app.state.worker.run_once()
    assert processed is True
    job_after = client.get(f"/api/renders/{job_id}").json()
    assert job_after["status"] == "failed"
    assert f"+{charged} credit" in (job_after.get("error") or "")

    wallet_after = client.get("/api/billing/credits").json()
    assert wallet_after["balance"] == 600
    tx_types = [t["tx_type"] for t in wallet_after["transactions"]]
    assert "refund" in tx_types and "reserve" in tx_types and "topup" in tx_types

    # 7. Calling refund twice is idempotent (never double-refunds)
    assert app.state.store.refund_job_credits(job_id=job_id) == 0
    assert client.get("/api/billing/credits").json()["balance"] == 600


def test_bulk_delete_projects_renders_and_backgrounds(tmp_path: Path):
    client, app, cfg = _make_app_client(tmp_path)

    # Create 2 storyboards + 1 affiliate project
    for topic in ("Chuyện đêm 3:17", "Bí mật tầng hầm"):
        r = client.post(
            "/api/storyboards",
            json={
                "topic": topic,
                "video_style": "2d_cartoon",
                "content_mode": "storytelling",
                "character_id": "milo_cartoon",
                "target_duration_seconds": 15.0,
                "provider": "mock",
            },
        )
        assert r.status_code == 201

    aff = client.post(
        "/api/projects",
        json={
            "product_name": "Đèn bàn học chống cận",
            "niche": "home",
            "platforms": ["tiktok"],
            "provider": "mock",
        },
    )
    assert aff.status_code == 201

    # Bulk delete ALL projects
    bulk_p = client.delete("/api/projects/bulk?scope=all")
    assert bulk_p.status_code == 200
    assert bulk_p.json()["deleted_storyboards"] == 2
    assert bulk_p.json()["deleted_affiliate"] == 1
    assert client.get("/api/storyboards").json()["count"] == 0
    assert client.get("/api/projects").json()["count"] == 0

    # Create 1 completed render job (with fake MP4) and 1 running job
    done_mp4 = cfg.exports_dir / "done_test.mp4"
    done_mp4.write_bytes(b"fake-mp4-bytes")
    app.state.store.create_job("job_done_1", "p1", done_mp4)
    app.state.store.update_job("job_done_1", status="completed", stage="completed", progress=100)
    app.state.store.create_job("job_run_1", "p2", cfg.exports_dir / "run_test.mp4")
    app.state.store.update_job("job_run_1", status="running", stage="rendering", progress=50)

    # Bulk delete finished renders WITH delete_files=true -> deletes done job & MP4, spares running!
    bulk_r = client.delete("/api/renders/bulk?scope=all&delete_files=true")
    assert bulk_r.status_code == 200
    assert bulk_r.json()["deleted_count"] == 1
    assert bulk_r.json()["files_deleted"] == 1
    assert not done_mp4.exists()
    remaining_jobs = client.get("/api/renders").json()["items"]
    assert len(remaining_jobs) == 1
    assert remaining_jobs[0]["id"] == "job_run_1"

    # Upload 2 backgrounds then bulk delete all
    up = client.post(
        "/api/backgrounds/upload",
        files=[
            ("files", ("bg1.png", _make_png(32, 32), "image/png")),
            ("files", ("bg2.png", _make_png(32, 32), "image/png")),
        ],
    )
    assert up.status_code == 201
    assert client.get("/api/backgrounds").json()["count"] == 2
    bulk_bg = client.delete("/api/backgrounds")
    assert bulk_bg.status_code == 200
    assert bulk_bg.json()["deleted_count"] == 2
    assert client.get("/api/backgrounds").json()["count"] == 0


def test_allowed_hosts_supports_public_domain_while_blocking_unlisted_hosts(tmp_path: Path):
    client, _, _ = _make_app_client(
        tmp_path, allowed_hosts="127.0.0.1,localhost,studio.kaas.example"
    )
    ok_res = client.get("/api/health", headers={"host": "studio.kaas.example"})
    assert ok_res.status_code == 200

    blocked_res = client.get("/api/health", headers={"host": "evil.attacker.invalid"})
    assert blocked_res.status_code == 403


def test_configured_byok_key_defaults_to_gemini_and_affiliate_renders_video(tmp_path: Path):
    # 1. With a Gemini BYOK key stored, /api/health reports provider='gemini' (not mock)
    cfg = Settings(home=tmp_path, ai_provider=AIProviderName.MOCK, database_url="")
    app = create_app(
        settings=cfg,
        credential_store=MemoryCredentialStore({"gemini": "test-byok-key-999"}),
        start_worker=False,
    )
    client = TestClient(app)
    health = client.get("/api/health").json()
    assert health["provider"] == "gemini"
    assert health["gemini_configured"] is True

    # 2. Affiliate ContentPackage -> 1-click render-video creates Storyboard & queues render job
    aff = client.post(
        "/api/projects",
        json={
            "product_name": "Bàn phím cơ Keychron K2",
            "niche": "technology",
            "platforms": ["tiktok"],
            "provider": "mock",
        },
    )
    assert aff.status_code == 201, aff.text
    pkg_id = aff.json()["id"]

    ren = client.post(
        f"/api/projects/{pkg_id}/render-video",
        json={
            "render_mode": "vector",
            "use_live_gemini": False,
            "approve_now": True,
        },
    )
    assert ren.status_code == 202, ren.text
    data = ren.json()
    assert data["status"] == "queued"
    assert data["storyboard_id"]
    assert client.get(f"/api/storyboards/{data['storyboard_id']}").status_code == 200
