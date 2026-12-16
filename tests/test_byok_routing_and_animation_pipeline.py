"""Verification tests for BYOK Model Routing (Text, Image, Video, TTS) and
AI Story Animation Pipeline transparency (no silent fallback, step-by-step logs,
manual environment background upload & composition).
"""

from __future__ import annotations

import base64
import io
import json
import struct
import wave
import zlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from kaytiee.api.app import create_app
from kaytiee.config.settings import AIProviderName, Settings
from kaytiee.core.credentials import MemoryCredentialStore
from kaytiee.core.errors import AIAuthError, AIResponseError
from kaytiee.modules.animation.character_library import CharacterLibrary
from kaytiee.modules.animation.schemas import ContentMode, RenderMode, VisualStylePreset
from kaytiee.modules.animation.storyboard_service import generate_storyboard
from kaytiee.modules.content.schemas import ContentLanguage
from kaytiee.modules.video.assembler import assemble_studio_video
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.providers.ai.gemini import HttpResult
from kaytiee.providers.ai.mock import MockAIProvider
from kaytiee.providers.media.image import (
    GeminiImageProvider,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageProvider,
)
from kaytiee.providers.media.video import (
    GeminiOmniVideoProvider,
    VideoClipRequest,
    VideoClipResult,
    VideoProvider,
)
from kaytiee.skills.schemas import VideoStyle


def _make_png(width: int = 32, height: int = 32) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = (b"\x00" + b"\x30\x60\x90" * width) * height
    idat = zlib.compress(raw)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def _make_pcm_wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x00" * 6000)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _make_settings(tmp_path: Path, *, api_key: str | None = "test-byok-key-123456") -> Settings:
    return Settings(
        home=tmp_path,
        ai_provider=AIProviderName.GEMINI if api_key else AIProviderName.MOCK,
        gemini_api_key=SecretStr(api_key) if api_key else None,
        database_url="",
    )


# ==================== 1. TEXT Model Routing & Persistence Across Restart ====================


def test_byok_text_model_selection_persists_and_sends_exact_model_id(tmp_path: Path):
    captured_requests: list[tuple[str, dict[str, Any]]] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        parsed = json.loads(body.decode("utf-8"))
        captured_requests.append((url, parsed))
        sb_json = {
            "title": "Test Story",
            "hook_summary": "A mysterious hallway at 3:17 AM.",
            "scenes": [
                {
                    "scene_index": 1,
                    "duration_seconds": 5.0,
                    "story_beat": "hook",
                    "scene_goal": "Open mystery",
                    "narration": "Đúng 3:17 sáng, cánh cửa lạ xuất hiện cuối hành lang.",
                    "on_screen_text": "3:17 sáng",
                    "character_action": "Dừng bước nhìn chằm chằm vào cánh cửa.",
                    "pose": "think",
                    "expression": "surprised",
                    "camera": "zoom_in",
                },
                {
                    "scene_index": 2,
                    "duration_seconds": 5.0,
                    "story_beat": "escalation",
                    "scene_goal": "Approach door",
                    "narration": "Bàn tay chạm vào tay nắm lạnh buốt giữa ánh đèn chớp tắt.",
                    "on_screen_text": "Chạm tay nắm cửa",
                    "character_action": "Bước tới gần và mở cửa.",
                    "pose": "walk_a",
                    "expression": "thinking",
                    "camera": "pan_right",
                },
                {
                    "scene_index": 3,
                    "duration_seconds": 5.0,
                    "story_beat": "resolution",
                    "scene_goal": "Twist",
                    "narration": "Bên trong là chính căn phòng của cô cùng mảnh giấy ghi ngày mai.",
                    "on_screen_text": "Mảnh giấy ngày mai",
                    "character_action": "Lùi lại bàng hoàng.",
                    "pose": "point_right",
                    "expression": "surprised",
                    "camera": "zoom_out",
                },
            ],
        }
        text_json = json.dumps(sb_json, ensure_ascii=False)
        resp = {
            "id": "inter_test_1",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": text_json}]}],
            "candidates": [{"content": {"parts": [{"text": text_json}]}}],
            "usage": {"total_input_tokens": 100, "total_output_tokens": 200, "total_tokens": 300},
        }
        return HttpResult(status_code=200, body=json.dumps(resp))

    creds = MemoryCredentialStore({"gemini": "test-byok-key-123456"})
    cfg = _make_settings(tmp_path)
    app1 = create_app(
        settings=cfg, credential_store=creds, gemini_transport=fake_post, start_worker=False
    )
    c1 = TestClient(app1)

    # Change TEXT model in BYOK Settings
    put_res = c1.put(
        "/api/providers/gemini/config",
        json={"selected_models": {"text": "gemini-2.5-pro"}},
    )
    assert put_res.status_code == 200
    assert put_res.json()["selected_models"]["text"] == "gemini-2.5-pro"

    # Simulate full app restart with a brand new create_app() instance on the same SQLite storage
    app2 = create_app(
        settings=cfg, credential_store=creds, gemini_transport=fake_post, start_worker=False
    )
    c2 = TestClient(app2)

    sb_res = c2.post(
        "/api/storyboards",
        json={
            "topic": "Căn phòng bí ẩn lúc 3:17 sáng",
            "video_style": "2d_cartoon",
            "content_mode": "storytelling",
            "visual_style": "2d_cartoon",
            "character_id": "milo_cartoon",
            "target_duration_seconds": 15.0,
            "provider": "gemini",
        },
    )
    assert sb_res.status_code == 201, sb_res.text
    assert sb_res.json()["model"] == "gemini-2.5-pro"
    assert len(captured_requests) == 1
    url, body = captured_requests[0]
    assert "gemini-2.5-pro" in (body.get("model") or url)


