"""Unit & integration tests for Stage 1 + Stage 2 Studio Media Pipeline."""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path

import pytest
from pydantic import SecretStr

from kaytiee.config.settings import Settings
from kaytiee.core.errors import AIAuthError, AIRateLimitError, InvalidTransitionError
from kaytiee.models.review import ReviewStatus
from kaytiee.modules.animation import CharacterLibrary, generate_storyboard
from kaytiee.modules.animation.schemas import CameraMove, RenderMode
from kaytiee.modules.content.schemas import ContentLanguage
from kaytiee.modules.video.assembler import (
    _format_hook_banner_lines,
    assemble_studio_video,
    build_studio_assembly_command,
    resolve_scene_background_or_keyframe,
    select_local_background,
)
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.providers.ai.gemini import HttpResult
from kaytiee.providers.ai.mock import MockAIProvider
from kaytiee.providers.media import (
    GeminiImageProvider,
    GeminiOmniVideoProvider,
    ImageGenerationRequest,
    MockImageProvider,
    VideoClipRequest,
    build_motion_zoompan_filter,
)
from kaytiee.skills import VideoStyle


def test_mock_image_provider_writes_valid_png(tmp_path: Path):
    provider = MockImageProvider()
    out = tmp_path / "keyframe.png"
    res = provider.generate_image(
        ImageGenerationRequest(prompt="Expressive 2D stickman in cozy studio", aspect_ratio="9:16"),
        out,
    )
    assert res.image_path == out
    assert out.is_file()
    raw = out.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    assert res.width == 540
    assert res.height == 960


def test_gemini_image_provider_payload_and_character_reference(tmp_path: Path):
    ref_img = tmp_path / "char_ref.png"
    MockImageProvider().generate_image(
        ImageGenerationRequest(prompt="ref", aspect_ratio="1:1"), ref_img
    )
    captured: dict[str, object] = {}
    fake_png = ref_img.read_bytes()

    def fake_transport(
        url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResult:
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = json.loads(body.decode("utf-8"))
        captured["timeout"] = timeout
        resp_body = {
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "image",
                            "mime_type": "image/png",
                            "data": base64.b64encode(fake_png).decode("ascii"),
                        }
                    ],
                }
            ]
        }
        return HttpResult(status_code=200, body=json.dumps(resp_body))

    provider = GeminiImageProvider(
        api_key=SecretStr("secret-test-key-12345"),
        model="gemini-nano-banana-2.1",
        transport=fake_transport,
    )
    out = tmp_path / "scene_01.png"
    res = provider.generate_image(
        ImageGenerationRequest(
            prompt="Character surprised in dimly lit bedroom",
            aspect_ratio="9:16",
            reference_image_paths=[ref_img],
        ),
        out,
    )
    assert res.image_path == out
    assert out.read_bytes() == fake_png
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/interactions"
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["x-goog-api-key"] == "secret-test-key-12345"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == "gemini-nano-banana-2.1"
    assert payload["response_modalities"] == ["image"]
    assert payload["response_format"] == {"type": "image", "aspect_ratio": "9:16"}
    assert "max_output_tokens" not in payload
    assert payload["input"][0]["type"] == "image"
    assert payload["input"][1]["type"] == "text"


def test_gemini_image_provider_redacts_secret_on_auth_error(tmp_path: Path):
    def fake_transport(
        url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResult:
        return HttpResult(
            status_code=403,
            body='{"error": {"message": "Invalid key secret-leak-99999"}}',
        )

    provider = GeminiImageProvider(
        api_key=SecretStr("secret-leak-99999"),
        transport=fake_transport,
    )
    with pytest.raises(AIAuthError) as exc_info:
        provider.generate_image(
            ImageGenerationRequest(prompt="test", aspect_ratio="9:16"),
            tmp_path / "fail.png",
        )
    assert "secret-leak-99999" not in str(exc_info.value)


def test_gemini_omni_video_provider_first_frame_and_uri_download(tmp_path: Path):
    first_frame = tmp_path / "first.png"
    char_ref = tmp_path / "char_ref.png"
    MockImageProvider().generate_image(ImageGenerationRequest(prompt="f1"), first_frame)
    MockImageProvider().generate_image(ImageGenerationRequest(prompt="ref"), char_ref)

    captured: dict[str, object] = {}
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42fakevideo"

    def fake_transport(
        url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResult:
        captured["payload"] = json.loads(body.decode("utf-8"))
        resp = {
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "video",
                            "uri": "https://generativelanguage.googleapis.com/v1/files/abc123",
                        }
                    ],
                }
            ]
        }
        return HttpResult(status_code=200, body=json.dumps(resp))

    def fake_download(url: str, headers: dict[str, str], timeout: float) -> bytes:
        captured["download_url"] = url
        captured["download_headers"] = headers
        return fake_mp4

    provider = GeminiOmniVideoProvider(
        api_key=SecretStr("omni-key-777"),
        model="gemini-omni-1.2-flash",
        transport=fake_transport,
        downloader=fake_download,
    )
    out_mp4 = tmp_path / "clip_01.mp4"
    res = provider.generate_clip(
        VideoClipRequest(
            prompt="Stickman reacts in shock while holding a glowing coffee mug",
            first_frame_path=first_frame,
            reference_image_paths=[char_ref],
            duration_seconds=5.4,
            aspect_ratio="9:16",
            resolution="720p",
        ),
        out_mp4,
    )
    assert res.clip_path == out_mp4
    assert out_mp4.read_bytes() == fake_mp4
    assert res.duration_seconds == 5.0
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == "gemini-omni-1.2-flash"
    assert payload["response_format"] == {
        "type": "video",
        "delivery": "uri",
        "aspect_ratio": "9:16",
        "resolution": "720p",
        "duration": "5s",
    }
    # first_frame + char_ref + text prompt
    assert len(payload["input"]) == 3
    assert "starting frame" in payload["input"][2]["text"].lower()
    assert captured["download_headers"] == {"x-goog-api-key": "omni-key-777"}


