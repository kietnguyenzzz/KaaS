"""Local audited Skills Registry (read-only Markdown + YAML frontmatter, never executes scripts)."""

from __future__ import annotations

import contextlib
import hashlib
from pathlib import Path

import yaml
from pydantic import ValidationError

from kaytiee.core.errors import ConfigurationError
from kaytiee.core.logging import get_logger
from kaytiee.core.paths import resolve_within
from kaytiee.skills.schemas import LoadedSkill, SkillManifest

log = get_logger("skills.registry")

_DEFAULT_LIBRARY_DIR = Path(__file__).resolve().parent / "library"


def _split_frontmatter(raw_text: str, path: Path) -> tuple[dict[str, object], str]:
    stripped = raw_text.lstrip("\ufeff")
    if not stripped.startswith("---"):
        raise ConfigurationError(f"Skill file {path.name} is missing YAML frontmatter '---'.")
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        raise ConfigurationError(f"Skill file {path.name} has unclosed YAML frontmatter.")
    meta_raw, body = parts[1], parts[2].strip()
    try:
        parsed_meta = yaml.safe_load(meta_raw) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML frontmatter in {path}: {exc}") from exc
    if not isinstance(parsed_meta, dict):
        raise ConfigurationError(f"YAML frontmatter in {path} must be a mapping.")
    if not body:
        raise ConfigurationError(f"Skill file {path} has an empty instruction body.")
    return parsed_meta, body


class SkillsRegistry:
    """Discovers, validates, and indexes audited local `SKILL.md` bundles."""

    def __init__(self, library_dir: Path | None = None) -> None:
        self._library_dir = (library_dir or _DEFAULT_LIBRARY_DIR).resolve()
        self._skills: dict[str, LoadedSkill] = {}
        self.reload()

    @property
    def library_dir(self) -> Path:
        return self._library_dir

    def reload(self) -> None:
        self._skills.clear()
        if not self._library_dir.is_dir():
            log.warning("skills library directory missing", extra={"path": str(self._library_dir)})
            return

        for skill_file in sorted(self._library_dir.glob("*/SKILL.md")):
            raw_bytes = skill_file.read_bytes()
            digest = hashlib.sha256(raw_bytes).hexdigest()
            raw_text = raw_bytes.decode("utf-8")
            meta, body = _split_frontmatter(raw_text, skill_file)
            meta["sha256"] = digest
            try:
                manifest = SkillManifest.model_validate(meta)
            except ValidationError as exc:
                raise ConfigurationError(
                    f"Skill manifest validation failed for {skill_file}: {exc}"
                ) from exc
            self._skills[manifest.id] = LoadedSkill(manifest=manifest, instructions=body)

        log.info("skills registry loaded", extra={"count": len(self._skills)})

    def list_manifests(self, *, enabled_only: bool = False) -> list[SkillManifest]:
        items = [s.manifest for s in self._skills.values()]
        if enabled_only:
            items = [m for m in items if m.enabled]
        return sorted(items, key=lambda m: (m.pipeline_stage.value, m.id))

    def get(self, skill_id: str) -> LoadedSkill | None:
        return self._skills.get(skill_id)

    def save_skill(self, manifest: SkillManifest, instructions: str) -> LoadedSkill:
        """Persist a validated `SKILL.md` safely inside `library_dir` and reload immediately."""
        body = instructions.strip()
        if not body:
            raise ConfigurationError(
                "Nội dung hướng dẫn (instructions) của Skill không được trống."
            )
        skill_dir = resolve_within(self._library_dir, manifest.id)
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_file = resolve_within(skill_dir, "SKILL.md")
        meta = manifest.model_dump(mode="json", exclude={"sha256"})
        frontmatter = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
        content = f"---\n{frontmatter}\n---\n\n{body}\n"
        skill_file.write_text(content, encoding="utf-8")
        self.reload()
        loaded = self.get(manifest.id)
        if loaded is None:
            raise ConfigurationError(f"Failed to reload saved skill '{manifest.id}'.")
        return loaded

    def delete_skill(self, skill_id: str) -> bool:
        """Delete a `SKILL.md` bundle safely inside `library_dir` and reload immediately."""
        if skill_id not in self._skills:
            return False
        skill_dir = resolve_within(self._library_dir, skill_id)
        skill_file = resolve_within(skill_dir, "SKILL.md")
        if skill_file.is_file():
            skill_file.unlink()
        with contextlib.suppress(OSError):
            skill_dir.rmdir()
        self.reload()
        return True
