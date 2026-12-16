"""Provider-agnostic Video Clip Generation (FFmpeg Motion & Gemini Omni 1.2 Flash).

Supports two interchangeable tiers behind one `VideoProvider` interface:
- `FFmpegMotionVideoProvider`: Zero-API-cost smooth 2D camera motion (`zoompan`) on AI keyframes.
- `GeminiOmniVideoProvider`: Real AI animation (`gemini-omni-1.2-flash`) using first-frame,
  optional last-frame interpolation, and up to 6 character reference images over Interactions API.
"""

from __future__ import annotations

import base64
import json
import shutil
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, SecretStr

from kaytiee.core.errors import (
    AIAuthError,
    AINetworkError,
    AIRateLimitError,
    AIResponseError,
    FFmpegRenderError,
)
from kaytiee.core.logging import get_logger
from kaytiee.modules.animation.schemas import CameraMove
from kaytiee.providers.ai.gemini import (
    HttpGetTransport,
    HttpTransport,
    _default_urllib_get_transport,
    _default_urllib_transport,
    _extract_google_error_message,
    _sanitize_with_secret,
    _validate_base_url,
)
from kaytiee.providers.media.image import MAX_REFERENCE_IMAGES, _guess_image_mime
from kaytiee.services.environment import run_command

log = get_logger("media.video")

OMNI_MIN_DURATION = 3
OMNI_MAX_DURATION = 15
OMNI_MAX_TWO_FRAME_DURATION = 10

BinaryDownloadTransport = Callable[[str, dict[str, str], float], bytes]


def _default_binary_download(url: str, headers: dict[str, str], timeout: float) -> bytes:
    _validate_base_url(url)
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return bytes(resp.read())


class VideoClipRequest(BaseModel):
    """Framework-independent request to animate a single storyboard shot into a video clip."""

    prompt: str = Field(min_length=1, max_length=4000)
    first_frame_path: Path | None = None
    last_frame_path: Path | None = None
    reference_image_paths: list[Path] = Field(default_factory=list, max_length=MAX_REFERENCE_IMAGES)
    duration_seconds: float = Field(default=4.0, ge=1.5, le=15.0)
    aspect_ratio: str = Field(default="9:16", pattern=r"^(9:16|16:9|1:1)$")
    resolution: str = Field(default="720p", pattern=r"^(360p|720p|1080p|4k)$")
    camera: CameraMove = CameraMove.ZOOM_IN
    width: int = Field(default=1080, ge=240, le=3840)
    height: int = Field(default=1920, ge=240, le=3840)
    fps: int = Field(default=24, ge=12, le=60)


class VideoClipResult(BaseModel):
    """Metadata for a generated per-scene video clip saved on disk."""

    clip_path: Path
    provider: str
    model: str
    duration_seconds: float
    size_bytes: int = 0


class VideoProvider(ABC):
    """Abstract interface for interchangeable per-scene video clip generators."""

    @property
    @abstractmethod
    def provider_name(self) -> str: ...

    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @property
    def supports_reference_images(self) -> bool:
        return False

    @abstractmethod
    def generate_clip(
        self,
        request: VideoClipRequest,
        target_path: Path,
    ) -> VideoClipResult:
        """Render or generate a video clip for `request` and persist it at `target_path`."""


