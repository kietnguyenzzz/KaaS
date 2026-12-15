---
id: character-acting
name: Character Acting & Expressive Posing
version: 1.0.0
description: Directs character body language, facial expressions, pose transitions, and multi-character reactions per scene.
supported_styles:
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: animation
max_context_chars: 1200
requires_tier: read_only
dependencies:
  - character-consistency
quality_standards:
  - Every scene transitions between distinct poses with matching facial emotions.
enabled: true
---

# Character Acting Direction
1. Pair spoken emotion with contrasting poses (`think` -> `point_up` for realization; `walk_a` -> `walk_b` for travel; `shrug` -> `celebrate` for relief).
2. Avoid frozen characters: always assign distinct `pose` and `next_pose`.
3. Use `sad`, `angry`, `surprised`, `happy`, `thinking`, `talking` purposefully to reinforce story beats.
