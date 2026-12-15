---
id: character-consistency
name: Character Design & Visual Identity Consistency
version: 1.0.0
description: Designs reusable, recognizable faceless video characters with locked proportions, palette, and signature accessories.
supported_styles:
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - product_ad
pipeline_stage: character
max_context_chars: 1400
requires_tier: read_only
source_reference: adapted from vargHQ/skills (MIT) + Kaytiee FK rig spec
enabled: true
---

# Character Identity & Consistency Rules

1. **Instant Silhouette Recognition:** Give every character 1-2 memorable signature accessories (`glasses`, `tie`, `hat`, `cape`, `pointer`) and a high-contrast accent color so viewers recognize the channel within 1 second.
2. **Locked Proportions:** Keep `head_radius`, `torso_length`, `arm_length`, `leg_length`, and `stroke_width` within ergonomic rig bounds so Forward Kinematics joints connect cleanly across all poses.
3. **Color Contrast:** Ensure `stroke_color` and `accent_color` maintain strong readability against the default stage background (dark ink on light paper, or bright ink on dark studio).
4. **Reusable Identity:** Avoid episode-specific props inside the permanent character sheet; episode props belong in `StoryboardScene.prop`.
