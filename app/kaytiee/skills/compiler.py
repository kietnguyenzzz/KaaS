"""Skill-to-Gemini Compiler: compiles local audited SKILL.md bundles into Gemini instructions.

Gemini API does not read GitHub or local SKILL.md files automatically. This compiler transforms
matching skills into bounded `system_instruction` context while enforcing Kaytiee's immutable
security, anti-hallucination, and human-approval guardrails.
"""

from __future__ import annotations

from kaytiee.skills.loader import SkillLoader
from kaytiee.skills.schemas import CompiledSkillContext, SkillStage, VideoStyle

_IMMUTABLE_GUARDRAILS = (
    "\n\n[KAYTIEE IMMUTABLE GUARDRAILS]\n"
    "- Return ONLY valid JSON matching the requested schema (no markdown wrappers).\n"
    "- NEVER fabricate prices, specs, warranties, or customer reviews as verified facts.\n"
    "- NEVER instruct automatic publishing or bypass human review.\n"
    "- Keep character identity consistent with the supplied CharacterSpec.\n"
)


class SkillToGeminiCompiler:
    """Compiles audited skills + base instruction into a bounded Gemini `system_instruction`."""

    def __init__(
        self,
        loader: SkillLoader | None = None,
        *,
        max_total_skill_chars: int = 3600,
    ) -> None:
        self._loader = loader or SkillLoader()
        self._max_total_skill_chars = max_total_skill_chars

    @property
    def loader(self) -> SkillLoader:
        return self._loader

    def compile(
        self,
        *,
        base_instruction: str,
        video_style: VideoStyle,
        stage: SkillStage,
    ) -> CompiledSkillContext:
        skills = self._loader.load_for(video_style=video_style, stage=stage)
        sections: list[str] = [base_instruction.strip()]
        applied: list[dict[str, str]] = []
        used_chars = 0

        for skill in skills:
            remaining = self._max_total_skill_chars - used_chars
            if remaining <= 120:
                break
            cap = min(skill.manifest.max_context_chars, remaining)
            snippet = skill.instructions.strip()[:cap]
            sections.append(f"\n[SKILL: {skill.manifest.id} v{skill.manifest.version}]\n{snippet}")
            used_chars += len(snippet)
            applied.append(
                {
                    "id": skill.manifest.id,
                    "name": skill.manifest.name,
                    "version": skill.manifest.version,
                    "sha256": skill.manifest.sha256[:12],
                }
            )

        sections.append(_IMMUTABLE_GUARDRAILS)
        compiled_text = "\n".join(sections)
        return CompiledSkillContext(
            video_style=video_style,
            stage=stage,
            applied_skills=applied,
            system_instruction=compiled_text,
            total_chars=len(compiled_text),
        )
