"""Skill Loader: selects style- and stage-appropriate skills under a bounded character budget."""

from __future__ import annotations

from kaytiee.skills.registry import SkillsRegistry
from kaytiee.skills.schemas import LoadedSkill, SkillStage, VideoStyle


class SkillLoader:
    """Loads matching enabled skills for a `(video_style, stage)` pair."""

    def __init__(self, registry: SkillsRegistry | None = None) -> None:
        self._registry = registry or SkillsRegistry()

    @property
    def registry(self) -> SkillsRegistry:
        return self._registry

    def load_for(
        self,
        *,
        video_style: VideoStyle,
        stage: SkillStage,
        max_skills: int = 4,
    ) -> list[LoadedSkill]:
        selected: list[LoadedSkill] = []
        seen_ids: set[str] = set()

        def _add_with_deps(skill_id: str) -> None:
            if skill_id in seen_ids or len(selected) >= max_skills:
                return
            loaded = self._registry.get(skill_id)
            if loaded is None or not loaded.manifest.enabled:
                return
            for dep_id in loaded.manifest.dependencies:
                _add_with_deps(dep_id)
            if skill_id not in seen_ids and len(selected) < max_skills:
                seen_ids.add(skill_id)
                selected.append(loaded)

        for manifest in self._registry.list_manifests(enabled_only=True):
            if manifest.pipeline_stage is not stage:
                continue
            if video_style not in manifest.supported_styles:
                continue
            _add_with_deps(manifest.id)
            if len(selected) >= max_skills:
                break
        return selected
