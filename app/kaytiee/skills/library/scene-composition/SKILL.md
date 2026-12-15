---
id: scene-composition
name: Multi-Aspect Scene Composition
version: 1.0.0
description: Composes balanced 9:16, 16:9, and 1:1 visual stages with clear focal hierarchy, props, and safe zones.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: animation
max_context_chars: 1100
requires_tier: read_only
quality_standards:
  - Keep character silhouettes and props clear of subtitle safe zones.
enabled: true
---

# Scene Composition Rules
1. Position primary character on left/center when showcasing a visual prop on the right.
2. Keep lower 20% of 9:16 frames uncluttered for high-contrast subtitles.
3. Vary camera moves (`zoom_in`, `zoom_out`, `pan_left`, `pan_right`) smoothly between cuts.