# ==================== 2. IMAGE Model Routing (Interactions + generateContent) ====================


def test_byok_image_model_routes_interactions_and_generate_content(tmp_path: Path):
    png_b64 = base64.b64encode(_make_png(32, 32)).decode("ascii")
    seen_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_transport(
        url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResult:
        payload = json.loads(body.decode("utf-8"))
        seen_calls.append((url, payload))
        if url.endswith("/interactions"):
            return HttpResult(
                status_code=200,
                body=json.dumps(
                    {"outputs": [{"type": "image", "mime_type": "image/png", "data": png_b64}]}
                ),
            )
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"inlineData": {"mimeType": "image/png", "data": png_b64}}
                                ]
                            }
                        }
                    ]
                }
            ),
        )

    # A) Custom Interactions image model
    prov_nb = GeminiImageProvider(
        api_key=SecretStr("key-img-123"),
        model="gemini-nano-banana-3",
        transport=fake_transport,
    )
    res1 = prov_nb.generate_image(
        ImageGenerationRequest(prompt="2D hero in corridor", aspect_ratio="9:16"),
        tmp_path / "img1.png",
    )
    assert res1.model == "gemini-nano-banana-3"
    assert seen_calls[0][0].endswith("/interactions")
    assert seen_calls[0][1]["model"] == "gemini-nano-banana-3"

    # B) Standard Google AI Studio generateContent image model
    prov_gc = GeminiImageProvider(
        api_key=SecretStr("key-img-123"),
        model="gemini-2.5-flash-image",
        transport=fake_transport,
    )
    res2 = prov_gc.generate_image(
        ImageGenerationRequest(prompt="2D hero in corridor", aspect_ratio="9:16"),
        tmp_path / "img2.png",
    )
    assert res2.model == "gemini-2.5-flash-image"
    assert "/models/gemini-2.5-flash-image:generateContent" in seen_calls[1][0]
    assert seen_calls[1][1]["generationConfig"]["responseModalities"] == ["IMAGE"]


# ==================== 3. VIDEO Model Routing ====================


def test_byok_video_model_sends_selected_model_id(tmp_path: Path):
    seen_payloads: list[dict[str, Any]] = []

    def fake_transport(
        url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResult:
        seen_payloads.append(json.loads(body.decode("utf-8")))
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "outputs": [
                        {
                            "type": "video",
                            "data": base64.b64encode(b"\x00\x00\x00\x18ftypmp42").decode("ascii"),
                        }
                    ]
                }
            ),
        )

    prov = GeminiOmniVideoProvider(
        api_key=SecretStr("key-vid-123"),
        model="gemini-omni-custom-v2",
        transport=fake_transport,
    )
    res = prov.generate_clip(
        VideoClipRequest(prompt="Animate character walking", duration_seconds=4.0),
        tmp_path / "clip.mp4",
    )
    assert res.model == "gemini-omni-custom-v2"
    assert seen_payloads[0]["model"] == "gemini-omni-custom-v2"


