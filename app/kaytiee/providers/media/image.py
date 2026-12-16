"""Provider-agnostic 2D Image Generation (Character Identity Lock & Scene Keyframes).

Supports:
- `MockImageProvider`: Zero-cost offline PNG generator (pure Python stdlib, no Pillow required).
- `GeminiImageProvider`: Live Gemini Nano Banana (`gemini-nano-banana-2.1` / `gemini-nano-banana-3`)
  via the Interactions REST API with multi-reference character consistency.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import struct
import urllib.error
import zlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, SecretStr

from kaytiee.core.errors import AIAuthError, AINetworkError, AIRateLimitError, AIResponseError
from kaytiee.core.logging import get_logger
from kaytiee.modules.animation.schemas import CharacterSpec, StoryboardScene
from kaytiee.providers.ai.gemini import (
    HttpTransport,
    _default_urllib_transport,
    _extract_google_error_message,
    _sanitize_with_secret,
    _validate_base_url,
)

log = get_logger("media.image")

MAX_REFERENCE_IMAGES = 6


class ImageGenerationRequest(BaseModel):
    """Framework-independent request for generating a 2D character sheet or scene keyframe."""

    prompt: str = Field(min_length=1, max_length=4000)
    aspect_ratio: str = Field(default="9:16", pattern=r"^(9:16|16:9|1:1|3:4|4:3)$")
    reference_image_paths: list[Path] = Field(default_factory=list, max_length=MAX_REFERENCE_IMAGES)
    image_size: str | None = Field(default=None, pattern=r"^(1K|2K|4K)$")


class ImageGenerationResult(BaseModel):
    """Metadata for a generated PNG/JPEG image persisted on disk."""

    image_path: Path
    provider: str
    model: str
    mime_type: str = "image/png"
    width: int | None = None
    height: int | None = None
    size_bytes: int = 0


def _guess_image_mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if mime in {"image/png", "image/jpeg", "image/webp"}:
        return mime
    return "image/png"


def _encode_rgb_png(width: int, height: int, rgb_bytes: bytes) -> bytes:
    """Encode raw RGB24 bytes into a valid PNG using Python stdlib (`zlib` + `struct`)."""
    stride = width * 3
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # PNG filter type 0 (None)
        start = y * stride
        raw_rows.extend(rgb_bytes[start : start + stride])

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def build_character_sheet_prompt(character: CharacterSpec) -> str:
    """Build a reusable 2D Character Reference Sheet prompt for Identity Lock."""
    traits = ", ".join(character.signature_traits) if character.signature_traits else "clean design"
    accessories = (
        ", ".join(a.value for a in character.accessories if a.value != "none")
        if character.accessories
        else "none"
    )
    style_desc = character.custom_style_description or character.visual_style.value.replace(
        "_", " "
    )
    return (
        "2D animation character turnaround & expression reference sheet for an original character "
        f"named '{character.name}' ({character.role}). "
        f"Visual style: {style_desc}, bold clean ink outlines, expressive cartoon eyes and brows, "
        f"appealing silhouette. Species/type: {character.species_type.value}. "
        f"Outfit: {character.outfit_style.value} in color {character.palette.outfit_color}, "
        f"accent {character.palette.accent_color}, accessories: {accessories}. "
        f"Signature traits: {traits}. "
        "Show front view, 3/4 view, and 4 clear facial expressions "
        "(happy, surprised, thinking, serious) on a clean neutral studio background. "
        "No text labels, no watermarks."
    )


def build_scene_keyframe_prompt(
    scene: StoryboardScene,
    character: CharacterSpec,
    *,
    style_hint: str | None = None,
    secondary_character: CharacterSpec | None = None,
    reference_count: int = 0,
) -> str:
    """Build a painterly 2D illustrated scene keyframe prompt bound to the character identity."""
    if scene.visual_prompt and scene.visual_prompt.strip():
        core_action = scene.visual_prompt.strip()
    elif scene.character_action and scene.character_action.strip():
        core_action = (
            f"Character '{character.name}' {scene.character_action.strip()} "
            f"(expression: '{scene.expression.value}')"
        )
    else:
        core_action = (
            f"Character '{character.name}' performing pose '{scene.pose.value}' with "
            f"'{scene.expression.value}' facial expression, illustrating: {scene.narration}"
        )

    env_desc = (
        scene.environment_prompt.strip()
        if scene.environment_prompt and scene.environment_prompt.strip()
        else (
            f"Rich painterly 2D illustrated environment matching "
            f"'{scene.background_theme.value}' mood with atmospheric lighting and depth"
        )
    )
    style_desc = (
        style_hint
        or character.custom_style_description
        or (
            f"{character.visual_style.value.replace('_', ' ')}, "
            "expressive 2D cartoon animation still"
        )
    )
    char_desc_anchor = (
        f" Appearance notes: {character.description.strip()}."
        if character.description and character.description.strip()
        else ""
    )
    if reference_count > 1:
        ref_lock_clause = (
            f"Treat all {reference_count} attached reference images as ONE single character "
            f"identity pack for '{character.name}' (strictly preserve the exact face, hair, "
            f"colors, proportions, outfit, and signature accessories across angles)."
            f"{char_desc_anchor}"
        )
    else:
        ref_lock_clause = (
            f"Keep character '{character.name}' strictly consistent with the provided reference "
            f"image (same face, outline weight, colors, hair, proportions, and outfit)."
            f"{char_desc_anchor}"
        )
    sec_part = ""
    if secondary_character is not None:
        sec_part = (
            f" Also include secondary character '{secondary_character.name}' "
            f"({secondary_character.role}, pose '{scene.secondary_pose.value}')."
        )
    return (
        f"Single cinematic 2D animation keyframe in {style_desc}. "
        f"{ref_lock_clause}{sec_part} "
        f"Scene action: {core_action}. "
        f"Environment & lighting: {env_desc}. "
        f"Camera framing: {scene.camera.value.replace('_', ' ')}, "
        "leave clean headroom at the top 18% and breathing room at the bottom 22% for subtitles. "
        "No text, no captions, no speech bubbles, no watermarks."
    )


class ImageProvider(ABC):
    """Abstract interface for interchangeable 2D image generation providers."""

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
    def generate_image(
        self,
        request: ImageGenerationRequest,
        target_path: Path,
    ) -> ImageGenerationResult:
        """Generate an image for `request` and write it to `target_path`."""


class MockImageProvider(ImageProvider):
    """Offline deterministic PNG generator for zero-cost testing and local prototyping."""

    @property
    def provider_name(self) -> str:
        return "mock_image"

    @property
    def model_name(self) -> str:
        return "mock-keyframe-v1"

    def generate_image(
        self,
        request: ImageGenerationRequest,
        target_path: Path,
    ) -> ImageGenerationResult:
        dims = {"9:16": (540, 960), "16:9": (960, 540), "1:1": (540, 540)}.get(
            request.aspect_ratio, (540, 960)
        )
        w, h = dims
        seed = sum(ord(ch) for ch in request.prompt) % 360
        top_r, top_g, top_b = (
            30 + (seed * 3) % 70,
            40 + (seed * 5) % 80,
            70 + (seed * 7) % 100,
        )
        bot_r, bot_g, bot_b = (
            min(255, top_r + 65),
            min(255, top_g + 55),
            min(255, top_b + 45),
        )
        buf = bytearray(w * h * 3)
        for y in range(h):
            t = y / max(1, h - 1)
            r = round(top_r + (bot_r - top_r) * t)
            g = round(top_g + (bot_g - top_g) * t)
            b = round(top_b + (bot_b - top_b) * t)
            row = bytes((r, g, b)) * w
            buf[y * w * 3 : (y + 1) * w * 3] = row

        png_bytes = _encode_rgb_png(w, h, bytes(buf))
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(png_bytes)
        return ImageGenerationResult(
            image_path=target_path,
            provider=self.provider_name,
            model=self.model_name,
            mime_type="image/png",
            width=w,
            height=h,
            size_bytes=len(png_bytes),
        )


def _extract_image_from_generate_content(payload: dict[str, Any]) -> tuple[bytes, str]:
    """Extract generated image bytes and MIME from Gemini `generateContent` response."""
    candidates = payload.get("candidates")
    if isinstance(candidates, list):
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            content = cand.get("content")
            if not isinstance(content, dict):
                continue
            parts = content.get("parts")
            if not isinstance(parts, list):
                continue
            for part in parts:
                if not isinstance(part, dict):
                    continue
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    raw = base64.b64decode(str(inline["data"]))
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
                    return raw, mime
    raise AIResponseError(
        "Gemini generateContent image response did not contain an output image payload."
    )


def _uses_interactions_image_api(model_id: str) -> bool:
    """Interactions API image endpoint is used for Nano Banana / Gemini 4 models."""
    lower = model_id.lower()
    return "nano-banana" in lower or lower.startswith("gemini-4")


def _extract_image_from_interaction(payload: dict[str, Any]) -> tuple[bytes, str]:
    """Extract generated image bytes and MIME type from Interactions API response."""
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
            if not isinstance(item, dict):
                continue
            if item.get("type") == "image" and item.get("data"):
                raw = base64.b64decode(str(item["data"]))
                mime = str(item.get("mime_type") or "image/png")
                return raw, mime

    raise AIResponseError("Gemini image response did not contain an output image payload.")


class GeminiImageProvider(ImageProvider):
    """Live 2D Image Generation using Gemini Nano Banana over the Interactions REST API.

    Security guarantees:
    - API key is stored as `SecretStr` and sent only via `x-goog-api-key` header.
    - HTTPS enforced for all non-local endpoints.
    - Omits `max_output_tokens` (unsupported on Nano Banana models).
    """

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str = "gemini-nano-banana-2.1",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 120.0,
        transport: HttpTransport = _default_urllib_transport,
    ) -> None:
        raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
        if not raw_key:
            raise AIAuthError(
                "Gemini API key is missing for image generation. "
                "Set KAYTIEE_GEMINI_API_KEY in .env."
            )
        self._api_key = SecretStr(raw_key)
        self._model = model.strip()
        # `response_modalities` and Nano Banana v1beta image fields require `/v1beta`.
        cleaned = _validate_base_url(base_url)
        if cleaned.endswith("/v1"):
            cleaned = cleaned[:-3] + "/v1beta"
        self._base_url = cleaned
        self._timeout = timeout_seconds
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "gemini_image"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def supports_reference_images(self) -> bool:
        return True

    def generate_image(
        self,
        request: ImageGenerationRequest,
        target_path: Path,
    ) -> ImageGenerationResult:
        use_interactions = _uses_interactions_image_api(self._model)
        if use_interactions:
            input_parts: list[dict[str, Any]] = []
            for ref_path in request.reference_image_paths[:MAX_REFERENCE_IMAGES]:
                if not ref_path.is_file():
                    continue
                b64 = base64.b64encode(ref_path.read_bytes()).decode("ascii")
                input_parts.append(
                    {
                        "type": "image",
                        "mime_type": _guess_image_mime(ref_path),
                        "data": b64,
                    }
                )
            input_parts.append({"type": "text", "text": request.prompt})

            response_format: dict[str, Any] = {
                "type": "image",
                "aspect_ratio": request.aspect_ratio,
            }
            if request.image_size:
                response_format["image_size"] = request.image_size

            payload: dict[str, Any] = {
                "model": self._model,
                "input": input_parts,
                "response_modalities": ["image"],
                "response_format": response_format,
            }
            url = f"{self._base_url}/interactions"
        else:
            # Standard Google AI Studio Gemini Image models (e.g. gemini-2.5-flash-image)
            gc_parts: list[dict[str, Any]] = []
            for ref_path in request.reference_image_paths[:MAX_REFERENCE_IMAGES]:
                if not ref_path.is_file():
                    continue
                b64 = base64.b64encode(ref_path.read_bytes()).decode("ascii")
                gc_parts.append(
                    {
                        "inlineData": {
                            "mimeType": _guess_image_mime(ref_path),
                            "data": b64,
                        }
                    }
                )
            gc_parts.append({"text": request.prompt})
            img_cfg: dict[str, Any] = {"aspectRatio": request.aspect_ratio}
            if request.image_size:
                img_cfg["imageSize"] = request.image_size
            payload = {
                "contents": [{"role": "user", "parts": gc_parts}],
                "generationConfig": {
                    "responseModalities": ["IMAGE"],
                    "imageConfig": img_cfg,
                },
            }
            url = f"{self._base_url}/models/{self._model}:generateContent"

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
                _sanitize_with_secret(f"Gemini image network error: {exc}", secret)
            ) from exc

        if res.status_code in (401, 403):
            raise AIAuthError(
                f"Gemini image auth error ({res.status_code}): "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code == 429:
            raise AIRateLimitError(
                "Gemini image rate limited (429): "
                f"{_extract_google_error_message(res.body, secret)}"
            )
        if res.status_code >= 400:
            raise AIResponseError(
                f"Gemini image HTTP {res.status_code}: "
                f"{_extract_google_error_message(res.body, secret)}"
            )

        try:
            parsed = json.loads(res.body)
        except json.JSONDecodeError as exc:
            raise AIResponseError("Gemini image returned invalid JSON.") from exc

        img_bytes, mime = (
            _extract_image_from_interaction(parsed)
            if use_interactions
            else _extract_image_from_generate_content(parsed)
        )
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(img_bytes)
        log.info(
            "gemini image generated",
            extra={"model": self._model, "bytes": len(img_bytes), "mime": mime},
        )
        return ImageGenerationResult(
            image_path=target_path,
            provider=self.provider_name,
            model=self._model,
            mime_type=mime,
            size_bytes=len(img_bytes),
        )
