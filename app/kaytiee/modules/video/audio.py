"""Local voiceover synthesis (Windows SAPI offline fallback) and FFmpeg audio mastering.

- Voiceover: generates local WAV via Windows System.Speech when available (zero API cost),
  or falls back cleanly to a subtle soft-tone WAV so audio-enabled pipelines never crash.
- Mastering: EBU R128 loudness normalization (`loudnorm=I=-14:TP=-1.5:LRA=11`) and optional
  BGM ducking (`sidechaincompress`) for clean vocal intelligibility.
"""

from __future__ import annotations

import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

from kaytiee.core.logging import get_logger

log = get_logger("video.audio")

LOUDNORM_FILTER = "loudnorm=I=-14:TP=-1.5:LRA=11"


def write_fallback_ambient_wav(target_path: Path, duration_seconds: float) -> Path:
    """Write a gentle, low-volume ambient sine pulse WAV (16-bit PCM, 24kHz mono)."""
    sample_rate = 24_000
    total_samples = max(sample_rate, int(duration_seconds * sample_rate))
    target_path.parent.mkdir(parents=True, exist_ok=True)

    frames = bytearray()
    for i in range(total_samples):
        t = i / sample_rate
        # Soft warm chord envelope (-26 dB) so audio stream is valid and non-jarring.
        env = min(1.0, t / 0.25) * min(1.0, max(0.0, (duration_seconds - t) / 0.35))
        sample = (
            math.sin(2.0 * math.pi * 220.0 * t) * 0.5
            + math.sin(2.0 * math.pi * 330.0 * t) * 0.3
            + math.sin(2.0 * math.pi * 440.0 * t) * 0.2
        )
        val = int(max(-32767, min(32767, sample * env * 1400)))
        frames.extend(struct.pack("<h", val))

    with wave.open(str(target_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return target_path


def synthesize_voiceover_local(
    text: str,
    target_path: Path,
    *,
    fallback_duration_seconds: float = 10.0,
    timeout_seconds: float = 25.0,
) -> tuple[Path, str]:
    """Synthesize local offline voiceover WAV via Windows SAPI, with graceful ambient fallback.

    Returns `(wav_path, engine_used)` (`"windows_sapi"` or `"ambient_fallback"`).
    """
    cleaned = " ".join(text.split()).strip()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    if sys.platform == "win32" and cleaned:
        import os
        import shutil

        ps_exe = shutil.which("powershell")
        if ps_exe:
            # Pass text via environment variable to avoid shell escaping or injection risk.
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$s.Rate = 1; "
                "$s.SetOutputToWaveFile($env:KAYTIEE_TTS_OUT); "
                "$s.Speak($env:KAYTIEE_TTS_TEXT); "
                "$s.Dispose()"
            )
            try:
                env = {
                    "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
                    "TEMP": os.environ.get("TEMP", str(target_path.parent)),
                    "TMP": os.environ.get("TMP", str(target_path.parent)),
                    "KAYTIEE_TTS_OUT": str(target_path),
                    "KAYTIEE_TTS_TEXT": cleaned[:3000],
                }
                proc = subprocess.run(
                    [ps_exe, "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    env=env,
                    check=False,
                )
                if (
                    proc.returncode == 0
                    and target_path.is_file()
                    and target_path.stat().st_size > 1024
                ):
                    log.info("local tts succeeded", extra={"engine": "windows_sapi"})
                    return target_path, "windows_sapi"
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.warning(
                    "windows sapi tts unavailable, using fallback", extra={"reason": str(exc)}
                )

    write_fallback_ambient_wav(target_path, fallback_duration_seconds)
    return target_path, "ambient_fallback"


def build_audio_mastering_filter(
    *,
    voice_input_idx: int,
    bgm_input_idx: int | None = None,
    bgm_volume: float = 0.18,
) -> tuple[str, str]:
    """Build FFmpeg audio filter_complex for EBU R128 loudness norm + optional BGM ducking."""
    if bgm_input_idx is None:
        return f"[{voice_input_idx}:a]{LOUDNORM_FILTER}[aout]", "[aout]"

    graph = (
        f"[{voice_input_idx}:a]{LOUDNORM_FILTER},asplit=2[vmain][vsc];"
        f"[{bgm_input_idx}:a]volume={bgm_volume:.2f}[bgm];"
        "[bgm][vsc]sidechaincompress=threshold=0.04:ratio=6:attack=25:release=250[bgmd];"
        "[vmain][bgmd]amix=inputs=2:duration=first:dropout_transition=2,"
        f"{LOUDNORM_FILTER}[aout]"
    )
    return graph, "[aout]"