@pytest.mark.parametrize("cam", list(CameraMove))
def test_motion_zoompan_filter_supports_all_cameras(cam: CameraMove):
    vf = build_motion_zoompan_filter(
        width=1080, height=1920, fps=24, duration_seconds=3.0, camera=cam
    )
    assert "zoompan=" in vf
    assert "s=1080x1920:fps=24" in vf
    assert "format=yuv420p" in vf


def test_studio_assembly_command_includes_hook_banner_and_subtitles(tmp_path: Path):
    clips = [tmp_path / "c1.mp4", tmp_path / "c2.mp4"]
    banner = tmp_path / "hook.txt"
    sub = tmp_path / "sub.srt"
    audio = tmp_path / "voice.wav"
    out = tmp_path / "out.mp4"
    cmd = build_studio_assembly_command(
        ffmpeg_path="ffmpeg",
        clip_paths=clips,
        audio_path=audio,
        bgm_path=None,
        subtitle_path=sub,
        hook_banner_file=banner,
        output=OutputConfig(width=1080, height=1920, fps=24),
        encoder="libx264",
        target_output_path=out,
    )
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "concat=n=2:v=1:a=0[vcat]" in fc
    assert "drawtext=" in fc and "textfile=" in fc
    assert "subtitles=filename=" in fc
    assert "loudnorm" in fc
    assert _format_hook_banner_lines("3 parachutes. 4 people.") == "3 PARACHUTES. 4\nPEOPLE."


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe required for Studio assembly integration test",
)
def test_assemble_studio_video_keyframe_motion_end_to_end(tmp_path: Path):
    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    settings.ensure_directories()
    char = CharacterLibrary(settings.storage_root).get("kay_explainer")
    assert char is not None

    sb = generate_storyboard(
        topic="Quy tac 2 phut giup het tri hoan",
        video_style=VideoStyle.STICKMAN_STORYTELLING,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
    )
    sb = sb.model_copy(
        update={
            "hook_banner": "QUY TAC 2 PHUT!",
            "scenes": [
                sb.scenes[0].model_copy(update={"duration_seconds": 2.0}),
                sb.scenes[1].model_copy(update={"duration_seconds": 2.0}),
            ],
        }
    )

    out_mp4 = settings.exports_dir / "studio_e2e_test.mp4"
    with pytest.raises(InvalidTransitionError, match="Human approval is required"):
        assemble_studio_video(sb, char, settings, output_path=out_mp4, require_approved=True)

    sb.apply_human_review(target=ReviewStatus.APPROVED, reviewer_name="owner", note="Approved")
    res = assemble_studio_video(
        sb,
        char,
        settings,
        output_path=out_mp4,
        render_mode=RenderMode.KEYFRAME_MOTION,
        output_config=OutputConfig(width=1080, height=1920, fps=24),
        require_approved=True,
    )
    assert res.output_path.is_file()
    assert res.character_reference_path is not None and res.character_reference_path.is_file()
    assert len(res.keyframe_paths) == 2
    assert len(res.clip_paths) == 2
    assert res.qa.passed is True
    assert res.qa.probe.width == 1080
    assert res.qa.probe.height == 1920


def test_settings_creates_backgrounds_dir_and_local_selector(tmp_path: Path):
    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    settings.ensure_directories()
    bg_dir = settings.backgrounds_dir
    assert bg_dir == (tmp_path / "storage" / "assets" / "backgrounds").resolve()
    assert bg_dir.is_dir()

    # Empty folder returns None
    assert select_local_background(bg_dir, "dimly lit bedroom", scene_index=1) is None

    # Populate with two local backgrounds
    office = bg_dir / "modern_office_desk.png"
    bedroom = bg_dir / "cozy_bedroom_night.jpg"
    office.write_bytes(b"fake-png")
    bedroom.write_bytes(b"fake-jpg")

    # Keyword match picks bedroom
    assert select_local_background(bg_dir, "Character in a dimly lit bedroom", scene_index=1) == (
        bedroom
    )
    # Deterministic round-robin when no keyword matches (sorted: bedroom=0, office=1)
    assert select_local_background(bg_dir, "outer space rocket", scene_index=1) == bedroom
    assert select_local_background(bg_dir, "outer space rocket", scene_index=2) == office
    assert select_local_background(bg_dir, "outer space rocket", scene_index=3) == bedroom


