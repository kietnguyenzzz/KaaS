from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kaytiee.cli import main as cli
from kaytiee.config.settings import Settings
from kaytiee.core.errors import InvalidTransitionError, UnsafePathError
from kaytiee.core.permissions import PermissionManager, PermissionTier
from kaytiee.models.review import Actor, ActorKind, ReviewStatus
from kaytiee.modules.animation import (
    CharacterLibrary,
    CharacterStyle,
    PoseName,
    StoryboardStore,
    build_character_sheet_svg,
    build_pose_svg,
    design_character_with_ai,
    generate_storyboard,
    render_storyboard_video,
)
from kaytiee.modules.animation.rasterizer import render_scene_frame_rgb24
from kaytiee.modules.content.schemas import ContentLanguage
from kaytiee.modules.video.audio import build_audio_mastering_filter
from kaytiee.modules.video.schemas import OutputConfig
from kaytiee.modules.video.subtitles import build_srt_from_storyboard
from kaytiee.providers.ai.mock import MockAIProvider
from kaytiee.skills import SkillsRegistry, SkillStage, SkillToGeminiCompiler, VideoStyle


def test_p0_skills_registry_loader_and_compiler():
    registry = SkillsRegistry()
    manifests = registry.list_manifests()
    assert len(manifests) >= 8
    assert all(len(m.sha256) == 64 for m in manifests)

    compiler = SkillToGeminiCompiler()
    compiled = compiler.compile(
        base_instruction="Base director prompt.",
        video_style=VideoStyle.STICKMAN_EXPLAINER,
        stage=SkillStage.STORYBOARD,
    )
    applied_ids = {item["id"] for item in compiled.applied_skills}
    assert "stickman-explainer" in applied_ids
    assert "storyboard-director" in applied_ids
    assert "KAYTIEE IMMUTABLE GUARDRAILS" in compiled.system_instruction


def test_p0_permission_manager_blocks_env_autopublish_and_unapproved_prod(tmp_path: Path):
    perm = PermissionManager(tmp_path)

    with pytest.raises(UnsafePathError, match="strictly blocked"):
        perm.assert_safe_workspace_path(".env")
    with pytest.raises(UnsafePathError, match="strictly blocked"):
        perm.assert_safe_workspace_path("secret.pem")

    system_actor = Actor(kind=ActorKind.SYSTEM, name="ai-engine")
    human_actor = Actor(kind=ActorKind.HUMAN, name="Kaytiee")

    with pytest.raises(InvalidTransitionError, match="permanently disabled"):
        perm.authorize(
            action="auto_publish",
            tier=PermissionTier.PRODUCTION_ACTION,
            actor=human_actor,
            human_approved=True,
        )

    with pytest.raises(InvalidTransitionError, match="explicit human approval"):
        perm.authorize(
            action="render_animated_video",
            tier=PermissionTier.PRODUCTION_ACTION,
            actor=system_actor,
            human_approved=False,
        )

    decision = perm.authorize(
        action="render_animated_video",
        tier=PermissionTier.PRODUCTION_ACTION,
        actor=human_actor,
        human_approved=True,
    )
    assert decision.allowed is True
    assert len(perm.audit_log) == 3


def test_p1_1_character_library_svg_sheet_and_ai_design(tmp_path: Path):
    lib = CharacterLibrary(tmp_path)
    chars = lib.list_characters()
    ids = {c.id for c in chars}
    assert {"kay_explainer", "milo_cartoon"}.issubset(ids)

    kay = lib.get("kay_explainer")
    assert kay is not None
    sheet_svg = build_character_sheet_svg(kay)
    assert "<svg" in sheet_svg and "Kay" in sheet_svg and "Explain" in sheet_svg
    pose_svg = build_pose_svg(kay, PoseName.WAVE)
    assert "<svg" in pose_svg

    designed, usage = design_character_with_ai(
        concept="Friendly science explainer with glasses",
        style=CharacterStyle.STICKMAN,
        video_style=VideoStyle.STICKMAN_EXPLAINER,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
        character_id="prof_test",
    )
    saved, svg_path = lib.save(designed)
    assert saved.id == "prof_test"
    assert svg_path.is_file()
    assert usage.prompt_name == "character_design"
    assert lib.get("prof_test") is not None


