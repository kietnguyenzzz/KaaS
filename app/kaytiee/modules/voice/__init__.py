"""Kaytiee Expressive Voice Engine: Voice Direction, Profiles, and Gemini 3.8 TTS."""

from kaytiee.modules.voice.library import DEFAULT_VOICE_PROFILES, VoiceProfileLibrary
from kaytiee.modules.voice.providers import (
    GeminiTTSProvider,
    TTSProvider,
    WindowsSAPITTSProvider,
    build_direction_plan_from_storyboard,
    measure_wav_duration,
)
from kaytiee.modules.voice.schemas import (
    DeliveryStyle,
    VoiceDirectionPlan,
    VoiceProfile,
    VoiceSegment,
    VoiceSynthesisResult,
)

__all__ = [
    "DEFAULT_VOICE_PROFILES",
    "DeliveryStyle",
    "GeminiTTSProvider",
    "TTSProvider",
    "VoiceDirectionPlan",
    "VoiceProfile",
    "VoiceProfileLibrary",
    "VoiceSegment",
    "VoiceSynthesisResult",
    "WindowsSAPITTSProvider",
    "build_direction_plan_from_storyboard",
    "measure_wav_duration",
]
