"""Unit, integration & E2E tests for Duration Control, Reference Video Studio & Dark UI."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaytiee.api.app import create_app  # noqa: E402
from kaytiee.config.settings import Settings  # noqa: E402
from kaytiee.core.credentials import MemoryCredentialStore  # noqa: E402
from kaytiee.modules.animation.duration import (  # noqa: E402
    allocate_scene_durations,
    evaluate_duration_accuracy,
    plan_duration,
)


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        home=tmp_path,
        storage_dir=tmp_path / "storage",
        log_to_file=False,
    )


def _generate_synthetic_test_mp4(out_path: Path, duration_s: float = 4.0) -> Path:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=360x640:rate=24:duration={duration_s}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return out_path


def test_duration_planner_scales_with_target_and_language():
    p15 = plan_duration(15, language="vi")
    p60 = plan_duration(60, language="vi")
    p300 = plan_duration(300, language="vi")
    p60_en = plan_duration(60, language="en")

    assert p15.format_category == "short_form"
    assert p60.format_category == "short_form"
    assert p300.format_category == "long_form"
    assert p15.recommended_scenes < p60.recommended_scenes < p300.recommended_scenes
    assert p15.target_words < p60.target_words < p300.target_words
    assert p60.words_per_second != p60_en.words_per_second
    assert p60.tolerance_seconds == 2.0
    assert p300.tolerance_seconds == 15.0


def test_allocate_scene_durations_eliminates_clamping_drift():
    # Even with wildly unequal raw weights, total must match target exactly within bounds.
    allocated = allocate_scene_durations(
        [1.0, 2.0, 30.0, 4.0, 3.0], 30.0, min_scene=1.5, max_scene=15.0
    )
    assert len(allocated) == 5
    assert all(1.5 <= d <= 15.0 for d in allocated)
    assert abs(sum(allocated) - 30.0) <= 0.05

    eval_ok = evaluate_duration_accuracy(actual_duration_seconds=30.4, target_duration_seconds=30.0)
    assert eval_ok["within_tolerance"] is True
    assert eval_ok["duration_delta_seconds"] == 0.4

    eval_miss = evaluate_duration_accuracy(
        actual_duration_seconds=22.0, target_duration_seconds=30.0
    )
    assert eval_miss["within_tolerance"] is False
    assert eval_miss["duration_delta_seconds"] == -8.0


def test_dark_first_ui_contract_and_duration_api(tmp_path: Path):
    app = create_app(
        _make_settings(tmp_path), credential_store=MemoryCredentialStore(), start_worker=False
    )
    with TestClient(app) as client:
        html = client.get("/").text
        for nav in (
            "#home",
            "#create",
            "#projects",
            "#references",
            "#assets",
            "#review",
            "#settings",
        ):
            assert nav in html
        assert "storyDurationInput" in html
        assert "refUploadZone" in html

        css = client.get("/static/style.css").text
        assert "--bg: #090a0d;" in css

        plan_resp = client.get("/api/duration/plan?seconds=60&language=vi")
        assert plan_resp.status_code == 200
        plan = plan_resp.json()
        assert plan["target_duration_seconds"] == 60.0
        assert plan["recommended_scenes"] >= 8
        assert 60 in plan["presets_seconds"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")
def test_e2e_offline_duration_controlled_30s_production(tmp_path: Path):
    settings = _make_settings(tmp_path)
    app = create_app(settings, credential_store=MemoryCredentialStore(), start_worker=False)
    with TestClient(app) as client:
        # 1. Generate 30s storyboard (Mock) -> verify scenes scale above fixed 4 scenes
        sb_resp = client.post(
            "/api/storyboards",
            json={
                "topic": "Tại sao tập trung sâu 25 phút hiệu quả hơn đa nhiệm",
                "video_style": "stickman_explainer",
                "character_id": "kay_explainer",
                "voice_profile_id": "offline_windows_sapi",
                "target_duration_seconds": 30.0,
                "aspect_ratio": "9:16",
                "language": "vi",
                "provider": "mock",
            },
        )
        assert sb_resp.status_code == 201, sb_resp.text
        sb = sb_resp.json()
        assert sb["target_duration_seconds"] == 30.0
        assert len(sb["scenes"]) >= 5
        assert abs(sum(s["duration_seconds"] for s in sb["scenes"]) - 30.0) <= 0.1

        # 2. Approve and enqueue render
        rev = client.post(
            f"/api/storyboards/{sb['id']}/review",
            json={"action": "approve", "reviewer": "QA", "note": "30s duration check"},
        )
        assert rev.status_code == 200

        enq = client.post(
            f"/api/storyboards/{sb['id']}/render",
            json={
                "render_mode": "vector",
                "voice_profile_id": "offline_windows_sapi",
                "encoder": "libx264",
                "fps": 12,
            },
        )
        assert enq.status_code == 202
        job_id = enq.json()["id"]

        assert app.state.worker.run_once() is True
        job = client.get(f"/api/renders/{job_id}").json()
        assert job["status"] == "completed", job
        res = job["result"]
        assert res["production_profile"] == "offline_preview"
        assert res["target_duration_seconds"] == 30.0
        assert res["duration_within_tolerance"] is True
        assert abs(res["actual_duration_seconds"] - 30.0) <= 2.0
        assert res["qa"]["passed"] is True

        mp4 = client.get(job["download_url"])
        assert mp4.status_code == 200
        assert mp4.headers["content-type"] == "video/mp4"
        assert len(mp4.content) > 2048


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")
def test_e2e_reference_video_upload_analyze_persist_and_reuse(tmp_path: Path):
    settings = _make_settings(tmp_path)
    sample_mp4 = _generate_synthetic_test_mp4(tmp_path / "authorized_ref.mp4", duration_s=4.0)

    app1 = create_app(settings, credential_store=MemoryCredentialStore(), start_worker=False)
    with TestClient(app1) as client:
        # 1. Corrupt non-video payload disguised as .mp4 must be rejected by ffprobe
        bad = client.post(
            "/api/references/upload",
            headers={"X-Filename": "fake.mp4", "Content-Type": "application/octet-stream"},
            content=b"not a real video file at all",
        )
        assert bad.status_code == 422

        # 2. Valid MP4 upload -> real ffprobe metadata
        up = client.post(
            "/api/references/upload",
            headers={
                "X-Filename": "authorized_ref.mp4",
                "Content-Type": "application/octet-stream",
            },
            content=sample_mp4.read_bytes(),
        )
        assert up.status_code == 201, up.text
        ref = up.json()
        ref_id = ref["id"]
        assert ref["metadata"]["width"] == 360
        assert ref["metadata"]["height"] == 640
        assert ref["metadata"]["aspect_ratio"] == "9:16"
        assert ref["metadata"]["has_audio"] is True

        # 3. Analyze -> frames + 3x2 contact sheet + reusable Style Profile
        an = client.post(
            f"/api/references/{ref_id}/analyze",
            json={"profile_name": "Neon Dark Storytelling"},
        )
        assert an.status_code == 200, an.text
        data = an.json()
        assert data["reference"]["analysis_status"] == "analyzed"
        assert len(data["reference"]["frames"]) == 6
        assert data["reference"]["contact_sheet_url"] == f"/api/references/{ref_id}/contact-sheet"
        profile_id = data["style_profile"]["id"]
        assert data["style_profile"]["name"] == "Neon Dark Storytelling"
        assert data["style_profile"]["analysis_mode"] == "offline_technical"

        # 4. Serve contact sheet & thumbnail images
        sheet = client.get(data["reference"]["contact_sheet_url"])
        assert sheet.status_code == 200
        assert sheet.headers["content-type"] == "image/jpeg"
        assert len(sheet.content) > 512

        thumb = client.get(data["reference"]["thumbnail_url"])
        assert thumb.status_code == 200

    # 5. Restart app -> verify Style Profile persists and can be reused in a new Storyboard!
    app2 = create_app(settings, credential_store=MemoryCredentialStore(), start_worker=False)
    with TestClient(app2) as client:
        profiles = client.get("/api/style-profiles").json()
        assert profiles["count"] == 1
        assert profiles["items"][0]["id"] == profile_id

        # Update & duplicate profile
        upd = client.put(
            f"/api/style-profiles/{profile_id}",
            json={"name": "Neon Dark v2"},
        )
        assert upd.status_code == 200
        assert upd.json()["version"] == 2

        dup = client.post(f"/api/style-profiles/{profile_id}/duplicate")
        assert dup.status_code == 201
        dup_id = dup.json()["id"]

        # Reuse profile when generating a new Storyboard
        sb = client.post(
            "/api/storyboards",
            json={
                "topic": "Bí ẩn ngọn hải đăng cũ",
                "video_style": "stickman_storytelling",
                "character_id": "kay_explainer",
                "target_duration_seconds": 20.0,
                "style_profile_id": profile_id,
                "provider": "mock",
            },
        )
        assert sb.status_code == 201, sb.text
        assert sb.json()["style_profile_id"] == profile_id
        assert sb.json()["style_profile_name"] == "Neon Dark v2"

        # Clean delete duplicate & reference
        assert client.delete(f"/api/style-profiles/{dup_id}").status_code == 200
        assert client.delete(f"/api/references/{ref_id}").status_code == 200
