"""Multi-style Storyboard Generator, Continuity Validator & Persistence Service."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import ValidationError

from kaytiee.core.errors import AIResponseError, VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.models.review import ReviewStatus
from kaytiee.modules.animation.duration import allocate_scene_durations, plan_duration
from kaytiee.modules.animation.schemas import (
    AspectRatio,
    CharacterSpec,
    ContentMode,
    Storyboard,
    StoryboardGenerationOutput,
    StyleProfileScope,
    VisualStylePreset,
    infer_content_mode,
)
from kaytiee.modules.content.schemas import AIUsageRecord, ContentLanguage
from kaytiee.providers.ai.base import AIProvider, AIRequest
from kaytiee.skills.compiler import SkillToGeminiCompiler
from kaytiee.skills.schemas import SkillStage, VideoStyle

_EXPLAINER_BOILERPLATE_PHRASES: tuple[str, ...] = (
    "nguyên lý cốt lõi",
    "lưu lại checklist",
    "tách thành từng bước rõ ràng",
    "điểm dễ nhầm lẫn",
    "tóm tắt hành động",
    "tự kiểm chứng thông tin trước khi áp dụng",
    "simple mental model",
    "apply this checklist today",
    "verify the key details yourself",
    "skip the basics",
    "key takeaway",
)

_NORM_SPACE_RE = re.compile(r"\W+", re.UNICODE)


def _normalize_text(text: str) -> str:
    return _NORM_SPACE_RE.sub(" ", (text or "").lower()).strip()


def extract_forbidden_reference_phrases(
    *,
    topic: str,
    notes: str | None,
    profile_name: str | None,
    source_title: str | None,
) -> list[str]:
    """Identify distinctive phrases from a Reference Style Profile that do NOT belong to `topic`."""
    user_blob = f"{topic} {notes or ''}".lower()
    forbidden: list[str] = []
    for raw in (source_title, profile_name):
        if not raw:
            continue
        cleaned = raw.strip()
        for prefix in ("Style — ", "Style: ", "Style - "):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix) :].strip()
        if len(cleaned) >= 8 and cleaned.lower() not in user_blob:
            forbidden.append(cleaned)
    return forbidden


def validate_storyboard_continuity(
    parsed: StoryboardGenerationOutput,
    *,
    topic: str,
    content_mode: ContentMode,
    product_id: str | None = None,
    forbidden_reference_phrases: list[str] | None = None,
) -> list[str]:
    """Validate narrative progression, anti-explainer purity, variety, and topic isolation."""
    issues: list[str] = []
    scenes = parsed.scenes
    if len(scenes) < 2:
        issues.append("Storyboard must contain at least 2 scenes.")
        return issues

    # 1. No duplicated narration lines across scenes
    seen_narrations: set[str] = set()
    for sc in scenes:
        norm = _normalize_text(sc.narration)
        if not norm:
            issues.append(f"Scene {sc.scene_index} has empty narration.")
        elif norm in seen_narrations:
            issues.append(
                f"Scene {sc.scene_index} repeats identical narration from an earlier scene."
            )
        else:
            seen_narrations.add(norm)

    # 2. Visual & acting progression (reject completely static visual staging across >=3 scenes)
    if len(scenes) >= 3:
        visual_signatures = {
            (
                sc.pose.value,
                sc.next_pose.value,
                sc.expression.value,
                sc.camera.value,
                (sc.character_action or "").strip().lower(),
            )
            for sc in scenes
        }
        if len(visual_signatures) == 1:
            issues.append(
                "All scenes share identical pose, expression, camera, and action "
                "(no visual progression)."
            )

    # 3. Storytelling-specific purity checks
    if content_mode is ContentMode.STORYTELLING:
        full_narration_lower = " ".join(sc.narration.lower() for sc in scenes)
        for bad_phrase in _EXPLAINER_BOILERPLATE_PHRASES:
            if bad_phrase in full_narration_lower:
                issues.append(
                    "Storytelling narration contains generic Explainer boilerplate: "
                    f"'{bad_phrase}'."
                )
                break
        if (
            product_id is None
            and parsed.affiliate_disclosure
            and parsed.affiliate_disclosure.strip()
        ):
            issues.append("Storytelling mode must not inject an unsolicited affiliate_disclosure.")

    # 4. Reference Style Profile topic isolation check
    if forbidden_reference_phrases:
        combined_text = f"{parsed.title} {parsed.hook_summary} " + " ".join(
            sc.narration for sc in scenes
        )
        combined_lower = combined_text.lower()
        for phrase in forbidden_reference_phrases:
            if phrase.lower() in combined_lower:
                issues.append(
                    f"Storyboard leaked unrelated Reference Style Profile topic/title: '{phrase}'."
                )

    return issues


def generate_storyboard(
    *,
    topic: str,
    video_style: VideoStyle,
    character: CharacterSpec,
    language: ContentLanguage,
    provider: AIProvider,
    notes: str | None = None,
    content_mode: ContentMode | None = None,
    visual_style: VisualStylePreset | None = None,
    aspect_ratio: AspectRatio = AspectRatio.PORTRAIT_9_16,
    custom_style_prompt: str | None = None,
    secondary_character: CharacterSpec | None = None,
    voice_profile_id: str | None = None,
    product_id: str | None = None,
    target_duration_seconds: float | None = None,
    style_profile_id: str | None = None,
    style_profile_name: str | None = None,
    style_profile_scope: StyleProfileScope = StyleProfileScope.VISUAL_ONLY,
    style_profile_instructions: str | None = None,
    style_profile_source_title: str | None = None,
    compiler: SkillToGeminiCompiler | None = None,
) -> Storyboard:
    """Generate a duration-aware, continuity-validated multi-scene animated Storyboard."""
    active_compiler = compiler or SkillToGeminiCompiler()
    eff_mode = infer_content_mode(video_style, content_mode)
    eff_visual = visual_style or character.visual_style
    eff_target = float(target_duration_seconds) if target_duration_seconds is not None else 30.0
    dur_plan = plan_duration(eff_target, language=language.value)

    # Ensure storytelling skills compile when content_mode is explicitly STORYTELLING
    compile_style = (
        VideoStyle.STICKMAN_STORYTELLING
        if (eff_mode is ContentMode.STORYTELLING and video_style is VideoStyle.STICKMAN_EXPLAINER)
        else video_style
    )

    if eff_mode is ContentMode.STORYTELLING:
        base_instruction = (
            f"You are a master {aspect_ratio.value} animated story director & screenwriter. "
            "Write a genuine, atmospheric, cause-and-effect NARRATIVE STORY (Premise -> Hook -> "
            "Setup -> Conflict -> Escalation -> Turning Point -> Climax -> Resolution/Twist). "
            "FORBID generic explainer lectures, bullet checklists, tutorial clichés, or "
            "unsolicited affiliate CTAs. Every scene must depict a concrete physical event, "
            "character action, emotional shift, environment mood, and sound cue."
        )
    elif eff_mode is ContentMode.PRODUCT_AD:
        base_instruction = (
            f"You are a transparent {aspect_ratio.value} product advertisement director. "
            "Highlight only verified product facts, show clear visual demonstrations, and include "
            "an honest affiliate disclosure."
        )
    else:
        base_instruction = (
            f"You are a senior {aspect_ratio.value} educational explainer director. "
            "Break complex topics into clear, progressive visual scenes with concrete examples "
            "and expressive character acting."
        )

    compiled = active_compiler.compile(
        base_instruction=base_instruction,
        video_style=compile_style,
        stage=SkillStage.STORYBOARD,
    )

    disclosure_hint = (
        "Include a clear affiliate_disclosure (in the target language) for this product ad."
        if eff_mode is ContentMode.PRODUCT_AD
        else "Set affiliate_disclosure to null (this is NOT a product ad)."
    )
    visual_desc = (
        f"{eff_visual.value} (video_style={video_style.value}, custom: {custom_style_prompt})"
        if custom_style_prompt
        else f"{eff_visual.value} (video_style={video_style.value})"
    )
    char_appearance = (
        f", appearance: {character.description.strip()}"
        if character.description and character.description.strip()
        else ""
    )
    sec_char_line = (
        f"- Secondary character (optional in scenes): {secondary_character.name} "
        f"(id={secondary_character.id}, {secondary_character.species_type.value})\n"
        if secondary_character is not None
        else ""
    )
    # Never inject `style_profile_name` (which may contain an unrelated source video title)
    profile_block = (
        f"- Isolated Visual Reference (scope={style_profile_scope.value}):\n"
        f"{style_profile_instructions.strip()}\n"
        if style_profile_instructions and style_profile_instructions.strip()
        else ""
    )
    mode_guidance = (
        "NARRATIVE STORYTELLING RULES:\n"
        "- Build a real cause-and-effect plot strictly about the Topic above.\n"
        "- Scene 1 MUST drop directly into the story hook / anomaly / inciting moment.\n"
        "- Middle scenes MUST escalate tension, mystery, or conflict through concrete actions.\n"
        "- Final scene MUST deliver a decisive climax, emotional resolution, or memorable twist.\n"
        "- NEVER output explainer phrases ('nguyên lý cốt lõi', 'checklist', 'mental model').\n\n"
        if eff_mode is ContentMode.STORYTELLING
        else ""
    )

    base_user_prompt = (
        f"Create a {dur_plan.min_scenes} to {dur_plan.max_scenes} scene "
        f"(recommended {dur_plan.recommended_scenes} scenes) {aspect_ratio.value} storyboard "
        f"strictly targeting {dur_plan.target_duration_seconds}s total duration.\n"
        f"- Content Mode: {eff_mode.value}\n"
        f"- Topic / Premise: {topic}\n"
        f"- Target Duration: {dur_plan.target_duration_seconds} seconds "
        f"({dur_plan.format_category}, tolerance +/-{dur_plan.tolerance_seconds}s)\n"
        f"- Total Narration Budget: {dur_plan.min_words}-{dur_plan.max_words} words "
        f"(~{dur_plan.target_words} words for language '{language.value}')\n"
        f"- Max per-scene clip duration: {dur_plan.provider_clip_limit_seconds}s\n"
        f"- Visual Style: {visual_desc}\n"
        f"- Output language: {language.value}\n"
        f"- Primary character: {character.name} ({character.species_type.value}, "
        f"role: {character.role}, personality: {character.personality}{char_appearance}, "
        f"traits: {', '.join(character.signature_traits) or 'expressive protagonist'})\n"
        f"{sec_char_line}"
        f"{profile_block}"
        f"- Additional notes: {notes or '(none)'}\n"
        f"- Disclosure rule: {disclosure_hint}\n\n"
        f"{mode_guidance}"
        f"For EACH scene provide: scene_index (1..N), duration_seconds "
        f"(2.0..{dur_plan.provider_clip_limit_seconds}), story_beat, scene_goal, "
        "narration (unique spoken lines advancing the scene), on_screen_text (3-7 words), "
        "character_action (specific physical movement/interaction), visual_prompt, "
        "environment_prompt, sound_effects, transition_description, pose, next_pose "
        "(must differ from pose), expression, prop, camera, background_theme, "
        "voice_emotion, and voice_delivery_style."
    )

    forbidden_phrases = extract_forbidden_reference_phrases(
        topic=topic,
        notes=notes,
        profile_name=style_profile_name,
        source_title=style_profile_source_title,
    )

    usages: list[AIUsageRecord] = []
    parsed: StoryboardGenerationOutput | None = None
    last_issues: list[str] = []

    for attempt_idx in range(2):
        prompt_text = base_user_prompt
        if attempt_idx > 0 and last_issues:
            joined_issues = "\n".join(f"- {it}" for it in last_issues)
            prompt_text = (
                f"{base_user_prompt}\n\n"
                f"[CONTINUITY VALIDATION FAILED ON PREVIOUS ATTEMPT — FIX ALL ITEMS BELOW]\n"
                f"{joined_issues}"
            )
        req = AIRequest(
            prompt_name="storyboard_generation",
            prompt_version="3.0.0",
            language=language.value,
            system_instruction=compiled.system_instruction,
            user_prompt=prompt_text,
            response_schema=StoryboardGenerationOutput.model_json_schema(),
            temperature=0.6 if eff_mode is ContentMode.STORYTELLING else 0.5,
            context={
                "topic": topic,
                "content_mode": eff_mode.value,
                "video_style": video_style.value,
                "visual_style": eff_visual.value,
                "character_name": character.name,
                "character_style": character.style.value,
                "notes": notes,
                "target_duration_seconds": target_duration_seconds,
                "recommended_scenes": dur_plan.recommended_scenes,
                "style_profile_id": style_profile_id,
                "style_profile_scope": style_profile_scope.value,
            },
        )
        response = provider.generate_structured(req)
        usages.append(
            AIUsageRecord(
                provider=response.provider,
                model=response.model,
                prompt_name=req.prompt_name,
                prompt_version=req.prompt_version,
                status="ok",
                attempts=response.attempts,
                latency_ms=response.latency_ms,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                thought_tokens=response.thought_tokens,
                total_tokens=response.total_tokens,
                interaction_id=response.interaction_id,
            )
        )
        try:
            candidate = StoryboardGenerationOutput.model_validate(response.parsed_json)
        except ValidationError as exc:
            raise AIResponseError(
                f"AI storyboard response failed StoryboardGenerationOutput validation: {exc}"
            ) from exc

        issues = validate_storyboard_continuity(
            candidate,
            topic=topic,
            content_mode=eff_mode,
            product_id=product_id,
            forbidden_reference_phrases=forbidden_phrases,
        )
        if not issues:
            parsed = candidate
            break
        last_issues = issues

    if parsed is None:
        raise AIResponseError(
            "Storyboard failed continuity validation after retry: " + "; ".join(last_issues)
        )

    # Re-allocate scene durations cleanly when an explicit target duration was requested.
    scenes = list(parsed.scenes)
    if target_duration_seconds is not None and scenes:
        allocated = allocate_scene_durations(
            [s.duration_seconds for s in scenes],
            target_duration_seconds,
            min_scene=1.5,
            max_scene=15.0,
        )
        scenes = [
            s.model_copy(update={"scene_index": idx + 1, "duration_seconds": dur})
            for idx, (s, dur) in enumerate(zip(scenes, allocated, strict=True))
        ]
    else:
        scenes = [s.model_copy(update={"scene_index": idx + 1}) for idx, s in enumerate(scenes)]

    disclosure = parsed.affiliate_disclosure
    if eff_mode is ContentMode.PRODUCT_AD and not (disclosure and disclosure.strip()):
        disclosure = (
            "Thông báo tiếp thị liên kết: Video có thể chứa liên kết affiliate."
            if language is ContentLanguage.VI
            else "Affiliate disclosure: This video may contain affiliate links."
        )
    elif eff_mode is ContentMode.STORYTELLING and product_id is None:
        disclosure = None

    return Storyboard(
        topic=topic,
        title=parsed.title,
        hook_summary=parsed.hook_summary,
        hook_banner=parsed.hook_banner,
        video_style=video_style,
        content_mode=eff_mode,
        visual_style=eff_visual,
        custom_style_prompt=custom_style_prompt,
        style_profile_id=style_profile_id,
        style_profile_name=style_profile_name,
        style_profile_scope=style_profile_scope,
        target_duration_seconds=target_duration_seconds,
        aspect_ratio=aspect_ratio,
        language=language,
        character_id=character.id,
        character_name=character.name,
        secondary_character_id=secondary_character.id if secondary_character else None,
        voice_profile_id=voice_profile_id,
        product_id=product_id,
        affiliate_disclosure=disclosure,
        scenes=scenes,
        status=ReviewStatus.READY_FOR_REVIEW,
        provider=response.provider,
        model=response.model,
        applied_skills=compiled.applied_skills,
        usage=usages,
    )


class StoryboardStore:
    """Persists Storyboard JSON files safely inside `<storage_root>/storyboards`."""

    def __init__(self, storage_root: Path) -> None:
        self._dir = (storage_root / "storyboards").resolve()
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path(self, storyboard_id: str) -> Path:
        if (
            not storyboard_id
            or len(storyboard_id) > 64
            or not all(ch.isalnum() or ch in {"_", "-"} for ch in storyboard_id)
        ):
            raise VideoInputError(f"Invalid storyboard ID: {storyboard_id!r}")
        filename = f"{storyboard_id}.json"
        validate_filename(filename)
        return resolve_within(self._dir, filename)

    def save(self, storyboard: Storyboard) -> Path:
        path = self._path(storyboard.id)
        path.write_text(storyboard.model_dump_json(indent=2), encoding="utf-8")
        return path

    def get(self, storyboard_id: str) -> Storyboard | None:
        path = self._path(storyboard_id)
        if not path.is_file():
            return None
        return Storyboard.model_validate_json(path.read_text(encoding="utf-8"))

    def delete(self, storyboard_id: str) -> bool:
        path = self._path(storyboard_id)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def list_all(self, limit: int = 100) -> list[Storyboard]:
        items: list[Storyboard] = []
        for path in sorted(self._dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[
            :limit
        ]:
            try:
                items.append(Storyboard.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValidationError):
                continue
        return items