# ==================== 4. TTS Model Routing (BYOK overrides Profile) ====================


def test_byok_tts_model_overrides_profile_default_in_api_request(tmp_path: Path):
    seen_models: list[str] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        payload = json.loads(body.decode("utf-8"))
        seen_models.append(str(payload.get("model", "")))
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "audio",
                                    "mime_type": "audio/wav",
                                    "data": _make_pcm_wav_b64(),
                                }
                            ],
                        }
                    ]
                }
            ),
        )

    creds = MemoryCredentialStore({"gemini": "test-byok-key-123456"})
    cfg = _make_settings(tmp_path)
    app = create_app(
        settings=cfg, credential_store=creds, gemini_transport=fake_post, start_worker=False
    )
    client = TestClient(app)

    # Select custom Interactions TTS model in BYOK Settings
    put_res = client.put(
        "/api/providers/gemini/config",
        json={"selected_models": {"tts": "gemini-3.8-pro-tts"}},
    )
    assert put_res.status_code == 200

    # Preview a built-in voice profile whose default model is gemini-3.8-flash-tts
    prev_res = client.post(
        "/api/voices/preview",
        json={"voice_profile_id": "vi_energetic_kore", "text": "Xin chào từ KaaS!"},
    )
    assert prev_res.status_code == 200, prev_res.text
    assert prev_res.headers.get("X-Kaytiee-Voice-Model") == "gemini-3.8-pro-tts"
    assert seen_models == ["gemini-3.8-pro-tts"]


# ==================== 5. Per-Capability Connection Test ====================


def test_byok_connection_test_checks_all_four_selected_models_truthfully(tmp_path: Path):
    checked_urls: list[str] = []

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResult:
        checked_urls.append(url)
        if "gemini-omni-missing" in url:
            return HttpResult(
                status_code=404,
                body=json.dumps({"error": {"message": "Model not found"}}),
            )
        return HttpResult(
            status_code=200,
            body=json.dumps({"displayName": "Verified Model", "inputTokenLimit": 1048576}),
        )

    creds = MemoryCredentialStore({"gemini": "test-byok-key-123456"})
    cfg = _make_settings(tmp_path)
    app = create_app(
        settings=cfg,
        credential_store=creds,
        gemini_get_transport=fake_get,
        start_worker=False,
    )
    client = TestClient(app)
    client.put(
        "/api/providers/gemini/config",
        json={
            "selected_models": {
                "text": "gemini-2.5-flash",
                "image": "gemini-2.5-flash-image",
                "video": "gemini-omni-missing",
                "tts": "gemini-3.8-flash-tts",
            }
        },
    )

    test_res = client.post("/api/providers/gemini/test")
    assert test_res.status_code == 200
    data = test_res.json()
    assert data["ok"] is True
    assert data["capabilities"]["text"]["ok"] is True
    assert data["capabilities"]["image"]["ok"] is True
    assert data["capabilities"]["video"]["ok"] is False
    assert data["capabilities"]["tts"]["ok"] is True
    assert "gemini-omni-missing" in data["message"]


# ==================== 6 & 7. No Silent Fallback + Logs + Manual Background ====================


class _FailingVideoProvider(VideoProvider):
    @property
    def provider_name(self) -> str:
        return "gemini_omni_video"

    @property
    def model_name(self) -> str:
        return "gemini-omni-1.2-flash"

    @property
    def supports_reference_images(self) -> bool:
        return True

    def generate_clip(self, request: VideoClipRequest, target_path: Path) -> VideoClipResult:
        raise AIResponseError("Quota exceeded on video model")


class _StubImageProvider(ImageProvider):
    def __init__(self) -> None:
        self.requests: list[ImageGenerationRequest] = []

    @property
    def provider_name(self) -> str:
        return "gemini_image"

    @property
    def model_name(self) -> str:
        return "gemini-2.5-flash-image"

    @property
    def supports_reference_images(self) -> bool:
        return True

    def generate_image(
        self, request: ImageGenerationRequest, target_path: Path
    ) -> ImageGenerationResult:
        self.requests.append(request)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(_make_png(64, 64))
        return ImageGenerationResult(
            image_path=target_path,
            provider=self.provider_name,
            model=self.model_name,
        )


