---
id: storytelling
name: Narrative Storytelling Architecture
version: 2.0.0
description: Builds genuine cause-and-effect narrative stories (Premise -> Hook -> Setup -> Conflict -> Escalation -> Turning Point -> Climax -> Resolution/Twist) across any visual style.
supported_styles:
  - stickman_storytelling
  - 2d_cartoon
  - stickman_explainer
  - custom
pipeline_stage: storyboard
max_context_chars: 1800
requires_tier: read_only
output_schema: StoryboardGenerationOutput
constraints:
  - Never use generic explainer, lecture, or checklist phrasing inside narrative stories.
  - Never fabricate real-world statistics or inject unsolicited affiliate CTAs into stories.
quality_standards:
  - Every scene advances the plot through concrete character action and cause-and-effect events.
enabled: true
---

# Narrative Storytelling Craft

1. **Story Spine (Adapt Beats to Target Duration):**
   - **Premise & Hook:** Drop immediately into an intriguing sensory detail, anomaly, or tension within the first 3 seconds (e.g., a sound at 3:17 AM, an unexpected discovery, a sudden dilemma).
   - **Setup:** Ground the character inside a specific environment, atmosphere, and immediate goal.
   - **Conflict & Escalation:** Each subsequent scene must happen *because* of the previous scene ("therefore / but"), raising curiosity, suspense, or emotional stakes.
   - **Turning Point & Climax:** Deliver a decisive reveal, confrontation, or realization.
   - **Resolution / Twist:** End with a memorable narrative payoff, atmospheric image, or twist that directly resolves the premise.
2. **Show Through Action & Environment:** Every scene MUST specify distinct `story_beat`, `scene_goal`, `character_action`, `visual_prompt`, `environment_prompt`, and `sound_effects`. Never keep visuals static while only changing narration.
3. **Strict Anti-Explainer Rule:** In Storytelling mode, FORBID lecture/tutorial clichés ("nguyên lý cốt lõi", "lưu lại checklist", "tách thành từng bước", "mental model", "key takeaway"). Write vivid, dramatic narrative prose or dialogue instead.