@pytest.mark.parametrize("style", list(VideoStyle))
def test_p1_4_all_five_video_styles_generate_valid_storyboards(style: VideoStyle, tmp_path: Path):
    lib = CharacterLibrary(tmp_path)
    char = lib.get("kay_explainer")
    assert char is not None
    sb = generate_storyboard(
        topic="Lãi suất kép và cách tiết kiệm thông minh",
        video_style=style,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
    )
    assert sb.video_style is style
    assert sb.status is ReviewStatus.READY_FOR_REVIEW
    assert len(sb.scenes) >= 3
    assert len(sb.applied_skills) >= 1
    if style is VideoStyle.PRODUCT_AD:
        assert sb.affiliate_disclosure

    # Verify real frame motion (start frame != mid frame -> genuine animation, not static slide)
    f0 = render_scene_frame_rgb24(
        scene=sb.scenes[0],
        character=char,
        scene_progress=0.0,
        total_progress=0.0,
        time_seconds=0.0,
    )
    f1 = render_scene_frame_rgb24(
        scene=sb.scenes[0],
        character=char,
        scene_progress=0.65,
        total_progress=0.15,
        time_seconds=1.8,
    )
    assert len(f0) == 540 * 960 * 3
    assert f0 != f1

    # Verify SRT subtitle generation & audio mastering filter
    srt = build_srt_from_storyboard(sb)
    assert "00:00:00,000 -->" in srt
    af_voice, lbl = build_audio_mastering_filter(voice_input_idx=1)
    assert "loudnorm" in af_voice and lbl == "[aout]"
    af_duck, _ = build_audio_mastering_filter(voice_input_idx=1, bgm_input_idx=2)
    assert "sidechaincompress" in af_duck


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe required for real animated MP4 render test",
)
def test_p1_2_and_p1_3_stickman_explainer_real_mp4_render_and_qa(tmp_path: Path):
    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    settings.ensure_directories()
    lib = CharacterLibrary(settings.storage_root)
    char = lib.get("kay_explainer")
    assert char is not None

    sb = generate_storyboard(
        topic="Tại sao nên chia mục tiêu thành từng bước nhỏ",
        video_style=VideoStyle.STICKMAN_EXPLAINER,
        character=char,
        language=ContentLanguage.VI,
        provider=MockAIProvider(),
    )
    # Trim to 2 short scenes (4s total) so CI/local test renders rapidly while exercising full pipe.
    sb = sb.model_copy(
        update={
            "scenes": [
                sb.scenes[0].model_copy(update={"duration_seconds": 2.0}),
                sb.scenes[1].model_copy(update={"duration_seconds": 2.0}),
            ]
        }
    )

    out_mp4 = settings.exports_dir / "stickman_explainer_test.mp4"
    # Unapproved storyboard MUST be blocked
    with pytest.raises(InvalidTransitionError, match="Human approval is required"):
        render_storyboard_video(sb, char, settings, output_path=out_mp4, require_approved=True)

    # Human approves -> real animated MP4 + voice + subtitles + QA passes
    sb.apply_human_review(
        target=ReviewStatus.APPROVED, reviewer_name="Kaytiee", note="Verified storyboard"
    )
    sb_store = StoryboardStore(settings.storage_root)
    sb_store.save(sb)

    res = render_storyboard_video(
        sb,
        char,
        settings,
        output_path=out_mp4,
        output_config=OutputConfig(width=1080, height=1920, fps=24),
        require_approved=True,
    )
    assert res.output_path.is_file()
    assert res.total_frames >= 90
    assert res.qa.passed is True
    assert res.qa.probe.width == 1080
    assert res.qa.probe.height == 1920
    assert res.qa.probe.video_codec == "h264"
    assert res.qa.probe.audio_codec == "aac"
    assert res.qa.black_frame_ratio < 0.25


def test_p1_4_api_skills_characters_storyboards_and_cli(tmp_path: Path, capsys):
    fastapi = pytest.importorskip("fastapi")
    _ = fastapi
    from fastapi.testclient import TestClient

    from kaytiee.api.app import create_app

    settings = Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)
    with TestClient(create_app(settings)) as client:
        sk = client.get("/api/skills")
        assert sk.status_code == 200
        assert sk.json()["count"] >= 8
        assert sk.json()["runtime_mcp_enabled"] is False

        ch = client.get("/api/characters")
        assert ch.status_code == 200
        assert ch.json()["count"] >= 2

        svg = client.get("/api/characters/kay_explainer/sheet.svg")
        assert svg.status_code == 200
        assert "image/svg+xml" in svg.headers["content-type"]

        sb_resp = client.post(
            "/api/storyboards",
            json={
                "topic": "Quy tắc 50/30/20 quản lý tài chính",
                "video_style": "stickman_explainer",
                "character_id": "kay_explainer",
                "provider": "mock",
            },
        )
        assert sb_resp.status_code == 201, sb_resp.text
        sb_id = sb_resp.json()["id"]

        # Unapproved render blocked with 422
        blocked = client.post(f"/api/storyboards/{sb_id}/render", json={"fps": 24})
        assert blocked.status_code == 422

        # Approve succeeds
        rev = client.post(
            f"/api/storyboards/{sb_id}/review",
            json={"action": "approve", "reviewer": "Kaytiee", "note": "OK"},
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "approved"

    assert cli.main(["skills"]) == 0
    assert "stickman-explainer" in capsys.readouterr().out


def test_rasterizer_fill_triangle_no_horizontal_bleed_on_flat_edges():
    from kaytiee.modules.animation.rasterizer import Canvas2D
    from kaytiee.modules.animation.skeleton import Point2D

    bg = (255, 255, 255)
    fg = (245, 158, 11)
    canvas = Canvas2D(200, 200, bg)

    # Flat-bottom triangle with fractional coordinates (previously caused full-width streak)
    canvas.fill_triangle(
        Point2D(100.3, 60.4),
        Point2D(80.3, 110.4),
        Point2D(120.3, 110.4),
        fg,
    )
    # Flat-top triangle with fractional coordinates (tie bottom shape)
    canvas.fill_triangle(
        Point2D(80.3, 110.4),
        Point2D(120.3, 110.4),
        Point2D(100.3, 140.6),
        fg,
    )

    for y in range(canvas.height):
        for x in range(canvas.width):
            idx = (y * canvas.width + x) * 3
            pixel = (canvas.buf[idx], canvas.buf[idx + 1], canvas.buf[idx + 2])
            if pixel != bg:
                assert 78 <= x <= 122, f"Unexpected horizontal bleed pixel at ({x}, {y}): {pixel}"
                assert 59 <= y <= 142, f"Unexpected vertical bleed pixel at ({x}, {y}): {pixel}"


def test_subtitles_wrap_compactly_for_portrait_safe_zone():
    from kaytiee.modules.video.subtitles import _wrap_caption_lines

    text = "Não bạn sợ việc quá lớn nên mới tìm cách né tránh đấy, hãy chia nhỏ thành bước 2 phút."
    cues = _wrap_caption_lines(text)
    assert len(cues) >= 2
    for cue in cues:
        lines = cue.split("\n")
        assert len(lines) <= 2
        assert all(len(line) <= 26 for line in lines)