def test_no_silent_fallback_when_live_gemini_missing_key_or_fallback_disabled(tmp_path: Path):
    cfg_no_key = _make_settings(tmp_path, api_key=None)
    cfg_no_key.ensure_directories()
    lib = CharacterLibrary(cfg_no_key.storage_root)
    char = lib.get("milo_cartoon")
    assert char is not None
    sb = generate_storyboard(
        topic="Căn phòng bí ẩn lúc 3:17 sáng",
        video_style=VideoStyle.CARTOON_2D,
        content_mode=ContentMode.STORYTELLING,
        visual_style=VisualStylePreset.CARTOON_2D,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
        target_duration_seconds=15.0,
    )
    sb.apply_human_review(target=sb.status.APPROVED, reviewer_name="QA")

    # 1) Live Gemini requested without API key -> MUST raise AIAuthError, NOT fall back to Mock
    with pytest.raises(AIAuthError):
        assemble_studio_video(
            sb,
            char,
            cfg_no_key,
            output_path=cfg_no_key.exports_dir / "no_key.mp4",
            render_mode=RenderMode.OMNI_VIDEO,
            use_live_gemini=True,
            require_approved=True,
        )

    # 2) Video model fails with allow_video_fallback=False -> MUST raise AIResponseError
    with pytest.raises(AIResponseError, match="Quota exceeded"):
        assemble_studio_video(
            sb,
            char,
            cfg_no_key,
            output_path=cfg_no_key.exports_dir / "strict_fail.mp4",
            render_mode=RenderMode.OMNI_VIDEO,
            image_provider=_StubImageProvider(),
            video_provider=_FailingVideoProvider(),
            allow_video_fallback=False,
            output_config=OutputConfig(width=360, height=640, fps=12),
            require_approved=True,
        )


def test_manual_background_upload_and_pipeline_step_logging_with_explicit_fallback(tmp_path: Path):
    creds = MemoryCredentialStore({})
    cfg = _make_settings(tmp_path, api_key=None)
    app = create_app(settings=cfg, credential_store=creds, start_worker=False)
    client = TestClient(app)

    # 1) Upload manual environment/background image via API
    up_res = client.post(
        "/api/backgrounds/upload",
        files=[("files", ("dark_corridor.png", _make_png(64, 64), "image/png"))],
    )
    assert up_res.status_code == 201, up_res.text
    bg_fname = up_res.json()["uploaded"][0]["filename"]
    assert client.get(f"/api/backgrounds/{bg_fname}").status_code == 200

    # 2) Assemble with uploaded background + explicit fallback enabled -> logs every step & reason
    lib = CharacterLibrary(cfg.storage_root)
    char, _ = lib.import_character(
        name="Linh",
        files=[("linh_front.png", _make_png(32, 32))],
        description="Áo khoác xanh đậm",
    )
    sb = generate_storyboard(
        topic="Căn phòng bí ẩn lúc 3:17 sáng",
        video_style=VideoStyle.CARTOON_2D,
        content_mode=ContentMode.STORYTELLING,
        visual_style=VisualStylePreset.CARTOON_2D,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
        target_duration_seconds=15.0,
    )
    sb.apply_human_review(target=sb.status.APPROVED, reviewer_name="QA")

    stub_img = _StubImageProvider()
    bg_path = cfg.backgrounds_dir / bg_fname
    res = assemble_studio_video(
        sb,
        char,
        cfg,
        output_path=cfg.exports_dir / "logged_story.mp4",
        render_mode=RenderMode.OMNI_VIDEO,
        environment_image_path=bg_path,
        image_provider=stub_img,
        video_provider=_FailingVideoProvider(),
        allow_video_fallback=True,
        output_config=OutputConfig(width=360, height=640, fps=12),
        require_approved=True,
    )

    assert res.image_model == "gemini-2.5-flash-image"
    assert res.video_model == "gemini-omni-1.2-flash"
    assert res.environment_reference_path == bg_path.resolve()
    # Both character ref AND manual background ref were sent to the image provider
    for req in stub_img.requests:
        assert bg_path.resolve() in req.reference_image_paths
        assert "environment/background reference image" in req.prompt
    # Explicit fallback reason & step-by-step pipeline log recorded
    assert res.video_fallback_scenes == len(sb.scenes)
    assert len(res.fallback_reasons) == len(sb.scenes)
    assert any("Quota exceeded" in r for r in res.fallback_reasons)
    step_names = [s["step"] for s in res.pipeline_log]
    assert "voice_tts" in step_names
    assert "character_identity_lock" in step_names
    assert "scene_01_image" in step_names
    assert "scene_01_video" in step_names
    assert "ffmpeg_assembly" in step_names
    # Delete background works cleanly
    assert client.delete(f"/api/backgrounds/{bg_fname}").status_code == 200


