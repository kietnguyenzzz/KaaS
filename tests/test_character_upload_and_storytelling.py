"""Comprehensive tests for Character Reference Upload, Identity Lock, Storytelling Purity,
Style Profile Isolation, and Windows NVENC fallback (Phases K1-K5).
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kaytiee.api.app import create_app
from kaytiee.config.settings import AIProviderName, Settings
from kaytiee.core.credentials import MemoryCredentialStore
from kaytiee.core.errors import VideoInputError
from kaytiee.modules.animation.character_library import (
    CharacterLibrary,
    resolve_character_reference_paths,
)
from kaytiee.modules.animation.image_validator import (
    MAX_CHAR_REF_IMAGE_BYTES,
    MAX_CHAR_REF_IMAGES,
    validate_character_image_bytes,
)
from kaytiee.modules.animation.renderer import _stream_frames_to_ffmpeg
from kaytiee.modules.animation.schemas import (
    ContentMode,
    RenderMode,
    StyleProfileScope,
    VisualStylePreset,
)
from kaytiee.modules.animation.storyboard_service import generate_storyboard
from kaytiee.modules.content.schemas import ContentLanguage
from kaytiee.modules.reference.schemas import StyleProfile
from kaytiee.modules.video.assembler import assemble_studio_video
from kaytiee.modules.video.command import is_encoder_error
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.providers.ai.base import AIProvider, AIRequest, AIResponse
from kaytiee.providers.ai.mock import MockAIProvider
from kaytiee.providers.media.image import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageProvider,
)
from kaytiee.providers.media.video import (
    FFmpegMotionVideoProvider,
    VideoClipRequest,
    VideoClipResult,
    VideoProvider,
)
from kaytiee.skills.schemas import VideoStyle

# ==================== Minimal Pure-Python Valid Image Builders ====================


def _make_png(width: int = 8, height: int = 8, *, rgba: bool = False) -> bytes:
    """Build a valid PNG binary (RGB or RGBA with alpha channel)."""
    sig = b"\x89PNG\r\n\x1a\n"
    color_type = 6 if rgba else 2
    bpp = 4 if rgba else 3
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw_rows = b"".join(
        b"\x00" + (b"\x44\x88\xcc\x80" if rgba else b"\x44\x88\xcc") * width for _ in range(height)
    )
    assert len(raw_rows) == height * (1 + width * bpp)
    idat_data = zlib.compress(raw_rows)
    return sig + _chunk(b"IHDR", ihdr_data) + _chunk(b"IDAT", idat_data) + _chunk(b"IEND", b"")


def _make_jpeg(width: int = 16, height: int = 16) -> bytes:
    """Build a structurally valid minimal JPEG binary (SOI + SOF0 + SOS + entropy + EOI)."""
    sof0_payload = (
        struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    )
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    sos_payload = b"\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
    sos = b"\xff\xda" + struct.pack(">H", len(sos_payload) + 2) + sos_payload
    entropy = b"\x12\x34\x56\x78\x9a\xbc\xde\xf0"
    return b"\xff\xd8" + sof0 + sos + entropy + b"\xff\xd9"


def _make_webp_vp8x(width: int = 24, height: int = 32) -> bytes:
    """Build a structurally valid minimal WEBP (VP8X + VP8L) binary."""
    w_m1 = (width - 1).to_bytes(3, "little")
    h_m1 = (height - 1).to_bytes(3, "little")
    vp8x_data = b"\x10\x00\x00\x00" + w_m1 + h_m1  # alpha flag set
    vp8x_chunk = b"VP8X" + struct.pack("<I", len(vp8x_data)) + vp8x_data
    vp8l_chunk = b"VP8L" + struct.pack("<I", 4) + b"\x2f\x00\x00\x00"
    body = b"WEBP" + vp8x_chunk + vp8l_chunk
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        home=tmp_path,
        ai_provider=AIProviderName.MOCK,
        database_url="",
    )


def _make_client(tmp_path: Path) -> tuple[TestClient, Settings]:
    cfg = _make_settings(tmp_path)
    app = create_app(
        settings=cfg,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
    )
    return TestClient(app), cfg


# ==================== K1: Character Upload & Lifecycle Tests ====================


def test_k1_image_validator_accepts_png_rgba_jpg_webp_and_rejects_malicious():
    png_rgb = validate_character_image_bytes(_make_png(20, 16, rgba=False), filename="hero.png")
    assert png_rgb.mime_type == "image/png"
    assert (png_rgb.width, png_rgb.height, png_rgb.has_alpha) == (20, 16, False)

    png_rgba = validate_character_image_bytes(
        _make_png(16, 24, rgba=True), filename="transparent.png"
    )
    assert png_rgba.has_alpha is True

    jpg = validate_character_image_bytes(_make_jpeg(32, 24), filename="hero.jpg")
    assert jpg.mime_type == "image/jpeg"
    assert (jpg.width, jpg.height) == (32, 24)

    webp = validate_character_image_bytes(_make_webp_vp8x(40, 50), filename="hero.webp")
    assert webp.mime_type == "image/webp"
    assert (webp.width, webp.height) == (40, 50)

    # Reject SVG, HTML, PE executable, corrupted PNG, oversized file
    for bad_name, bad_bytes in [
        ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"),
        ("fake.png", b"<html><body>not an image</body></html>"),
        ("malware.jpg", b"MZ\x90\x00\x03\x00\x00\x00PE\x00\x00"),
        ("corrupt.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 40),
        ("empty.png", b""),
        ("huge.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * (MAX_CHAR_REF_IMAGE_BYTES + 10)),
    ]:
        with pytest.raises(VideoInputError):
            validate_character_image_bytes(bad_bytes, filename=bad_name)


def test_k1_character_upload_api_lifecycle_and_ownership(tmp_path: Path):
    client, cfg = _make_client(tmp_path)
    png1 = _make_png(16, 16, rgba=True)
    jpg2 = _make_jpeg(24, 24)
    webp3 = _make_webp_vp8x(32, 32)

    # 1. Import character with 3 valid multi-format images, selecting index 1 as primary
    resp = client.post(
        "/api/characters/import",
        data={
            "name": "Thám tử Linh",
            "role": "Nhân vật chính",
            "description": "Áo khoác dài màu xanh than, kính tròn, tóc ngắn",
            "personality": "bình tĩnh, sắc bén",
            "visual_style": "2d_cartoon",
            "primary_index": "1",
        },
        files=[
            ("files", ("front.png", png1, "image/png")),
            ("files", ("side.jpg", jpg2, "image/jpeg")),
            ("files", ("sheet.webp", webp3, "image/webp")),
        ],
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    char_id = created["id"]
    assert created["name"] == "Thám tử Linh"
    assert created["created_by"] == "upload"
    assert created["reference_count"] == 3
    assert created["has_uploaded_references"] is True
    assert created["primary_image_url"] == created["preview_url"]
    # Internal filesystem paths must never leak in API payloads
    raw_json = json.dumps(created)
    assert "rel_path" not in raw_json
    assert str(tmp_path) not in raw_json

    assets = created["reference_assets"]
    assert len(assets) == 3
    primary_asset = next(a for a in assets if a["is_primary"])
    assert primary_asset["original_filename"] == "side.jpg"

    # 2. Preview endpoint serves valid image bytes
    img_resp = client.get(primary_asset["url"])
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"].startswith("image/jpeg")
    assert img_resp.content == jpg2

    # 3. Cross-character ownership isolation: cannot fetch Linh's image via kay_explainer
    cross_resp = client.get(f"/api/characters/kay_explainer/reference-images/{primary_asset['id']}")
    assert cross_resp.status_code == 404

    # 4. Reject SVG disguised as PNG
    bad_resp = client.post(
        "/api/characters/import",
        data={"name": "BadChar"},
        files=[("files", ("trick.png", b"<svg></svg>", "image/png"))],
    )
    assert bad_resp.status_code == 422

    # 5. Reject > 6 images
    too_many = [("files", (f"p{i}.png", png1, "image/png")) for i in range(MAX_CHAR_REF_IMAGES + 1)]
    many_resp = client.post("/api/characters/import", data={"name": "TooMany"}, files=too_many)
    assert many_resp.status_code == 422

    # 6. Replace primary reference image
    new_png = _make_png(20, 20, rgba=False)
    rep_resp = client.post(
        f"/api/characters/{char_id}/reference-images",
        data={"replace_primary": "true"},
        files=[("files", ("new_main.png", new_png, "image/png"))],
    )
    assert rep_resp.status_code == 201
    replaced = rep_resp.json()
    assert replaced["reference_count"] == 3
    new_prim = next(a for a in replaced["reference_assets"] if a["is_primary"])
    assert new_prim["original_filename"] == "new_main.png"

    # 7. Delete 1 secondary reference image -> others preserved
    sec_asset = next(a for a in replaced["reference_assets"] if not a["is_primary"])
    del_img_resp = client.delete(f"/api/characters/{char_id}/reference-images/{sec_asset['id']}")
    assert del_img_resp.status_code == 200
    assert del_img_resp.json()["reference_count"] == 2

    # 8. Duplicate character creates independent asset copies; deleting original doesn't break clone
    dup_resp = client.post(f"/api/characters/{char_id}/duplicate")
    assert dup_resp.status_code == 201
    clone = dup_resp.json()
    clone["id"]
    assert clone["reference_count"] == 2
    assert clone["primary_image_url"] != replaced["primary_image_url"]

    # Delete original character
    orig_assets_dir = cfg.storage_root / "characters" / "assets" / char_id
    assert orig_assets_dir.is_dir()
    del_char_resp = client.delete(f"/api/characters/{char_id}")
    assert del_char_resp.status_code == 200
    assert not orig_assets_dir.exists()  # Zero orphan files left behind

    # Clone's primary image still loads cleanly!
    clone_img_resp = client.get(clone["primary_image_url"])
    assert clone_img_resp.status_code == 200
    assert len(clone_img_resp.content) > 0


# ==================== K2: Character Identity Lock in Assembler ====================


class _RecordingImageProvider(ImageProvider):
    provider_name = "recording_image"
    model_name = "rec-img-v1"
    supports_reference_images = True

    def __init__(self) -> None:
        self.requests: list[ImageGenerationRequest] = []

    def generate_image(
        self, request: ImageGenerationRequest, output_path: Path
    ) -> ImageGenerationResult:
        self.requests.append(request)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Write a real valid PNG via pure-Python builder
        output_path.write_bytes(_make_png(64, 64, rgba=False))
        return ImageGenerationResult(
            image_path=output_path,
            provider=self.provider_name,
            model=self.model_name,
            prompt_used=request.prompt,
            used_fallback=False,
        )


class _RecordingVideoProvider(VideoProvider):
    provider_name = "recording_video"
    model_name = "rec-vid-v1"
    supports_reference_images = True

    def __init__(self) -> None:
        self.requests: list[VideoClipRequest] = []
        self._fallback_maker = FFmpegMotionVideoProvider()

    def generate_clip(self, request: VideoClipRequest, output_path: Path) -> VideoClipResult:
        self.requests.append(request)
        res = self._fallback_maker.generate_clip(request, output_path)
        return VideoClipResult(
            clip_path=res.clip_path,
            provider=self.provider_name,
            model=self.model_name,
            duration_seconds=res.duration_seconds,
            used_fallback=False,
        )


def test_k2_uploaded_references_passed_to_image_and_video_providers(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    cfg.ensure_directories()
    lib = CharacterLibrary(cfg.storage_root)
    char, _ = lib.import_character(
        name="Nhân vật Minh",
        files=[
            ("pose_front.png", _make_png(32, 32, rgba=True)),
            ("pose_side.png", _make_png(32, 32, rgba=False)),
            ("pose_happy.png", _make_png(32, 32, rgba=False)),
        ],
        primary_index=2,
        description="Áo hoodie xanh, kính tròn",
    )

    resolved = resolve_character_reference_paths(char, cfg.storage_root)
    assert len(resolved) == 3
    assert all(p.is_file() for p in resolved)
    # Primary reference (index 2) must be first!
    prim_asset = next(a for a in char.reference_assets if a.is_primary)
    assert resolved[0].name.startswith(prim_asset.id)

    sb = generate_storyboard(
        topic="Căn phòng bí ẩn chỉ xuất hiện lúc 3:17 sáng.",
        video_style=VideoStyle.CARTOON_2D,
        content_mode=ContentMode.STORYTELLING,
        visual_style=VisualStylePreset.CARTOON_2D,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
        target_duration_seconds=15.0,
    )
    sb.apply_human_review(target=sb.status.APPROVED, reviewer_name="QA")

    rec_img = _RecordingImageProvider()
    rec_vid = _RecordingVideoProvider()
    out_mp4 = cfg.exports_dir / "k2_identity_test.mp4"
    result = assemble_studio_video(
        sb,
        char,
        cfg,
        output_path=out_mp4,
        render_mode=RenderMode.OMNI_VIDEO,
        image_provider=rec_img,
        video_provider=rec_vid,
        output_config=OutputConfig(width=360, height=640, fps=12),
        require_approved=True,
    )

    assert result.identity_source == "uploaded_references"
    assert result.reference_images_used_count == 3
    assert result.reference_supported_by_image_provider is True
    assert result.reference_supported_by_video_provider is True
    assert result.character_reference_path == resolved[0]
    assert result.character_reference_paths == resolved
    # Must NOT have generated an extra AI character sheet (only 1 image request per scene)
    assert len(rec_img.requests) == len(sb.scenes)
    assert len(rec_vid.requests) == len(sb.scenes)
    for req in rec_img.requests:
        assert req.reference_image_paths == resolved
    for req in rec_vid.requests:
        assert req.reference_image_paths == resolved


# ==================== K3: Storytelling Purity, Duration & Continuity ====================


@pytest.mark.parametrize("target_sec", [15.0, 30.0, 45.0, 60.0, 90.0])
def test_k3_storytelling_purity_and_duration_across_lengths(tmp_path: Path, target_sec: float):
    client, _ = _make_client(tmp_path)
    resp = client.post(
        "/api/storyboards",
        json={
            "topic": "Căn phòng bí ẩn chỉ xuất hiện lúc 3:17 sáng.",
            "video_style": "2d_cartoon",
            "content_mode": "storytelling",
            "visual_style": "2d_cartoon",
            "character_id": "milo_cartoon",
            "target_duration_seconds": target_sec,
            "language": "vi",
            "provider": "mock",
        },
    )
    assert resp.status_code == 201, resp.text
    sb = resp.json()
    assert sb["content_mode"] == "storytelling"
    assert sb["is_mock"] is True
    # Must serialize total_duration_seconds properly (never None / undefined)
    assert isinstance(sb["total_duration_seconds"], (int, float))
    assert abs(sb["total_duration_seconds"] - target_sec) <= 5.0

    scenes = sb["scenes"]
    assert len(scenes) >= 3
    narrations = [s["narration"].strip() for s in scenes]
    # Zero duplicate narrations across scenes
    assert len(set(narrations)) == len(narrations)

    full_text = " ".join(narrations).lower()
    # Zero Explainer clichés in Storytelling
    for banned in (
        "nhiều người thường bỏ qua nguyên lý cốt lõi",
        "cách nhìn đơn giản nhất là tách thành từng bước",
        "lưu lại checklist này",
        "áp dụng ngay hôm nay",
    ):
        assert banned not in full_text

    # Every scene has a story_beat and non-empty character_action
    assert all(s.get("story_beat") for s in scenes)
    assert all(s.get("character_action") for s in scenes)


class _BadThenGoodAIProvider(AIProvider):
    """Returns Explainer boilerplate on attempt 1, then valid Storytelling on retry attempt 2."""

    @property
    def provider_name(self) -> str:
        return "stub_retry"

    @property
    def model_name(self) -> str:
        return "stub-v1"

    def __init__(self) -> None:
        self.calls = 0

    def generate_structured(self, request: AIRequest) -> AIResponse:
        self.calls += 1
        if self.calls == 1:
            bad = {
                "title": "Bad Explainer Output",
                "hook_summary": "Generic explainer hook",
                "scenes": [
                    {
                        "scene_index": 1,
                        "duration_seconds": 10.0,
                        "narration": "Nhiều người thường bỏ qua nguyên lý cốt lõi của căn phòng.",
                        "on_screen_text": "Nguyên lý cốt lõi",
                        "pose": "explain_open",
                        "expression": "neutral",
                    },
                    {
                        "scene_index": 2,
                        "duration_seconds": 10.0,
                        "narration": "Lưu lại checklist này để áp dụng ngay hôm nay nhé!",
                        "on_screen_text": "Checklist",
                        "pose": "point_right",
                        "expression": "happy",
                    },
                ],
            }
            return AIResponse(
                raw_text=json.dumps(bad),
                parsed_json=bad,
                provider=self.provider_name,
                model=self.model_name,
                attempts=1,
                latency_ms=1,
            )

        good = {
            "title": "Cánh cửa lúc 3:17 sáng",
            "hook_summary": "Tiếng gõ cửa lúc 3:17 sáng dẫn tới cánh cửa lạ cuối hành lang.",
            "scenes": [
                {
                    "scene_index": 1,
                    "duration_seconds": 6.0,
                    "story_beat": "hook",
                    "scene_goal": "Establish 3:17 mystery",
                    "narration": "Đúng 3:17 sáng, ba tiếng gõ chậm vang lên ngoài hành lang vắng.",
                    "on_screen_text": "3:17 sáng — ba tiếng gõ cửa.",
                    "character_action": "Giật mình tỉnh giấc, nhìn đồng hồ báo thức.",
                    "environment_prompt": "Phòng ngủ tối, ánh sáng xanh từ đồng hồ điện tử 3:17.",
                    "pose": "think",
                    "expression": "surprised",
                    "camera": "zoom_in",
                },
                {
                    "scene_index": 2,
                    "duration_seconds": 7.0,
                    "story_beat": "escalation",
                    "scene_goal": "Discover impossible door",
                    "narration": (
                        "Bước ra ngoài, cuối hành lang hiện ra một cánh cửa sắt chưa từng tồn tại."
                    ),
                    "on_screen_text": "Cánh cửa lạ cuối hành lang.",
                    "character_action": "Rón rén bước tới, đặt tay lên nắm cửa lạnh toát.",
                    "environment_prompt": "Hành lang chung cư đèn chớp tắt, cánh cửa số 317.",
                    "pose": "walk_a",
                    "expression": "thinking",
                    "camera": "pan_right",
                },
                {
                    "scene_index": 3,
                    "duration_seconds": 7.0,
                    "story_beat": "resolution",
                    "scene_goal": "Twist ending",
                    "narration": (
                        "Cửa hé mở: bên trong là căn hộ của chính anh, và một bản sao "
                        "đang quay lại mỉm cười."
                    ),
                    "on_screen_text": "Bản sao bên trong mỉm cười.",
                    "character_action": "Lùi lại sững sờ khi cánh cửa tự khép kín.",
                    "environment_prompt": (
                        "Căn phòng phản chiếu y hệt nhà nhân vật dưới ánh đèn vàng."
                    ),
                    "pose": "point_right",
                    "expression": "surprised",
                    "camera": "zoom_out",
                },
            ],
        }
        return AIResponse(
            raw_text=json.dumps(good),
            parsed_json=good,
            provider=self.provider_name,
            model=self.model_name,
            attempts=1,
            latency_ms=1,
        )


def test_k3_continuity_validator_rejects_explainer_and_retries(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    lib = CharacterLibrary(cfg.storage_root)
    char = lib.get("milo_cartoon")
    assert char is not None
    stub = _BadThenGoodAIProvider()
    sb = generate_storyboard(
        topic="Căn phòng bí ẩn xuất hiện lúc 3:17 sáng.",
        video_style=VideoStyle.CARTOON_2D,
        content_mode=ContentMode.STORYTELLING,
        visual_style=VisualStylePreset.CARTOON_2D,
        character=char,
        language=ContentLanguage.VI,
        provider=stub,
        target_duration_seconds=20.0,
    )
    assert stub.calls == 2
    assert "3:17" in sb.scenes[0].narration
    assert "checklist" not in " ".join(s.narration for s in sb.scenes).lower()


# ==================== K4: Style Profile Isolation ====================


def test_k4_style_profile_never_leaks_source_video_topic():
    source_title = "Những tập tục kỳ quái nổi tiếng nhất thế giới trong 16 phút"
    prof = StyleProfile(
        name=f"Style: {source_title}",
        description=f"Extracted from {source_title}. Moody cinematic framing.",
        visual_direction=f"High contrast moody shadows inspired by {source_title}.",
        lighting_direction="Low-key dramatic rim lighting with cold cyan highlights.",
        color_palette=["#0f172a", "#38bdf8", "#f59e0b"],
        camera_language="Slow push-in dolly shots and tight reaction close-ups.",
        scene_pacing="Balanced suspenseful pacing (4.2s/shot).",
        storytelling_structure="Hook -> Escalating tension -> Twist ending.",
        reusable_prompt_instructions=f"Reference from {source_title}. Use dark shadows.",
        extracted_facts={"title": source_title},
    )

    visual_block = prof.compile_prompt_block(scope=StyleProfileScope.VISUAL_ONLY.value)
    assert "tập tục kỳ quái" not in visual_block.lower()
    assert "Low-key dramatic rim lighting" in visual_block
    assert "VISUAL & PRODUCTION REFERENCE ONLY" in visual_block
    # visual_only must not include storytelling_structure
    assert "Story structure:" not in visual_block


def test_k4_storyboard_with_unrelated_style_profile_keeps_topic_pure(tmp_path: Path):
    source_title = "Những tập tục kỳ quái nổi tiếng nhất thế giới trong 16 phút"
    prof = StyleProfile(
        name=f"Style: {source_title}",
        description="Dark atmospheric visual style",
        visual_direction="Cinematic dark corridor lighting with teal shadows.",
        lighting_direction="Dramatic cold-blue rim lighting.",
        camera_language="Slow push-in camera moves.",
        scene_pacing="Suspenseful 4s shots.",
        extracted_facts={"title": source_title},
    )
    lib = CharacterLibrary(tmp_path)
    char = lib.get("milo_cartoon")
    assert char is not None

    captured: list[str] = []

    class _SpyMock(MockAIProvider):
        def generate_structured(self, request: AIRequest) -> AIResponse:
            captured.append(request.user_prompt)
            return super().generate_structured(request)

    sb = generate_storyboard(
        topic="Căn phòng bí ẩn xuất hiện lúc 3:17 sáng.",
        video_style=VideoStyle.CARTOON_2D,
        content_mode=ContentMode.STORYTELLING,
        visual_style=VisualStylePreset.CARTOON_2D,
        character=char,
        language=ContentLanguage.VI,
        provider=_SpyMock(),
        target_duration_seconds=30.0,
        style_profile_id=prof.id,
        style_profile_name=prof.name,
        style_profile_scope=StyleProfileScope.VISUAL_ONLY,
        style_profile_instructions=prof.compile_prompt_block(StyleProfileScope.VISUAL_ONLY.value),
        style_profile_source_title=source_title,
    )
    assert captured
    assert "tập tục kỳ quái" not in captured[0].lower()
    assert "Cinematic dark corridor lighting" in captured[0]
    all_story = " ".join(s.narration for s in sb.scenes).lower()
    assert "tập tục" not in all_story
    assert "16 phút" not in all_story


# ==================== Windows NVENC -> libx264 Fallback Resilience ====================


def test_windows_nvenc_broken_pipe_oserror_returns_stderr_cleanly(monkeypatch, tmp_path: Path):
    """Simulate Windows OSError(22) when FFmpeg exits immediately on NVENC init."""
    nvenc_stderr = (
        "[h264_nvenc @ 000001] Cannot load nvcuda.dll\n"
        "[vost#0:0/h264_nvenc] Error while opening encoder - maybe incorrect parameters\n"
    )
    assert is_encoder_error(nvenc_stderr) is True

    class _FailingStdin:
        def write(self, _data: bytes) -> int:
            raise OSError(22, "Invalid argument")

        def close(self) -> None:
            raise OSError(22, "Invalid argument")

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = _FailingStdin()
            self.returncode = 1

        def communicate(self, timeout: float | None = None):
            # Must only be called after stdin was detached (None)
            assert self.stdin is None
            return b"", nvenc_stderr.encode("utf-8")

    monkeypatch.setattr(
        "kaytiee.modules.animation.renderer.subprocess.Popen",
        lambda *args, **kwargs: _FakeProc(),
    )

    lib = CharacterLibrary(tmp_path)
    char = lib.get("kay_explainer")
    assert char is not None
    sb = generate_storyboard(
        topic="Kiểm thử fallback NVENC trên Windows",
        video_style=VideoStyle.STICKMAN_STORYTELLING,
        content_mode=ContentMode.STORYTELLING,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
        target_duration_seconds=15.0,
    )

    rc, err_text, _frames = _stream_frames_to_ffmpeg(
        ["ffmpeg", "-c:v", "h264_nvenc", "out.mp4"],
        sb,
        char,
        4,
        internal_w=64,
        internal_h=64,
    )
    assert rc == 1
    assert "nvcuda.dll" in err_text
    assert is_encoder_error(err_text) is True


def test_legacy_storyboard_without_content_mode_lists_without_500(tmp_path: Path):
    """Legacy storyboard JSON saved before content_mode/visual_style existed must return 200."""
    client, cfg = _make_client(tmp_path)
    sb_dir = cfg.storage_root / "storyboards"
    sb_dir.mkdir(parents=True, exist_ok=True)
    legacy_payload = {
        "id": "legacy_sb_001",
        "topic": "Old saved storyboard",
        "title": "Legacy Storyboard",
        "hook_summary": "Legacy hook",
        "video_style": "stickman_storytelling",
        "character_id": "kay_explainer",
        "character_name": "Kay",
        "scenes": [
            {
                "scene_index": 1,
                "duration_seconds": 5.0,
                "narration": "Legacy scene narration",
                "on_screen_text": "Legacy",
            }
        ],
    }
    (sb_dir / "legacy_sb_001.json").write_text(json.dumps(legacy_payload), encoding="utf-8")

    resp = client.get("/api/storyboards")
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == "legacy_sb_001"
    assert items[0]["content_mode"] == "storytelling"
    assert items[0]["visual_style"] is None
    assert items[0]["total_duration_seconds"] == 5.0
