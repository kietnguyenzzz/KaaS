---
id: video-editing
name: FFmpeg Video Assembly & Audio Mastering
version: 1.0.0
description: Governs H.264/AAC encoding, lanczos scaling, EBU R128 loudness normalization, and BGM sidechain ducking.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: editing
max_context_chars: 1100
requires_tier: read_only
quality_standards:
  - Always use fixed argument lists (never shell=True) and atomic output staging.
enabled: true
---

# FFmpeg Editing Standards
1. Scale cleanly with `lanczos` and `yuv420p` for universal mobile/browser playback.
2. Master voice to `-14 LUFS` (`loudnorm=I=-14:TP=-1.5:LRA=11`) and duck BGM via `sidechaincompress`.
3. Generate thumbnail previews and run `ffprobe` + `blackdetect` + `volumedetect` before publishing outputs.
