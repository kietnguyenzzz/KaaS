"""Real FFprobe + FFmpeg Reference Video Analyzer and Style Profile synthesizer.

Separates verified technical facts (ffprobe streams, sampled pixel luminance/colors,
FFmpeg scene cuts) from creative interpretation. Never claims to fine-tune or train models.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from kaytiee.core.errors import VideoInputError
from kaytiee.modules.reference.schemas import (
    ExtractedFrameInfo,
    ReferenceVideoMetadata,
    ReferenceVideoRecord,
    StyleProfile,
)
from kaytiee.providers.ai.gemini import HttpTransport, _default_urllib_transport
from kaytiee.services.environment import Runner, run_command

_SCDET_TIME_RE = re.compile(r"lavfi\.scd\.time:\s*([0-9]+(?:\.[0-9]+)?)")
_MAX_REFERENCE_DURATION = 1800.0  # 30 minutes safety ceiling


def _parse_fps(raw_rate: str | None) -> float:
    if not raw_rate:
        return 24.0
    if "/" in raw_rate:
        num_s, den_s = raw_rate.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0 and num > 0:
                return round(num / den, 2)
        except ValueError:
            return 24.0
    try:
        val = float(raw_rate)
        return round(val, 2) if val > 0 else 24.0
    except ValueError:
        return 24.0


def _classify_aspect_ratio(width: int, height: int) -> str:
    ratio = width / max(height, 1)
    if ratio < 0.75:
        return "9:16"
    if ratio > 1.35:
        return "16:9"
    return "1:1"


def probe_reference_video(
    video_path: Path,
    *,
    ffprobe_path: str = "ffprobe",
    runner: Runner = run_command,
) -> ReferenceVideoMetadata:
    """Validate and extract technical metadata from an uploaded media file via `ffprobe`."""
    if not video_path.is_file():
        raise VideoInputError(f"Reference video file not found: {video_path.name}")
    cmd = [
        ffprobe_path,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    try:
        proc = runner(cmd, 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VideoInputError(f"ffprobe failed to inspect video: {exc}") from exc
    if proc.returncode != 0:
        raise VideoInputError(
            f"Uploaded file is not a valid FFmpeg-readable video (ffprobe exit {proc.returncode})."
        )
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise VideoInputError("ffprobe returned invalid JSON metadata.") from exc

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise VideoInputError("Uploaded file does not contain a valid video stream.")
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width < 16 or height < 16:
        raise VideoInputError("Video resolution is invalid or unreadable.")

    raw_dur = fmt.get("duration") or video_stream.get("duration") or 0
    try:
        duration = round(float(raw_dur), 2)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0.2:
        raise VideoInputError("Reference video duration must be greater than 0.2 seconds.")
    if duration > _MAX_REFERENCE_DURATION:
        raise VideoInputError(
            f"Reference video ({duration:.0f}s) exceeds maximum allowed limit "
            f"({_MAX_REFERENCE_DURATION:.0f}s)."
        )

    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    audio_dur = None
    if audio_stream is not None and audio_stream.get("duration"):
        try:
            audio_dur = round(float(audio_stream["duration"]), 2)
        except (TypeError, ValueError):
            audio_dur = None

    return ReferenceVideoMetadata(
        duration_seconds=duration,
        width=width,
        height=height,
        aspect_ratio=_classify_aspect_ratio(width, height),
        fps=fps,
        video_codec=str(video_stream.get("codec_name") or "unknown"),
        has_audio=audio_stream is not None,
        audio_codec=str(audio_stream.get("codec_name")) if audio_stream else None,
        audio_duration_seconds=audio_dur,
        file_size_bytes=video_path.stat().st_size,
    )


def _sample_rgb_stats(
    video_path: Path, timestamp_s: float, *, ffmpeg_path: str = "ffmpeg"
) -> tuple[float, str]:
    """Decode a tiny 16x16 RGB frame at `timestamp_s` to compute real luma & dominant hex color."""
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-v",
        "error",
        "-ss",
        f"{timestamp_s:.2f}",
        "-i",
        str(video_path),
        "-vframes",
        "1",
        "-vf",
        "scale=16:16:flags=area",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 128.0, "#1f2937"
    raw = proc.stdout
    if proc.returncode != 0 or len(raw) < 3:
        return 128.0, "#1f2937"
    pixels = len(raw) // 3
    r_sum = g_sum = b_sum = 0
    for i in range(0, pixels * 3, 3):
        r_sum += raw[i]
        g_sum += raw[i + 1]
        b_sum += raw[i + 2]
    r_avg = r_sum // pixels
    g_avg = g_sum // pixels
    b_avg = b_sum // pixels
    luma = round(0.299 * r_avg + 0.587 * g_avg + 0.114 * b_avg, 1)
    return luma, f"#{r_avg:02x}{g_avg:02x}{b_avg:02x}"


def _detect_scene_cuts(video_path: Path, *, ffmpeg_path: str = "ffmpeg", runner: Runner) -> int:
    """Count visual shot cuts using FFmpeg `scdet` filter."""
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-i",
        str(video_path),
        "-vf",
        "scdet=threshold=14",
        "-an",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = runner(cmd, 45)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    stderr = proc.stderr or ""
    return len(_SCDET_TIME_RE.findall(stderr))


def analyze_reference_video(
    record: ReferenceVideoRecord,
    *,
    video_path: Path,
    work_dir: Path,
    storage_root: Path,
    ffmpeg_path: str = "ffmpeg",
    runner: Runner = run_command,
) -> ReferenceVideoRecord:
    """Extract representative frames, 3x2 contact sheet, thumbnail, color mood & shot pacing."""
    frames_dir = work_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    dur = record.metadata.duration_seconds
    sample_count = 6
    ratios = [0.08, 0.24, 0.40, 0.56, 0.72, 0.88]
    timestamps = [round(max(0.05, min(dur - 0.05, dur * r)), 2) for r in ratios[:sample_count]]

    extracted: list[ExtractedFrameInfo] = []
    palette: list[str] = []
    lumas: list[float] = []

    for idx, ts in enumerate(timestamps, start=1):
        fname = f"frame_{idx:02d}.jpg"
        out_jpg = frames_dir / fname
        cmd = [
            ffmpeg_path,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(video_path),
            "-vframes",
            "1",
            "-q:v",
            "4",
            str(out_jpg),
        ]
        try:
            proc = runner(cmd, 20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and out_jpg.is_file():
            luma, dom_hex = _sample_rgb_stats(video_path, ts, ffmpeg_path=ffmpeg_path)
            lumas.append(luma)
            if dom_hex not in palette:
                palette.append(dom_hex)
            extracted.append(
                ExtractedFrameInfo(
                    index=idx,
                    timestamp_seconds=ts,
                    filename=fname,
                    mean_luma=luma,
                    dominant_hex=dom_hex,
                )
            )

    thumb_path = work_dir / "thumb.jpg"
    if extracted:
        mid_frame = frames_dir / extracted[min(1, len(extracted) - 1)].filename
        thumb_path.write_bytes(mid_frame.read_bytes())

    # Build a 3x2 contact sheet directly via FFmpeg tile filter.
    sheet_path = work_dir / "contact_sheet.jpg"
    sheet_rel: str | None = None
    if len(extracted) >= 2:
        sheet_cmd = [
            ffmpeg_path,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-i",
            str(frames_dir / "frame_%02d.jpg"),
            "-vf",
            "scale=360:-1,tile=3x2:padding=6:margin=6:color=0x111419",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(sheet_path),
        ]
        try:
            sproc = runner(sheet_cmd, 25)
            if sproc.returncode == 0 and sheet_path.is_file():
                sheet_rel = sheet_path.resolve().relative_to(storage_root.resolve()).as_posix()
        except (OSError, subprocess.TimeoutExpired):
            sheet_rel = None

    cuts = _detect_scene_cuts(video_path, ffmpeg_path=ffmpeg_path, runner=runner)
    estimated_shots = max(1, cuts + 1)
    avg_shot = round(dur / estimated_shots, 2)
    if avg_shot < 3.5:
        pacing = "fast"
    elif avg_shot <= 7.0:
        pacing = "balanced"
    else:
        pacing = "cinematic_slow"

    avg_luma = sum(lumas) / len(lumas) if lumas else 128.0
    if avg_luma < 72:
        lighting = "dark_atmospheric"
    elif avg_luma < 140:
        lighting = "cinematic_balanced"
    else:
        lighting = "bright_clean"

    thumb_rel = (
        thumb_path.resolve().relative_to(storage_root.resolve()).as_posix()
        if thumb_path.is_file()
        else record.thumbnail_rel_path
    )
    return record.model_copy(
        update={
            "thumbnail_rel_path": thumb_rel,
            "contact_sheet_rel_path": sheet_rel,
            "frames": extracted,
            "detected_scene_cuts": cuts,
            "avg_shot_seconds": avg_shot,
            "color_palette": palette[:6],
            "lighting_mood": lighting,
            "pacing_label": pacing,
            "analysis_status": "analyzed",
            "analyzed_at": datetime.now(UTC),
        }
    )


def build_style_profile_from_record(
    record: ReferenceVideoRecord,
    *,
    profile_name: str | None = None,
) -> StyleProfile:
    """Synthesize a reusable Style Profile strictly separating extracted facts from guidance."""
    meta = record.metadata
    palette_str = ", ".join(record.color_palette) if record.color_palette else "#111419, #6366f1"

    lighting_map = {
        "dark_atmospheric": (
            "Ánh sáng tối có chiều sâu, độ tương phản cao, bóng đổ rõ nét và không khí kịch tính."
        ),
        "cinematic_balanced": (
            "Ánh sáng điện ảnh cân bằng, tách bạch chủ thể và hậu cảnh bằng điểm sáng phụ."
        ),
        "bright_clean": (
            "Ánh sáng sáng rõ, nền sạch, độ tương phản cao giúp dễ đọc thông tin và minh họa."
        ),
    }
    pacing_map = {
        "fast": (
            f"Nhịp dựng nhanh (~{record.avg_shot_seconds or 3.0}s/cảnh), "
            "cắt cảnh liên tục giữ nhịp chú ý."
        ),
        "balanced": (
            f"Nhịp dựng cân bằng (~{record.avg_shot_seconds or 5.0}s/cảnh), rõ ràng từng ý chính."
        ),
        "cinematic_slow": (
            f"Nhịp dựng chậm rãi có chủ đích (~{record.avg_shot_seconds or 8.0}s/cảnh), "
            "ưu tiên cảm xúc và bối cảnh."
        ),
    }
    rec_style = (
        "stickman_storytelling"
        if record.lighting_mood == "dark_atmospheric"
        else ("2d_cartoon" if meta.aspect_ratio == "16:9" else "stickman_explainer")
    )

    visual_dir = (
        f"Bố cục {meta.aspect_ratio} ({meta.width}x{meta.height}), "
        f"bảng màu chủ đạo [{palette_str}], tông sáng '{record.lighting_mood}'. "
        "Không sao chép nhân vật hay tài sản có bản quyền."
    )
    lighting_dir = lighting_map.get(record.lighting_mood, lighting_map["cinematic_balanced"])
    scene_pacing = pacing_map.get(record.pacing_label, pacing_map["balanced"])
    camera_lang = (
        "Kết hợp cận cảnh biểu cảm nhân vật, trung cảnh hành động và zoom/pan nhẹ dẫn mắt."
        if record.pacing_label != "cinematic_slow"
        else "Chuyển động máy quay chậm, giữ khung hình ổn định để nhấn mạnh không khí."
    )
    subtitle_design = (
        "Phụ đề vùng an toàn lower-third, cỡ chữ vừa dễ đọc, viền tối rõ nét trên mọi nền."
    )
    audio_dir = (
        f"Âm thanh chuẩn ({meta.audio_codec or 'AAC'}), "
        "lời thoại dẫn dắt tự nhiên kết hợp khoảng nghỉ."
        if meta.has_audio
        else "Nhấn mạnh dẫn truyện bằng hình ảnh và bổ sung giọng đọc mới phù hợp kịch bản."
    )
    story_struct = (
        "Mở đầu bằng Hook trong 3 giây đầu → Bối cảnh → Phát triển tình tiết theo từng cảnh → "
        "Cao trào / Bài học cốt lõi → Kết thúc gọn."
    )

    reusable_prompt = (
        f"[STYLE PROFILE — TỔNG HỢP TỪ VIDEO THAM CHIẾU (KHÔNG PHẢI HUẤN LUYỆN MODEL)]\n"
        f"- Visual & Palette: {visual_dir}\n"
        f"- Lighting: {lighting_dir}\n"
        f"- Pacing: {scene_pacing}\n"
        f"- Camera: {camera_lang}\n"
        f"- Storytelling: {story_struct}\n"
        f"- Originality Rule: Tạo nhân vật và bối cảnh hoàn toàn gốc, "
        "lấy cảm hứng từ nhịp dựng và không khí."
    )

    return StyleProfile(
        name=profile_name or f"Style — {record.name}",
        description=(
            f"Hồ sơ phong cách tổng hợp từ video tham chiếu '{record.original_filename}' "
            f"({meta.duration_seconds}s, {meta.width}x{meta.height}, {meta.aspect_ratio})."
        ),
        reference_id=record.id,
        source_filename=record.original_filename,
        analysis_mode="offline_technical",
        extracted_facts={
            "duration_seconds": meta.duration_seconds,
            "resolution": f"{meta.width}x{meta.height}",
            "aspect_ratio": meta.aspect_ratio,
            "fps": meta.fps,
            "video_codec": meta.video_codec,
            "has_audio": meta.has_audio,
            "audio_codec": meta.audio_codec,
            "detected_scene_cuts": record.detected_scene_cuts,
            "avg_shot_seconds": record.avg_shot_seconds,
            "sampled_frames": len(record.frames),
            "dominant_palette": record.color_palette,
            "lighting_mood": record.lighting_mood,
            "pacing_label": record.pacing_label,
        },
        visual_direction=visual_dir,
        character_direction=(
            "Nhân vật gốc đồng nhất ngoại hình, biểu cảm rõ theo cảm xúc từng cảnh."
        ),
        environment_direction=(
            "Bối cảnh có chiều sâu, ánh sáng đồng bộ bảng màu tham chiếu và tách chủ thể rõ."
        ),
        lighting_direction=lighting_dir,
        camera_language=camera_lang,
        motion_direction=(
            "Chuyển động tự nhiên theo nhịp cắt cảnh, tránh ảnh tĩnh kéo dài đơn điệu."
        ),
        scene_pacing=scene_pacing,
        subtitle_design=subtitle_design,
        audio_direction=audio_dir,
        storytelling_structure=story_struct,
        transition_preferences="Cut gọn theo nhịp lời thoại; fade nhẹ khi đổi bối cảnh lớn.",
        recommended_aspect_ratio=meta.aspect_ratio,
        recommended_fps=max(12, min(60, round(meta.fps))),
        recommended_video_style=rec_style,
        render_template={
            "aspect_ratio": meta.aspect_ratio
            if meta.aspect_ratio in {"9:16", "16:9", "1:1"}
            else "9:16",
            "fit_mode": "fit",
            "blur_background": meta.aspect_ratio == "16:9",
            "bgm_volume": 0.15,
            "recommended_speed": 1.1 if record.pacing_label == "fast" else 1.0,
            "lighting_mood": record.lighting_mood,
            "color_palette": record.color_palette[:4],
        },
        reusable_prompt_instructions=reusable_prompt,
    )


def enrich_style_profile_with_gemini_vision(
    profile: StyleProfile,
    contact_sheet_path: Path | None,
    *,
    api_key: SecretStr | None,
    model: str = "gemini-2.5-flash",
    base_url: str = "https://generativelanguage.googleapis.com/v1",
    timeout_seconds: float = 25.0,
    transport: HttpTransport = _default_urllib_transport,
) -> StyleProfile:
    """Optionally enrich a `StyleProfile` by sending its contact sheet to Gemini Vision.

    Falls back gracefully to the existing offline technical profile if no key is configured
    or if the remote API call fails.
    """
    if api_key is None or not api_key.get_secret_value().strip():
        return profile
    if contact_sheet_path is None or not contact_sheet_path.is_file():
        return profile

    raw_bytes = contact_sheet_path.read_bytes()
    if not raw_bytes or len(raw_bytes) > 6 * 1024 * 1024:
        return profile

    b64_img = base64.b64encode(raw_bytes).decode("ascii")
    prompt = (
        "Bạn là đạo diễn dựng video ngắn chuyên nghiệp. Hãy quan sát lưới ảnh contact sheet "
        "từ video tham chiếu này và trả về DUY NHẤT một JSON object hợp lệ với các khóa:\n"
        "- visual_direction (string, tiếng Việt, mô tả bố cục & phong cách hình ảnh)\n"
        "- lighting_direction (string, tiếng Việt)\n"
        "- camera_language (string, tiếng Việt)\n"
        "- subtitle_design (string, tiếng Việt, vị trí/kiểu chữ nếu thấy)\n"
        "- hook_title_suggestion (string, tiếng Việt, gợi ý mẫu hook ngắn)\n"
        "- blur_background (boolean, true nếu video dùng nền mờ blur)\n"
        "- fit_mode ('fit' hoặc 'fill')\n"
        "Không sao chép tên thương hiệu hay nội dung bản quyền."
    )
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}},
                ],
            }
        ],
        "generationConfig": {"temperature": 0.3},
    }
    clean_model = model.removeprefix("models/")
    url = f"{base_url.rstrip('/')}/models/{clean_model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key.get_secret_value().strip(),
    }
    try:
        status, body = transport(
            url, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers, timeout_seconds
        )
        if status >= 400:
            return profile
        resp = json.loads(body)
        parts = resp["candidates"][0]["content"]["parts"]
        text = "".join(str(p.get("text") or "") for p in parts).strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL)
        parsed: dict[str, Any] = json.loads(text)
        if not isinstance(parsed, dict):
            return profile
    except Exception:
        return profile

    merged_tpl = dict(profile.render_template)
    if isinstance(parsed.get("blur_background"), bool):
        merged_tpl["blur_background"] = parsed["blur_background"]
    if parsed.get("fit_mode") in {"fit", "fill"}:
        merged_tpl["fit_mode"] = parsed["fit_mode"]
    if parsed.get("hook_title_suggestion"):
        merged_tpl["hook_title_suggestion"] = str(parsed["hook_title_suggestion"])[:160]

    visual_dir = str(parsed.get("visual_direction") or profile.visual_direction)[:600]
    lighting_dir = str(parsed.get("lighting_direction") or profile.lighting_direction)[:600]
    camera_lang = str(parsed.get("camera_language") or profile.camera_language)[:600]
    subtitle_des = str(parsed.get("subtitle_design") or profile.subtitle_design)[:400]
    reusable_prompt = (
        f"[STYLE PROFILE — GEMINI VISION + FFMPEG ANALYSIS]\n"
        f"- Visual: {visual_dir}\n"
        f"- Lighting: {lighting_dir}\n"
        f"- Camera: {camera_lang}\n"
        f"- Subtitles: {subtitle_des}\n"
        f"- Pacing: {profile.scene_pacing}\n"
        f"- Originality Rule: Sáng tạo nội dung gốc theo đúng bố cục và nhịp dựng tham chiếu."
    )
    return profile.model_copy(
        update={
            "analysis_mode": "gemini_assisted",
            "visual_direction": visual_dir,
            "lighting_direction": lighting_dir,
            "camera_language": camera_lang,
            "subtitle_design": subtitle_des,
            "render_template": merged_tpl,
            "reusable_prompt_instructions": reusable_prompt[:2500],
            "updated_at": datetime.now(UTC),
        }
    )
