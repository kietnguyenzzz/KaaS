---
id: character-design
name: Universal Original Character Designer
version: 1.0.0
description: Designs original characters across any species, archetype, and 2D/vector/cartoon/mascot/chibi/robot visual style.
supported_styles:
  - product_ad
  - stickman_explainer
  - stickman_storytelling
  - 2d_cartoon
  - general_explainer
  - custom
pipeline_stage: character
max_context_chars: 1400
requires_tier: read_only
dependencies:
  - character-consistency
output_schema: CharacterDesignOutput
constraints:
  - Never copy copyrighted characters or imitate living artists verbatim.
quality_standards:
  - Clear silhouette, locked hex palette, distinctive accessories, and expressive personality.
enabled: true
---

# Universal Character Design
1. Match `species_type` (stickman, human_cartoon, mascot, chibi, animal, robot, monster, fantasy_creature, etc.) and `visual_style` to the creator's exact brief.
2. Pair `head_shape`, `body_shape`, `hair_style`, `eye_style`, `outfit_style`, and `accessories` into an unmistakable silhouette.
3. Lock a balanced high-contrast palette (`stroke_color`, `fill_color`, `accent_color`, `outfit_color`, `hair_color`).
