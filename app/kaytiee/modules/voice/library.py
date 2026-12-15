"""Persistent Voice Profile Library (`storage/voices/<id>.json`)."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from kaytiee.core.errors import VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.modules.voice.schemas import DeliveryStyle, VoiceProfile

DEFAULT_VOICE_PROFILES: tuple[VoiceProfile, ...] = (
    VoiceProfile(
        id="vi_energetic_kore",
        name="Kore — Vietnamese Energetic Presenter",
        provider="gemini_tts",
        model="gemini-3.8-flash-tts",
        voice_name="Kore",
        language="vi",
        description="Expressive Vietnamese female presenter for explainers & product videos.",
        default_emotion="warm, bright, and enthusiastic",
        delivery_style=DeliveryStyle.ENERGETIC,
        speaking_rate="normal",
        expressive_supported=True,
    ),
    VoiceProfile(
        id="vi_storyteller_puck",
        name="Puck — Vietnamese Storyteller",
        provider="gemini_tts",
        model="gemini-3.8-flash-tts",
        voice_name="Puck",
        language="vi",
        description="Expressive narrative voice for stickman storytelling & 2D cartoon arcs.",
        default_emotion="engaging, expressive, and natural",
        delivery_style=DeliveryStyle.STORYTELLING,
        speaking_rate="normal",
        expressive_supported=True,
    ),
    VoiceProfile(
        id="en_explainer_aoede",
        name="Aoede — English Educational Explainer",
        provider="gemini_tts",
        model="gemini-3.8-flash-tts",
        voice_name="Aoede",
        language="en",
        description="Clear, friendly English voice for educational & tech explainers.",
        default_emotion="clear, curious, and reassuring",
        delivery_style=DeliveryStyle.EDUCATIONAL,
        speaking_rate="normal",
        expressive_supported=True,
    ),
    VoiceProfile(
        id="offline_windows_sapi",
        name="Windows SAPI (Offline Basic — No API Cost)",
        provider="windows_sapi",
        model="system-speech-local",
        voice_name="Windows Default",
        language="en",
        description="Local offline fallback speech (flat delivery, zero API cost).",
        default_emotion="neutral",
        delivery_style=DeliveryStyle.CONVERSATIONAL,
        speaking_rate="normal",
        expressive_supported=False,
    ),
)


class VoiceProfileLibrary:
    def __init__(self, storage_root: Path) -> None:
        self._dir = (storage_root / "voices").resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        for preset in DEFAULT_VOICE_PROFILES:
            if not (self._dir / f"{preset.id}.json").is_file():
                self.save(preset)

    def _path(self, profile_id: str) -> Path:
        if not profile_id or len(profile_id) > 64:
            raise VideoInputError(f"Invalid voice profile ID: {profile_id!r}")
        filename = f"{profile_id}.json"
        validate_filename(filename)
        return resolve_within(self._dir, filename)

    def list_profiles(self) -> list[VoiceProfile]:
        items: list[VoiceProfile] = []
        for path in sorted(self._dir.glob("*.json")):
            try:
                items.append(VoiceProfile.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValidationError):
                continue
        return items

    def get(self, profile_id: str) -> VoiceProfile | None:
        path = self._path(profile_id)
        if not path.is_file():
            return None
        return VoiceProfile.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, profile: VoiceProfile) -> VoiceProfile:
        self._path(profile.id).write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return profile
