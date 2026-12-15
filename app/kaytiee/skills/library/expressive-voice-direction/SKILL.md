---
id: expressive-voice-direction
name: Expressive Voice & Prosody Direction
version: 1.0.0
description: Directs turn-by-turn emotion, delivery style, pacing, emphasis, and pauses for Gemini 3.8 TTS and speech providers.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: voice
max_context_chars: 1400
requires_tier: read_only
output_schema: VoiceDirectionPlan
constraints:
  - Never apply a single flat emotion across the entire video; match emotion to scene meaning.
quality_standards:
  - Natural Vietnamese/English phrasing, intentional pauses, and clear CTA emphasis.
enabled: true
---

# Expressive Voice Direction
1. **Per-Scene Emotion Shift:** Hook = `energetic` or `curious`; Problem = `empathetic` or `serious`; Reveal = `warm and enthusiastic`; CTA = `confident and friendly`.
2. **Verbatim Transcripts:** Keep `spoken_text` strictly as what should be spoken; put delivery instructions in `style` / `emotion` metadata (never read stage directions aloud).
3. **Natural Pauses:** Insert `<short pause>` before key reveals or numbers for natural human cadence.
4. **Sync to Actual Audio:** Measure real generated WAV duration and align subtitle cues and scene timing accordingly.
