"""Unit and real FFmpeg integration tests for the Essential Video Edit module."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from kaytiee.api.app import create_app
from kaytiee.config.settings import Settings, VideoEncoderPreference
from kaytiee.core.credentials import CredentialStore
from kaytiee.core.errors import VideoInputError
from kaytiee.modules.reference.analyzer import enrich_style_profile_with_gemini_vision
from kaytiee.modules.reference.schemas import StyleProfile
from kaytiee.modules.video.edit_schemas import (
    EditAspectRatio,
    EditAudioMix,
    EditCaption,
    EditFitMode,
    EditFraming,
    EditProject,
    EditRenderMode,
    EditSegment,
    LogoPosition,
)
from kaytiee.modules.video.editor import (
    build_edit_filter_complex,
    build_edit_output_config,
    build_edit_srt,
    escape_drawtext_text,
    move_segment,
    render_edit_project,
    reorder_segments,
    split_segment_at,
    toggle_segment_keep,
)
from kaytiee.modules.video.validator import probe_video


def _make_settings(tmp_path: Path) -> Settings:
    settings = Settings(home=tmp_path)
    settings.ensure_directories()
    return settings


# -------------------- 1. Segment & Schema Validation --------------------


def test_segment_validation_rejects_invalid_timestamps_speed_volume_and_ext():
    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=-10, end_ms=1000)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=2000, end_ms=1000)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=1000, end_ms=1000)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=0, end_ms=1000, speed=0.2)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=0, end_ms=1000, speed=3.0)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=0, end_ms=1000, volume=-0.1)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/a.mp4", start_ms=0, end_ms=1000, volume=2.5)

    with pytest.raises(ValidationError):
        EditSegment(source_path="clips/not_video.txt", start_ms=0, end_ms=1000)


def test_empty_keep_list_rejected_by_filtergraph():
    seg = EditSegment(source_path="clips/a.mp4", start_ms=0, end_ms=3000, keep=False)
    proj = EditProject(segments=[seg])
    out_cfg = build_edit_output_config(proj, EditRenderMode.PREVIEW)

    with pytest.raises(VideoInputError, match="zero kept segments"):
        build_edit_filter_complex(
            proj.segments,
            input_index_by_source={"clips/a.mp4": 0},
            output=out_cfg,
            framing=proj.framing,
            audio=proj.audio,
        )


# -------------------- 2. Split, Reorder, Soft Delete / Restore --------------------


def test_split_segment_inside_range_and_reject_boundaries():
    seg = EditSegment(id="seg_1", source_path="clips/a.mp4", start_ms=1000, end_ms=5000, label="A")

    with pytest.raises(ValueError, match="strictly inside"):
        split_segment_at([seg], "seg_1", 1000)

    with pytest.raises(ValueError, match="strictly inside"):
        split_segment_at([seg], "seg_1", 5000)

    with pytest.raises(ValueError, match="strictly inside"):
        split_segment_at([seg], "seg_1", 6000)

    parts = split_segment_at([seg], "seg_1", 2500)
    assert len(parts) == 2
    assert parts[0].id == "seg_1"
    assert parts[0].start_ms == 1000
    assert parts[0].end_ms == 2500
    assert parts[0].order == 0
    assert parts[1].id != "seg_1"
    assert parts[1].start_ms == 2500
    assert parts[1].end_ms == 5000
    assert parts[1].order == 1


def test_soft_delete_restore_and_reorder():
    segs = [
        EditSegment(id="s1", source_path="clips/a.mp4", start_ms=0, end_ms=2000, order=0),
        EditSegment(id="s2", source_path="clips/a.mp4", start_ms=2000, end_ms=4000, order=1),
        EditSegment(id="s3", source_path="clips/a.mp4", start_ms=4000, end_ms=6000, order=2),
    ]

    deleted = toggle_segment_keep(segs, "s2", keep=False)
    assert [s.keep for s in deleted] == [True, False, True]

    restored = toggle_segment_keep(deleted, "s2")
    assert [s.keep for s in restored] == [True, True, True]

    reordered = reorder_segments(restored, ["s3", "s1", "s2"])
    assert [s.id for s in reordered] == ["s3", "s1", "s2"]
    assert [s.order for s in reordered] == [0, 1, 2]

    moved = move_segment(reordered, "s2", -1)
    assert [s.id for s in moved] == ["s3", "s2", "s1"]

    with pytest.raises(ValueError, match="exact set"):
        reorder_segments(restored, ["s1", "s2"])


# -------------------- 3. FFmpeg Filtergraph Generation --------------------


def test_filtergraph_trim_atrim_setpts_atempo_concat_drawtext_and_audio_mix():
    s1 = EditSegment(
        id="s1", source_path="clips/a.mp4", start_ms=500, end_ms=2500, order=0, speed=1.25
    )
    s2 = EditSegment(
        id="s2",
        source_path="clips/a.mp4",
        start_ms=3000,
        end_ms=5000,
        order=1,
        volume=0.8,
        speed=0.75,
    )
    proj = EditProject(
        segments=[s1, s2],
        hook_title="Bí kíp chốt đơn: giảm 50% hôm nay!",
        captions=[EditCaption(start_ms=0, end_ms=1500, text="Xin chào Việt Nam")],
        audio=EditAudioMix(
            clip_volume=0.9,
            bgm_path="audio/bgm.mp3",
            bgm_volume=0.15,
            voice_path="audio/voice.wav",
            voice_volume=1.1,
        ),
        framing=EditFraming(aspect_ratio=EditAspectRatio.SQUARE_1_1, fit_mode=EditFitMode.FILL),
    )

    out_cfg = build_edit_output_config(proj, EditRenderMode.FINAL)
    assert (out_cfg.width, out_cfg.height) == (1080, 1080)

    fg, v_map, a_map = build_edit_filter_complex(
        proj.active_segments(),
        input_index_by_source={"clips/a.mp4": 0},
        source_has_audio={"clips/a.mp4": True},
        output=out_cfg,
        framing=proj.framing,
        audio=proj.audio,
        hook_title=proj.hook_title,
        subtitle_path=Path("C:/temp/edit_sub.srt"),
        bgm_input_idx=1,
        voice_input_idx=2,
    )

    assert "trim=start=0.500:end=2.500,setpts=(PTS-STARTPTS)/1.2500" in fg
    assert "atrim=start=0.500:end=2.500,asetpts=PTS-STARTPTS,atempo=1.2500" in fg
    assert "crop=1080:1080" in fg
    assert "concat=n=2:v=1:a=1[vcat][acat]" in fg
    assert "drawtext=" in fg
    assert r"Bí kíp chốt đơn\: giảm 50\% hôm nay!" in fg
    assert "subtitles=filename=" in fg
    assert "amix=inputs=3:duration=first:dropout_transition=0:normalize=0[aout]" in fg
    assert v_map == "[vsub]"
    assert a_map == "[aout]"

    srt = build_edit_srt(proj.captions)
    assert "00:00:00,000 --> 00:00:01,500" in srt
    assert "Xin chào Việt Nam" in srt
    assert escape_drawtext_text("A:B 'C' 100%") == r"A\:B \'C\' 100\%"


def test_filtergraph_inserts_anullsrc_when_mixing_silent_and_audio_clips():
    s1 = EditSegment(id="s1", source_path="clips/silent.mp4", start_ms=0, end_ms=2000, order=0)
    s2 = EditSegment(id="s2", source_path="clips/sound.mp4", start_ms=0, end_ms=2000, order=1)
    proj = EditProject(segments=[s1, s2])
    out_cfg = build_edit_output_config(proj, EditRenderMode.PREVIEW)
    assert (out_cfg.width, out_cfg.height) == (540, 960)

    fg, _, a_map = build_edit_filter_complex(
        proj.active_segments(),
        input_index_by_source={"clips/silent.mp4": 0, "clips/sound.mp4": 1},
        source_has_audio={"clips/silent.mp4": False, "clips/sound.mp4": True},
        output=out_cfg,
        framing=proj.framing,
        audio=proj.audio,
    )
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in fg
    assert "concat=n=2:v=1:a=1[vcat][acat]" in fg
    assert a_map == "[acat]"


# -------------------- 4. API CRUD Round-Trip --------------------


def test_edits_api_crud_and_render_202(tmp_path: Path):
    settings = _make_settings(tmp_path)
    clip = settings.storage_root / "sample.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    app = create_app(settings=settings, start_worker=False)
    client = TestClient(app)

    # POST /api/edits
    create_resp = client.post(
        "/api/edits",
        json={
            "title": "Rough-cut Test",
            "segments": [{"source_path": str(clip), "start_ms": 0, "end_ms": 4000}],
            "hook_title": "Mở đầu cuốn hút",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    edit_id = created["id"]
    assert created["title"] == "Rough-cut Test"
    assert created["status"] == "draft"
    assert len(created["segments"]) == 1

    # GET /api/edits
    list_resp = client.get("/api/edits")
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    # GET /api/edits/{edit_id}
    get_resp = client.get(f"/api/edits/{edit_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == edit_id

    # PUT /api/edits/{edit_id}
    seg = created["segments"][0]
    put_resp = client.put(
        f"/api/edits/{edit_id}",
        json={
            "title": "Rough-cut Updated",
            "segments": [
                {**seg, "end_ms": 2000, "order": 0, "speed": 1.25},
                {
                    **seg,
                    "id": "seg_second",
                    "start_ms": 2000,
                    "end_ms": 4000,
                    "order": 1,
                    "keep": True,
                },
            ],
            "hook_title": "Tiêu đề tiếng Việt",
            "captions": [{"id": "cap_1", "start_ms": 0, "end_ms": 1500, "text": "Phụ đề 1"}],
            "audio": {"clip_volume": 1.0, "bgm_volume": 0.2, "voice_volume": 1.0},
            "framing": {"aspect_ratio": "9:16", "fit_mode": "fill"},
        },
    )
    assert put_resp.status_code == 200, put_resp.text
    updated = put_resp.json()
    assert updated["title"] == "Rough-cut Updated"
    assert len(updated["segments"]) == 2
    assert updated["framing"]["fit_mode"] == "fill"

    # POST /api/edits/{edit_id}/render -> 202
    render_resp = client.post(f"/api/edits/{edit_id}/render", json={"mode": "preview"})
    assert render_resp.status_code == 202, render_resp.text
    queued = render_resp.json()
    job_id = queued["job_id"]
    assert queued["status"] == "queued"
    assert queued["poll_url"] == f"/api/renders/{job_id}"

    # Compatible with GET /api/renders/{job_id}
    poll_resp = client.get(f"/api/renders/{job_id}")
    assert poll_resp.status_code == 200
    assert poll_resp.json()["id"] == job_id
    assert poll_resp.json()["job_type"] == "edit_render"

    # Path traversal outside workspace rejected
    bad_resp = client.post(
        "/api/edits",
        json={"source_paths": ["../../Windows/System32/evil.mp4"]},
    )
    assert bad_resp.status_code == 422


class _InMemoryCredStore(CredentialStore):
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    @property
    def backend_name(self) -> str:
        return "memory"

    def get_secret(self, provider_id: str) -> SecretStr | None:
        v = self._data.get(provider_id)
        return SecretStr(v) if v else None

    def set_secret(self, provider_id: str, secret: str) -> None:
        self._data[provider_id] = secret

    def delete_secret(self, provider_id: str) -> bool:
        return self._data.pop(provider_id, None) is not None


def test_filtergraph_blur_background_and_logo_watermark():
    seg = EditSegment(id="s1", source_path="clips/wide.mp4", start_ms=0, end_ms=3000, order=0)
    proj = EditProject(
        segments=[seg],
        framing=EditFraming(
            aspect_ratio=EditAspectRatio.VERTICAL_9_16,
            fit_mode=EditFitMode.FIT,
            blur_background=True,
            logo_path="assets/logo.png",
            logo_position=LogoPosition.TOP_RIGHT,
            logo_scale=0.15,
            logo_opacity=0.8,
        ),
    )
    out_cfg = build_edit_output_config(proj, EditRenderMode.FINAL)
    fg, v_map, _ = build_edit_filter_complex(
        proj.active_segments(),
        input_index_by_source={"clips/wide.mp4": 0},
        source_has_audio={"clips/wide.mp4": True},
        output=out_cfg,
        framing=proj.framing,
        audio=proj.audio,
        logo_input_idx=1,
    )
    assert "boxblur=20:5" in fg
    assert "overlay=(W-w)/2:(H-h)/2" in fg
    assert "colorchannelmixer=aa=0.80[vlogo]" in fg
    assert "[v0][vlogo]overlay=W-w-" in fg
    assert v_map == "[vmark]"


def test_templates_batch_render_openai_key_guard_and_auto_captions(tmp_path: Path):
    import json

    settings = _make_settings(tmp_path)
    clip = settings.storage_root / "clip1.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    def _fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, str]:
        if "/models" in url and "openai" in url:
            return (
                200,
                json.dumps({"data": [{"id": "gpt-4o-mini"}, {"id": "gpt-4o"}, {"id": "tts-1"}]}),
            )
        return (200, json.dumps({"models": []}))

    def _fake_post(
        url: str, body: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, str]:
        return (
            200,
            json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "hook_title": "Mẹo chốt đơn cực nhanh!",
                                        "captions": [
                                            {
                                                "start_ms": 0,
                                                "end_ms": 1800,
                                                "text": "Chào bạn đến với KaaS.",
                                            }
                                        ],
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50},
                }
            ),
        )

    app = create_app(
        settings=settings,
        credential_store=_InMemoryCredStore(),
        gemini_transport=_fake_post,
        gemini_get_transport=_fake_get,
        start_worker=False,
    )
    client = TestClient(app)

    # Key mismatch guard: sk-... rejected on gemini, AIza... rejected on openai
    bad_gem = client.put("/api/providers/gemini/credential", json={"api_key": "sk-test-123456789"})
    assert bad_gem.status_code == 422
    bad_oai = client.put(
        "/api/providers/openai/credential", json={"api_key": "AIzaSyTestKey123456789"}
    )
    assert bad_oai.status_code == 422

    # Valid OpenAI key auto-discovers models immediately on save
    ok_oai = client.put(
        "/api/providers/openai/credential", json={"api_key": "sk-proj-valid-test-key"}
    )
    assert ok_oai.status_code == 200, ok_oai.text
    assert ok_oai.json()["discovered_count"] == 3

    # Create Reusable Render Template
    tpl_resp = client.post(
        "/api/edit-templates",
        json={
            "name": "TikTok Blur Template",
            "framing": {"aspect_ratio": "9:16", "fit_mode": "fit", "blur_background": True},
            "audio": {"clip_volume": 1.0, "bgm_volume": 0.15, "voice_volume": 1.0},
            "hook_title_default": "XEM NGAY ĐỪNG BỎ LỠ",
        },
    )
    assert tpl_resp.status_code == 201, tpl_resp.text
    tpl_id = tpl_resp.json()["id"]
    assert client.get("/api/edit-templates").json()["count"] == 1

    # Create 2 edit projects & run AI auto-captions on the first
    e1 = client.post(
        "/api/edits",
        json={"title": "Clip 1", "segments": [{"source_path": str(clip), "end_ms": 3000}]},
    ).json()["id"]
    e2 = client.post(
        "/api/edits",
        json={"title": "Clip 2", "segments": [{"source_path": str(clip), "end_ms": 3000}]},
    ).json()["id"]

    cap_resp = client.post(
        f"/api/edits/{e1}/auto-captions",
        json={"topic_hint": "review sản phẩm", "provider": "openai"},
    )
    assert cap_resp.status_code == 200, cap_resp.text
    assert cap_resp.json()["hook_title"] == "Mẹo chốt đơn cực nhanh!"
    assert len(cap_resp.json()["captions"]) == 1

    # Batch render both with template applied -> 202
    batch_resp = client.post(
        "/api/edits/batch-render",
        json={"edit_ids": [e1, e2], "template_id": tpl_id, "mode": "final"},
    )
    assert batch_resp.status_code == 202, batch_resp.text
    assert batch_resp.json()["count"] == 2
    assert client.get(f"/api/edits/{e2}").json()["framing"]["blur_background"] is True


def test_gemini_vision_enriches_style_profile_render_template(tmp_path: Path):
    import json

    sheet = tmp_path / "contact_sheet.jpg"
    sheet.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
    base_profile = StyleProfile(name="Style — Demo", recommended_aspect_ratio="9:16")

    def _fake_vision(
        url: str, body: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, str]:
        return (
            200,
            json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "visual_direction": "Bố cục dọc nổi bật chủ thể",
                                                "lighting_direction": "Ánh sáng ấm tương phản",
                                                "camera_language": "Cắt nhanh trung cận",
                                                "subtitle_design": "Chữ trắng viền đen dưới khung",
                                                "hook_title_suggestion": "BÍ QUYẾT BÁN CHẠY",
                                                "blur_background": True,
                                                "fit_mode": "fit",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
        )

    enriched = enrich_style_profile_with_gemini_vision(
        base_profile,
        sheet,
        api_key=SecretStr("AIzaFakeKeyForUnitTest"),
        transport=_fake_vision,
    )
    assert enriched.analysis_mode == "gemini_assisted"
    assert enriched.render_template["blur_background"] is True
    assert enriched.render_template["hook_title_suggestion"] == "BÍ QUYẾT BÁN CHẠY"


# -------------------- 5. Real FFmpeg Integration Test --------------------


@pytest.mark.integration
def test_editor_real_ffmpeg_split_trim_speed_vietnamese_caption_1080p(tmp_path: Path):
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        pytest.skip("FFmpeg / ffprobe not installed on PATH")

    settings = _make_settings(tmp_path)
    source_mp4 = settings.storage_root / "synthetic_5s.mp4"

    # Generate a real 5-second synthetic 1280x720 MP4 with 440Hz audio via FFmpeg (no shell=True)
    gen_cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=30:duration=5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=5",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(source_mp4),
    ]
    proc = subprocess.run(gen_cmd, capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 0, f"Synthetic MP4 generation failed: {proc.stderr}"

    rel_source = source_mp4.relative_to(settings.home.resolve()).as_posix()
    initial = [EditSegment(id="seg_main", source_path=rel_source, start_ms=0, end_ms=5000)]

    # Split into 2 segments at 2500ms, trim & speed up both segments
    parts = split_segment_at(initial, "seg_main", 2500)
    parts[0] = parts[0].model_copy(update={"start_ms": 500, "end_ms": 2500, "speed": 1.25})
    parts[1] = parts[1].model_copy(update={"start_ms": 2500, "end_ms": 4500, "speed": 1.25})

    # Also generate a tiny real PNG watermark via FFmpeg to verify blur + watermark end-to-end
    logo_png = settings.storage_root / "watermark.png"
    logo_cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=cyan:s=120x60:d=1",
        "-frames:v",
        "1",
        str(logo_png),
    ]
    logo_proc = subprocess.run(logo_cmd, capture_output=True, text=True, check=False, timeout=30)
    assert logo_proc.returncode == 0, f"Logo PNG generation failed: {logo_proc.stderr}"
    rel_logo = logo_png.relative_to(settings.home.resolve()).as_posix()

    project = EditProject(
        title="Integration Rough-Cut",
        segments=parts,
        hook_title="Mẹo hay mỗi ngày: Chốt đơn siêu tốc!",
        captions=[
            EditCaption(start_ms=0, end_ms=1500, text="Xin chào Việt Nam! Kiểm tra phụ đề."),
            EditCaption(start_ms=1600, end_ms=3000, text="Tốc độ 1.25x và xuất chuẩn 1080p."),
        ],
        framing=EditFraming(
            aspect_ratio=EditAspectRatio.VERTICAL_9_16,
            fit_mode=EditFitMode.FIT,
            blur_background=True,
            logo_path=rel_logo,
            logo_position=LogoPosition.TOP_RIGHT,
            logo_opacity=0.85,
        ),
    )

    out_path = settings.exports_dir / "edited_final_1080p.mp4"
    result = render_edit_project(
        project,
        settings,
        mode=EditRenderMode.FINAL,
        output_path=out_path,
        encoder_preference=VideoEncoderPreference.CPU,
    )

    assert result.output_path.is_file()
    probe = probe_video(result.output_path, ffprobe_path=ffprobe_bin)
    assert probe.width == 1080
    assert probe.height == 1920
    assert probe.video_codec.lower() == "h264"
    assert probe.audio_codec is not None and probe.audio_codec.lower() == "aac"
    # 4.0s trimmed / 1.25x speed ~= 3.2s
    assert 2.6 <= probe.duration <= 3.8