def build_motion_zoompan_filter(
    *,
    width: int,
    height: int,
    fps: int,
    duration_seconds: float,
    camera: CameraMove,
) -> str:
    """Build a smooth sub-pixel FFmpeg `zoompan` filter for a still 2D keyframe."""
    frames = max(2, round(duration_seconds * fps))
    denom = max(1, frames - 1)
    # Overscale 1.2x (even dimensions) before zoompan for smooth motion without 4K CPU overhead.
    pre_w = ((round(width * 1.2) + 1) // 2) * 2
    pre_h = ((round(height * 1.2) + 1) // 2) * 2

    if camera is CameraMove.ZOOM_IN:
        z_expr = f"1.0+0.12*(on/{denom})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif camera is CameraMove.ZOOM_OUT:
        z_expr = f"1.12-0.12*(on/{denom})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif camera is CameraMove.PAN_LEFT:
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*(1.0-on/{denom})"
        y_expr = "(ih-ih/zoom)/2"
    elif camera is CameraMove.PAN_RIGHT:
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*(on/{denom})"
        y_expr = "(ih-ih/zoom)/2"
    else:
        # Gentle living breathe motion even on STATIC shots so scenes never feel frozen.
        z_expr = f"1.0+0.04*(on/{denom})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    return (
        f"scale={pre_w}:{pre_h}:force_original_aspect_ratio=increase,"
        f"crop={pre_w}:{pre_h},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={width}x{height}:fps={fps},"
        f"setsar=1,format=yuv420p"
    )


class FFmpegMotionVideoProvider(VideoProvider):
    """Tier-2 low-cost motion compositor: animates 2D keyframes via FFmpeg `zoompan`."""

    def __init__(self, *, ffmpeg_path: str = "ffmpeg") -> None:
        self._ffmpeg_path = ffmpeg_path

    @property
    def provider_name(self) -> str:
        return "ffmpeg_motion"

    @property
    def model_name(self) -> str:
        return "ffmpeg-zoompan-v1"

    def generate_clip(
        self,
        request: VideoClipRequest,
        target_path: Path,
    ) -> VideoClipResult:
        if request.first_frame_path is None or not request.first_frame_path.is_file():
            raise FFmpegRenderError(
                "FFmpegMotionVideoProvider requires an existing `first_frame_path` image."
            )
        ffmpeg_bin = shutil.which(self._ffmpeg_path)
        if not ffmpeg_bin:
            raise FFmpegRenderError("FFmpeg executable not found on PATH.")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        vf = build_motion_zoompan_filter(
            width=request.width,
            height=request.height,
            fps=request.fps,
            duration_seconds=request.duration_seconds,
            camera=request.camera,
        )
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-y",
            "-v",
            "error",
            "-i",
            str(request.first_frame_path),
            "-vf",
            vf,
            "-t",
            f"{request.duration_seconds:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(target_path),
        ]
        proc = run_command(cmd, 180)
        if proc.returncode != 0 or not target_path.is_file():
            raise FFmpegRenderError(
                f"FFmpeg motion clip generation failed (exit {proc.returncode}): "
                f"{proc.stderr.strip()}"
            )
        return VideoClipResult(
            clip_path=target_path,
            provider=self.provider_name,
            model=self.model_name,
            duration_seconds=request.duration_seconds,
            size_bytes=target_path.stat().st_size,
        )


def _normalize_omni_duration(duration_seconds: float, *, has_two_frames: bool) -> int:
    """Clamp requested shot duration to valid `gemini-omni-1.2-flash` integer seconds."""
    max_s = OMNI_MAX_TWO_FRAME_DURATION if has_two_frames else OMNI_MAX_DURATION
    rounded = round(duration_seconds)
    return max(OMNI_MIN_DURATION, min(max_s, rounded))


def _extract_video_from_interaction(payload: dict[str, Any]) -> tuple[bytes | None, str | None]:
    """Return `(inline_bytes, download_uri)` from a Gemini Omni Interactions response."""
    containers: list[list[dict[str, Any]]] = []
    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and step.get("type") == "model_output":
                content = step.get("content")
                if isinstance(content, list):
                    containers.append(content)
    outputs = payload.get("outputs")
    if isinstance(outputs, list):
        containers.append(outputs)

    for items in containers:
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "video":
                continue
            if item.get("data"):
                return base64.b64decode(str(item["data"])), None
            if item.get("uri"):
                return None, str(item["uri"])
    raise AIResponseError("Gemini Omni video response did not contain a video output or URI.")


def _is_veo_video_model(model_id: str) -> bool:
    return "veo" in model_id.lower()


def _extract_veo_video_from_operation(payload: dict[str, Any]) -> tuple[bytes | None, str | None]:
    """Extract video bytes or download URI from a completed Veo long-running operation."""
    resp = payload.get("response") or {}
    gvr = resp.get("generateVideoResponse") or {}
    samples = gvr.get("generatedSamples") or resp.get("videos") or []
    if isinstance(samples, list):
        for item in samples:
            if not isinstance(item, dict):
                continue
            vid = item.get("video") if isinstance(item.get("video"), dict) else item
            if isinstance(vid, dict):
                if vid.get("bytesBase64Encoded"):
                    return base64.b64decode(str(vid["bytesBase64Encoded"])), None
                if vid.get("uri"):
                    return None, str(vid["uri"])
    raise AIResponseError("Gemini Veo operation completed without a video output or URI.")


