---
id: storyboard-director
name: Multi-Aspect Storyboard Director
version: 2.0.0
description: Directs shot-by-shot storyboards with dynamic camera moves, continuous character identity, distinct actions, sound cues, and subtitle-ready pacing for any target duration.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: storyboard
max_context_chars: 1600
requires_tier: read_only
source_reference: adapted from vargHQ/skills (MIT) + KaaS Multi-Aspect Spec
enabled: true
---

# Storyboard Direction Rules

1. **Duration-Driven Pacing:** Match the requested scene count and `target_duration_seconds` budget accurately without duplicating scenes or repeating narration lines.
2. **Visual & Acting Progression:** Every scene must transition from `pose` to a different `next_pose`, pair facial `expression` with `voice_emotion`, and describe a concrete `character_action` + `environment_prompt`.
3. **Camera & Sound Continuity:** Vary `camera` (`zoom_in`, `static`, `pan_right`, `pan_left`, `zoom_out`), `transition_description`, and `sound_effects` across consecutive scenes so shots connect cinematically.
4. **Subtitle Safe-Zone:** Keep `on_screen_text` concise (3-7 impactful words) and `narration` natural for spoken delivery.
5. **Mode Discipline:** Only include `affiliate_disclosure` and buying CTAs when `content_mode` is `product_ad`. Keep Storytelling pure narrative and Explainer focused on clear visual demonstration.
