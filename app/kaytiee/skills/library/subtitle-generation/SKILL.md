---
id: subtitle-generation
name: Mobile-First Subtitle Formatting & Sync
version: 1.0.0
description: Produces clean UTF-8 SRT subtitles wrapped to 2 lines max (<=36 chars) synchronized to real voice duration.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: editing
max_context_chars: 1000
requires_tier: read_only
quality_standards:
  - UTF-8 Vietnamese diacritics preserved; bottom safe-zone margin >= 80px on 9:16.
enabled: true
---

# Subtitle Formatting Rules
1. Wrap cues cleanly at word boundaries (<= 36 chars per line, max 2 lines per cue).
2. Synchronize cue boundaries to actual audio segment durations when available.
3. Render high-contrast white text with dark outline inside the mobile safe zone.