def test_standard_google_ai_studio_tts_pcm_wrapping_and_veo_polling(tmp_path: Path):
    """Verify gemini-2.5-flash-preview-tts (generateContent PCM->WAV) and veo-2.0 (LRO polling)."""
    # 1) Standard Google AI Studio TTS (raw PCM audio/L16 wrapped into valid RIFF/WAVE)
    tts_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_tts_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        tts_calls.append((url, json.loads(body.decode("utf-8"))))
        raw_pcm = b"\x00\x00" * 4800  # 0.2s 24kHz 16-bit mono PCM (no RIFF header)
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "inlineData": {
                                            "mimeType": "audio/L16;rate=24000",
                                            "data": base64.b64encode(raw_pcm).decode("ascii"),
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
        )

    creds = MemoryCredentialStore({"gemini": "test-byok-key-123456"})
    cfg = _make_settings(tmp_path)
    app = create_app(
        settings=cfg, credential_store=creds, gemini_transport=fake_tts_post, start_worker=False
    )
    client = TestClient(app)
    client.put(
        "/api/providers/gemini/config",
        json={"selected_models": {"tts": "gemini-2.5-flash-preview-tts"}},
    )
    prev = client.post(
        "/api/voices/preview",
        json={"voice_profile_id": "vi_energetic_kore", "text": "Thử nghiệm giọng đọc Google AI."},
    )
    assert prev.status_code == 200, prev.text
    assert prev.content[:4] == b"RIFF" and prev.content[8:12] == b"WAVE"
    assert "/models/gemini-2.5-flash-preview-tts:generateContent" in tts_calls[0][0]
    assert tts_calls[0][1]["generationConfig"]["responseModalities"] == ["AUDIO"]

    # 2) Standard Google AI Studio Veo long-running operation + polling + download
    veo_posts: list[str] = []
    veo_polls: list[str] = []

    def fake_veo_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
        veo_posts.append(url)
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {"name": "models/veo-2.0-generate-001/operations/op_123", "done": False}
            ),
        )

    def fake_veo_get(url: str, headers: dict[str, str], timeout: float) -> HttpResult:
        veo_polls.append(url)
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "name": "models/veo-2.0-generate-001/operations/op_123",
                    "done": True,
                    "response": {
                        "generateVideoResponse": {
                            "generatedSamples": [
                                {
                                    "video": {
                                        "uri": "https://generativelanguage.googleapis.com/v1beta/files/v1"
                                    }
                                }
                            ]
                        }
                    },
                }
            ),
        )

    veo = GeminiOmniVideoProvider(
        api_key=SecretStr("key-veo-123"),
        model="veo-2.0-generate-001",
        transport=fake_veo_post,
        get_transport=fake_veo_get,
        downloader=lambda u, h, t: b"\x00\x00\x00\x18ftypmp42",
        poll_interval_seconds=0.0,
    )
    clip = veo.generate_clip(
        VideoClipRequest(
            prompt="Cinematic 2D character opening a glowing door", duration_seconds=5.0
        ),
        tmp_path / "veo_clip.mp4",
    )
    assert clip.model == "veo-2.0-generate-001"
    assert clip.clip_path.is_file()
    assert "/models/veo-2.0-generate-001:predictLongRunning" in veo_posts[0]
    assert "operations/op_123" in veo_polls[0]

    # 3) Inline Storyboard scene edit persists updated narration & duration via PUT
    sb_res = client.post(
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
    )
    assert sb_res.status_code == 201
    sb_data = sb_res.json()
    scenes = sb_data["scenes"]
    scenes[0]["narration"] = "Lời thoại đã được người dùng chỉnh sửa trực tiếp."
    scenes[0]["duration_seconds"] = 7.5
    put_sb = client.put(f"/api/storyboards/{sb_data['id']}", json={"scenes": scenes})
    assert put_sb.status_code == 200
    assert (
        put_sb.json()["scenes"][0]["narration"]
        == "Lời thoại đã được người dùng chỉnh sửa trực tiếp."
    )
    assert put_sb.json()["scenes"][0]["duration_seconds"] == 7.5