class GeminiOmniVideoProvider(VideoProvider):
    """Tier-1 real AI animation using `gemini-omni-1.2-flash` over the Interactions REST API.

    Supports:
    - First-frame-to-video (`3s`-`15s`)
    - First-and-last-frame keyframe transitions (`3s`-`10s`)
    - Up to 6 character/style reference images for consistent 2D animation
    - Native `9:16` / `16:9` aspect ratios and `360p` / `720p` / `1080p` / `4k` resolutions
    """

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str = "gemini-omni-1.2-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1",
        timeout_seconds: float = 300.0,
        transport: HttpTransport = _default_urllib_transport,
        get_transport: HttpGetTransport = _default_urllib_get_transport,
        downloader: BinaryDownloadTransport = _default_binary_download,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
        if not raw_key:
            raise AIAuthError(
                "Gemini API key is missing for Omni video generation. "
                "Set KAYTIEE_GEMINI_API_KEY in .env."
            )
        self._api_key = SecretStr(raw_key)
        self._model = model.strip()
        self._base_url = _validate_base_url(base_url)
        self._timeout = timeout_seconds
        self._transport = transport
        self._get_transport = get_transport
        self._downloader = downloader
        self._poll_interval = max(0.0, poll_interval_seconds)

    @property
    def provider_name(self) -> str:
        return "gemini_omni_video"

    @property
    def supports_reference_images(self) -> bool:
        return True

    @property
    def model_name(self) -> str:
        return self._model

    def _generate_veo_clip(self, request: VideoClipRequest, target_path: Path) -> VideoClipResult:
        v1beta_base = (
            self._base_url[:-3] + "/v1beta" if self._base_url.endswith("/v1") else self._base_url
        )
        veo_ar = request.aspect_ratio if request.aspect_ratio in {"9:16", "16:9"} else "9:16"
        duration_int = max(5, min(8, round(request.duration_seconds)))
        instance: dict[str, Any] = {"prompt": request.prompt.strip()}
        if request.first_frame_path is not None and request.first_frame_path.is_file():
            instance["image"] = {
                "bytesBase64Encoded": base64.b64encode(
                    request.first_frame_path.read_bytes()
                ).decode("ascii"),
                "mimeType": _guess_image_mime(request.first_frame_path),
            }
        payload: dict[str, Any] = {
            "instances": [instance],
            "parameters": {
                "aspectRatio": veo_ar,
                "durationSeconds": duration_int,
            },
        }
        url = f"{v1beta_base}/models/{self._model}:predictLongRunning"
        secret = self._api_key.get_secret_value()
        headers = {"Content-Type": "application/json", "x-goog-api-key": secret}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            res = self._transport(url, headers, body, self._timeout)
        except urllib.error.URLError as exc:
            raise AINetworkError(
                _sanitize_with_secret(f"Gemini Veo network error: {exc}", secret)
            ) from exc
        if res.status_code in (401, 403):
            raise AIAuthError(
                f"Gemini Veo auth error ({res.status_code}): "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code == 429:
            raise AIRateLimitError(
                f"Gemini Veo rate limited (429): {_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code >= 400:
            raise AIResponseError(
                f"Gemini Veo HTTP {res.status_code}: "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        try:
            op = json.loads(res.body)
        except json.JSONDecodeError as exc:
            raise AIResponseError("Gemini Veo returned invalid JSON.") from exc

        op_name = str(op.get("name") or "").strip()
        deadline = time.monotonic() + self._timeout
        while not op.get("done"):
            if not op_name:
                raise AIResponseError("Gemini Veo operation did not return an operation name.")
            if time.monotonic() >= deadline:
                raise AINetworkError(f"Gemini Veo timed out waiting for operation '{op_name}'.")
            if self._poll_interval > 0:
                time.sleep(self._poll_interval)
            poll_url = f"{v1beta_base}/{op_name.lstrip('/')}"
            poll_res = self._get_transport(
                poll_url, {"Accept": "application/json", "x-goog-api-key": secret}, 30.0
            )
            if poll_res.status_code >= 400:
                raise AIResponseError(
                    f"Gemini Veo poll HTTP {poll_res.status_code}: "
                    f"{_extract_google_error_message(poll_res.body, secret)}"
                )
            op = json.loads(poll_res.body)

        if op.get("error"):
            raise AIResponseError(
                f"Gemini Veo operation failed: {_sanitize_with_secret(str(op['error']), secret)}"
            )

        inline_bytes, download_uri = _extract_veo_video_from_operation(op)
        if inline_bytes is not None:
            video_bytes = inline_bytes
        elif download_uri is not None:
            video_bytes = self._downloader(download_uri, {"x-goog-api-key": secret}, self._timeout)
        else:
            raise AIResponseError("Gemini Veo returned neither video bytes nor URI.")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(video_bytes)
        return VideoClipResult(
            clip_path=target_path,
            provider=self.provider_name,
            model=self._model,
            duration_seconds=float(duration_int),
            size_bytes=len(video_bytes),
        )

    def generate_clip(
        self,
        request: VideoClipRequest,
        target_path: Path,
    ) -> VideoClipResult:
        if _is_veo_video_model(self._model):
            return self._generate_veo_clip(request, target_path)
        has_first = request.first_frame_path is not None and request.first_frame_path.is_file()
        has_last = request.last_frame_path is not None and request.last_frame_path.is_file()
        if has_last and not has_first:
            raise ValueError("`last_frame_path` requires `first_frame_path` for Omni transitions.")

        duration_int = _normalize_omni_duration(
            request.duration_seconds,
            has_two_frames=has_first and has_last,
        )

        input_parts: list[dict[str, Any]] = []
        if has_first and request.first_frame_path is not None:
            input_parts.append(
                {
                    "type": "image",
                    "mime_type": _guess_image_mime(request.first_frame_path),
                    "data": base64.b64encode(request.first_frame_path.read_bytes()).decode("ascii"),
                }
            )
        if has_last and request.last_frame_path is not None:
            input_parts.append(
                {
                    "type": "image",
                    "mime_type": _guess_image_mime(request.last_frame_path),
                    "data": base64.b64encode(request.last_frame_path.read_bytes()).decode("ascii"),
                }
            )

        valid_refs = [
            p for p in request.reference_image_paths[:MAX_REFERENCE_IMAGES] if p.is_file()
        ]
        for ref in valid_refs:
            input_parts.append(
                {
                    "type": "image",
                    "mime_type": _guess_image_mime(ref),
                    "data": base64.b64encode(ref.read_bytes()).decode("ascii"),
                }
            )

        prompt_text = request.prompt.strip()
        if has_first and has_last:
            hint = (
                "Use the first image as the starting frame and the second image as the final frame."
            )
            if "starting frame" not in prompt_text.lower():
                prompt_text = f"{prompt_text.rstrip('.')} . {hint}".replace(" . ", ". ")
        elif has_first:
            first_ref = "the first image" if valid_refs else "this image"
            hint = f"Use {first_ref} as the starting frame."
            if "starting frame" not in prompt_text.lower():
                prompt_text = f"{prompt_text.rstrip('.')}. {hint}"

        input_parts.append({"type": "text", "text": prompt_text})

        # Omni Flash natively supports 9:16 and 16:9; map 1:1 safely to 9:16 before cropping.
        omni_ar = request.aspect_ratio if request.aspect_ratio in {"9:16", "16:9"} else "9:16"
        payload: dict[str, Any] = {
            "model": self._model,
            "input": input_parts,
            "response_format": {
                "type": "video",
                "delivery": "uri",
                "aspect_ratio": omni_ar,
                "resolution": request.resolution,
                "duration": f"{duration_int}s",
            },
        }

        url = f"{self._base_url}/interactions"
        secret = self._api_key.get_secret_value()
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": secret,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        try:
            res = self._transport(url, headers, body, self._timeout)
        except urllib.error.URLError as exc:
            raise AINetworkError(
                _sanitize_with_secret(f"Gemini Omni video network error: {exc}", secret)
            ) from exc

        if res.status_code in (401, 403):
            raise AIAuthError(
                f"Gemini Omni video auth error ({res.status_code}): "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code == 429:
            raise AIRateLimitError(
                f"Gemini Omni video rate limited (429): "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code >= 400:
            raise AIResponseError(
                f"Gemini Omni video HTTP {res.status_code}: "
                f"{_extract_google_error_message(res.body, secret)}"
            )

        try:
            parsed = json.loads(res.body)
        except json.JSONDecodeError as exc:
            raise AIResponseError("Gemini Omni video returned invalid JSON.") from exc

        inline_bytes, download_uri = _extract_video_from_interaction(parsed)
        if inline_bytes is not None:
            video_bytes = inline_bytes
        elif download_uri is not None:
            dl_headers = {"x-goog-api-key": secret}
            try:
                video_bytes = self._downloader(download_uri, dl_headers, self._timeout)
            except urllib.error.URLError as exc:
                raise AINetworkError(
                    _sanitize_with_secret(f"Failed to download Omni video artifact: {exc}", secret)
                ) from exc
        else:
            raise AIResponseError("Gemini Omni video response contained neither bytes nor URI.")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(video_bytes)
        log.info(
            "gemini omni video generated",
            extra={
                "model": self._model,
                "duration_s": duration_int,
                "bytes": len(video_bytes),
            },
        )
        return VideoClipResult(
            clip_path=target_path,
            provider=self.provider_name,
            model=self._model,
            duration_seconds=float(duration_int),
            size_bytes=len(video_bytes),
        )
