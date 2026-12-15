"""Interchangeable TTS Providers: Gemini 3.8 Flash TTS (expressive) & Windows SAPI (offline)."""

from __future__ import annotations

import base64
import json
import urllib.error
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from kaytiee.core.errors import AIAuthError, AINetworkError, AIRateLimitError, AIResponseError
from kaytiee.core.logging import get_logger
from kaytiee.modules.video.audio import synthesize_voiceover_local
from kaytiee.modules.voice.schemas import (
    DeliveryStyle,
    VoiceDirectionPlan,
    VoiceProfile,
    VoiceSegment,
    VoiceSynthesisResult,
)
from kaytiee.providers.ai.gemini import (
    HttpTransport,
    _default_urllib_transport,
    _extract_google_error_message,
    _sanitize_with_secret,
    _validate_base_url,
)

log = get_logger("voice.providers")


def measure_wav_duration(wav_path: Path) -> float:
    """Measure exact duration in seconds of a PCM WAV file."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        if rate <= 0:
            return 1.0
        return max(0.2, round(frames / float(rate), 3))


def apply_pronunciation_dict(text: str, hints: dict[str, str]) -> str:
    result = text
    for term, spoken in hints.items():
        if term and spoken:
            result = result.replace(term, spoken)
    return result


def build_direction_plan_from_storyboard(storyboard: Any) -> VoiceDirectionPlan:
    """Build a multi-segment VoiceDirectionPlan with varied per-scene emotion from a Storyboard."""
    segments: list[VoiceSegment] = []
    valid_styles = {s.value for s in DeliveryStyle}
    for idx, scene in enumerate(storyboard.scenes, start=1):
        raw_style = str(getattr(scene, "voice_delivery_style", "conversational")).lower()
        d_style = (
            DeliveryStyle(raw_style) if raw_style in valid_styles else DeliveryStyle.CONVERSATIONAL
        )
        emotion = str(getattr(scene, "voice_emotion", "warm and engaging") or "warm and engaging")
        segments.append(
            VoiceSegment(
                segment_index=idx,
                spoken_text=scene.narration,
                emotion=emotion,
                delivery_style=d_style,
                speaking_rate="brisk" if idx == 1 else "normal",
                pause_before_ms=250 if idx > 1 else 0,
                pause_after_ms=300,
            )
        )
    lang = "en" if str(storyboard.language.value) == "en" else "vi"
    return VoiceDirectionPlan(language=lang, segments=segments)


class TTSProvider(ABC):
    """Abstract interface for interchangeable speech synthesis providers."""

    @abstractmethod
    def synthesize(
        self,
        plan: VoiceDirectionPlan,
        profile: VoiceProfile,
        target_wav: Path,
    ) -> VoiceSynthesisResult:
        """Synthesize `plan` into a real WAV file at `target_wav` and measure its duration."""


class GeminiTTSProvider(TTSProvider):
    """Real expressive TTS using Gemini 3.8 Flash TTS (`POST /v1beta/interactions`).

    Uses `speech_metadata` annotations per turn so emotion, delivery style, and pacing
    change naturally across scenes without stage directions being spoken aloud.
    """

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str = "gemini-3.8-flash-tts",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 60.0,
        transport: HttpTransport = _default_urllib_transport,
    ) -> None:
        raw_key = api_key.get_secret_value().strip() if api_key is not None else ""
        if not raw_key:
            raise AIAuthError(
                "Gemini API key is missing for Gemini TTS. Set KAYTIEE_GEMINI_API_KEY in .env."
            )
        self._api_key = SecretStr(raw_key)
        self._model = model.strip()
        # Gemini 3.8 TTS with speech_metadata uses v1beta Interactions endpoint.
        cleaned = _validate_base_url(base_url)
        if cleaned.endswith("/v1"):
            cleaned = cleaned[:-3] + "/v1beta"
        self._base_url = cleaned
        self._timeout = timeout_seconds
        self._transport = transport

    def _build_payload(self, plan: VoiceDirectionPlan, profile: VoiceProfile) -> dict[str, Any]:
        content_blocks: list[dict[str, Any]] = []
        for seg in plan.segments:
            merged_hints = {**profile.pronunciation_dictionary, **seg.pronunciation_hints}
            spoken = apply_pronunciation_dict(seg.spoken_text.strip(), merged_hints)
            if seg.pause_before_ms >= 250 and not spoken.startswith("<short pause>"):
                spoken = f"<short pause> {spoken}"
            style_parts = [
                seg.emotion or profile.default_emotion,
                f"{seg.delivery_style.value} delivery",
                f"{seg.speaking_rate} pace",
            ]
            if seg.emphasis_words:
                style_parts.append(f"emphasize: {', '.join(seg.emphasis_words[:5])}")
            content_blocks.append(
                {
                    "type": "text",
                    "text": spoken,
                    "annotations": [
                        {
                            "type": "speech_metadata",
                            "style": ", ".join(style_parts),
                        }
                    ],
                }
            )
        return {
            "model": self._model,
            "input": [{"type": "user_input", "content": content_blocks}],
            "response_format": {"type": "audio"},
            "generation_config": {
                "speech_config": [{"voice": profile.voice_name}],
            },
        }

    def synthesize(
        self,
        plan: VoiceDirectionPlan,
        profile: VoiceProfile,
        target_wav: Path,
    ) -> VoiceSynthesisResult:
        url = f"{self._base_url}/interactions"
        secret = self._api_key.get_secret_value()
        headers = {
            "x-goog-api-key": secret,
            "Content-Type": "application/json",
        }
        body = json.dumps(self._build_payload(plan, profile), ensure_ascii=False).encode("utf-8")

        try:
            res = self._transport(url, headers, body, self._timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AINetworkError(
                f"Gemini TTS network/timeout error: {_sanitize_with_secret(str(exc), secret)}"
            ) from exc

        if res.status_code in (401, 403):
            detail = _extract_google_error_message(res.body, secret)
            raise AIAuthError(f"Gemini TTS auth failed (HTTP {res.status_code}): {detail}")
        if res.status_code == 429:
            detail = _extract_google_error_message(res.body, secret)
            raise AIRateLimitError(f"Gemini TTS rate limited (HTTP 429): {detail}")
        if res.status_code < 200 or res.status_code >= 300:
            detail = _extract_google_error_message(res.body, secret)
            raise AIResponseError(f"Gemini TTS rejected request (HTTP {res.status_code}): {detail}")

        try:
            outer = json.loads(res.body)
        except json.JSONDecodeError as exc:
            raise AIResponseError(f"Gemini TTS returned non-JSON body: {exc}") from exc

        audio_b64: str | None = None
        for step in reversed(outer.get("steps") or []):
            if isinstance(step, dict) and step.get("type") == "model_output":
                for block in reversed(step.get("content") or []):
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "audio"
                        and block.get("data")
                    ):
                        audio_b64 = str(block["data"])
                        break
            if audio_b64:
                break

        if not audio_b64:
            raise AIResponseError("Gemini TTS response contained no audio data.")

        raw_wav = base64.b64decode(audio_b64)
        target_wav.parent.mkdir(parents=True, exist_ok=True)
        target_wav.write_bytes(raw_wav)
        duration = measure_wav_duration(target_wav)
        log.info(
            "gemini tts synthesis complete",
            extra={"model": self._model, "voice": profile.voice_name, "duration_s": duration},
        )
        return VoiceSynthesisResult(
            wav_path=target_wav,
            duration_seconds=duration,
            provider="gemini_tts",
            model=self._model,
            voice_name=profile.voice_name,
            expressive=True,
            note="Expressive speech synthesized via Gemini 3.8 TTS speech_metadata.",
        )


class WindowsSAPITTSProvider(TTSProvider):
    """Basic offline local Windows SAPI TTS (flat speech — never labeled expressive)."""

    def synthesize(
        self,
        plan: VoiceDirectionPlan,
        profile: VoiceProfile,
        target_wav: Path,
    ) -> VoiceSynthesisResult:
        merged_text = " ".join(
            apply_pronunciation_dict(seg.spoken_text, profile.pronunciation_dictionary)
            for seg in plan.segments
        )
        est_dur = max(3.0, len(merged_text.split()) * 0.42)
        wav_path, engine = synthesize_voiceover_local(
            merged_text, target_wav, fallback_duration_seconds=est_dur
        )
        duration = measure_wav_duration(wav_path)
        return VoiceSynthesisResult(
            wav_path=wav_path,
            duration_seconds=duration,
            provider=engine,
            model="system-speech-local",
            voice_name="Windows Default",
            expressive=False,
            note=(
                "Offline local Windows SAPI (flat speech; use Gemini TTS for "
                "expressive Vietnamese/English)."
            ),
        )