def test_gemini_image_429_strict_and_graceful_fallback(tmp_path: Path):
    def transport_429(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        return HttpResult(
            status_code=429,
            body='{"error": {"message": "Quota exceeded: limit: 0 requests per day"}}',
        )

    provider = GeminiImageProvider(
        api_key=SecretStr("free-tier-key-12345"),
        transport=transport_429,
    )
    req = ImageGenerationRequest(prompt="Cozy bedroom scene at midnight", aspect_ratio="9:16")

    # Direct provider call remains strict
    with pytest.raises(AIRateLimitError):
        provider.generate_image(req, tmp_path / "strict.png")

    bg_dir = tmp_path / "storage" / "assets" / "backgrounds"
    bg_dir.mkdir(parents=True)

    # (b) Empty backgrounds dir -> falls back cleanly to None (rasterizer BackgroundTheme)
    resolved_empty, used_fb_empty = resolve_scene_background_or_keyframe(
        image_provider=provider,
        request=req,
        target_path=tmp_path / "scene_01.png",
        backgrounds_dir=bg_dir,
        scene_index=1,
    )
    assert used_fb_empty is True
    assert resolved_empty is None

    # (a) Local background present -> falls back to matching local file
    cached_bg = bg_dir / "bedroom_midnight.png"
    MockImageProvider().generate_image(ImageGenerationRequest(prompt="cached"), cached_bg)
    resolved_cached, used_fb_cached = resolve_scene_background_or_keyframe(
        image_provider=provider,
        request=req,
        target_path=tmp_path / "scene_02.png",
        backgrounds_dir=bg_dir,
        scene_index=2,
    )
    assert used_fb_cached is True
    assert resolved_cached == cached_bg


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe required for 429 fallback E2E render test",
)
def test_assemble_studio_video_survives_gemini_429_without_crashing(tmp_path: Path):
    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    settings.ensure_directories()
    char = CharacterLibrary(settings.storage_root).get("kay_explainer")
    assert char is not None

    sb = generate_storyboard(
        topic="Quy tac 2 phut giup het tri hoan",
        video_style=VideoStyle.STICKMAN_STORYTELLING,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
    )
    sb = sb.model_copy(
        update={
            "scenes": [
                sb.scenes[0].model_copy(update={"duration_seconds": 2.0}),
                sb.scenes[1].model_copy(update={"duration_seconds": 2.0}),
            ]
        }
    )
    sb.apply_human_review(target=ReviewStatus.APPROVED, reviewer_name="owner", note="Approved")

    def transport_429(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        return HttpResult(
            status_code=429,
            body='{"error": {"message": "Quota exceeded: limit: 0 requests per day"}}',
        )

    failing_img_provider = GeminiImageProvider(
        api_key=SecretStr("free-tier-key-12345"),
        transport=transport_429,
    )
    out_mp4 = settings.exports_dir / "fallback_429_test.mp4"
    res = assemble_studio_video(
        sb,
        char,
        settings,
        output_path=out_mp4,
        render_mode=RenderMode.KEYFRAME_MOTION,
        image_provider=failing_img_provider,
        output_config=OutputConfig(width=1080, height=1920, fps=24),
        require_approved=True,
    )
    assert res.output_path.is_file()
    assert res.image_fallback_scenes == 2
    assert res.character_reference_path is None
    assert res.qa.passed is True
    assert res.qa.probe.width == 1080
    assert res.qa.probe.height == 1920


def test_api_backgrounds_endpoint_and_studio_render_mode(tmp_path: Path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from kaytiee.api.app import create_app

    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    settings.ensure_directories()
    (settings.backgrounds_dir / "studio_office.png").write_bytes(b"png")

    with TestClient(create_app(settings)) as client:
        bg_resp = client.get("/api/backgrounds")
        assert bg_resp.status_code == 200
        bg_data = bg_resp.json()
        assert bg_data["count"] == 1
        assert bg_data["items"] == ["studio_office.png"]

        sb_resp = client.post(
            "/api/storyboards",
            json={
                "topic": "Quy tac 2 phut",
                "video_style": "stickman_storytelling",
                "character_id": "kay_explainer",
                "provider": "mock",
            },
        )
        assert sb_resp.status_code == 201
        sb_id = sb_resp.json()["id"]

        rev = client.post(
            f"/api/storyboards/{sb_id}/review",
            json={"action": "approve", "reviewer": "owner", "note": "OK"},
        )
        assert rev.status_code == 200

        upd = client.put(
            f"/api/storyboards/{sb_id}",
            json={"hook_banner": "QUY TAC 2 PHUT!"},
        )
        assert upd.status_code == 200
        assert upd.json()["hook_banner"] == "QUY TAC 2 PHUT!"
