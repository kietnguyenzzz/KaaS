---
id: vector-animation
name: 2D Vector & Skeleton Animation Craft
version: 1.0.0
description: Guides Forward-Kinematics joint interpolation, cubic easing, blink/mouth cycles, and SVG rig consistency.
supported_styles:
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: animation
max_context_chars: 1100
requires_tier: read_only
quality_standards:
  - Zero detached joints; smooth 24-30 fps motion interpolation.
enabled: true
---

# Vector Animation Principles
1. Use ease-in-out cubic curves for pose transitions and prop pop-ins.
2. Layer subtle continuous living motion (breathing bob, eye blink, lip-sync mouth oscillation).
3. Maintain locked character stroke widths and proportions across all aspect ratios.
