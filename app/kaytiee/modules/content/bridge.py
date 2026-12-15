"""Integration bridge between AI Content Packages, human review, and Phase 2 Video Pipeline.

Keeps AI providers completely decoupled from FFmpeg while allowing reviewed ContentPackages to
produce `RenderJob` specifications directly.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from kaytiee.core.errors import InvalidTransitionError, UnsafePathError, VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.models.review import Actor, ActorKind, ReviewStatus
from kaytiee.modules.content.schemas import ContentPackage
from kaytiee.modules.video.schemas import MediaAsset, OutputConfig, RenderJob


def review_content_package(
    package: ContentPackage,
    *,
    target_status: ReviewStatus,
    reviewer_name: str,
    note: str | None = None,
) -> ContentPackage:
    """Apply a human review decision (`APPROVED`, `CHANGES_REQUESTED`, or `PUBLISHED`)."""
    updated_project = package.project.model_copy(deep=True)
    human = Actor(kind=ActorKind.HUMAN, name=reviewer_name)
    updated_project.transition_to(target_status, human, note=note)
    return package.model_copy(update={"project": updated_project})


def build_render_job_from_package(
    package: ContentPackage,
    *,
    assets: list[MediaAsset],
    output_path: Path,
    audio_path: Path | None = None,
    subtitle_path: Path | None = None,
    output_config: OutputConfig | None = None,
    require_approved: bool = True,
) -> RenderJob:
    """Convert a `ContentPackage` into a Phase 2 `RenderJob` without invoking FFmpeg directly."""
    if require_approved and not package.project.is_approved_for_publishing:
        raise InvalidTransitionError(
            f"Content package {package.id} is in status '{package.project.status}'. "
            "Human approval is required before creating a production render job."
        )
    return RenderJob(
        project_name=package.id,
        product_name=package.research.product_name,
        script_text=package.script.full_text,
        assets=assets,
        audio_path=audio_path,
        subtitle_path=subtitle_path,
        output_path=output_path,
        output=output_config or OutputConfig(),
    )


def save_content_package(package: ContentPackage, target: str | Path, workspace_root: Path) -> Path:
    """Persist a `ContentPackage` JSON inside `workspace_root` safely."""
    try:
        resolved = resolve_within(workspace_root, target)
        validate_filename(resolved.name)
    except UnsafePathError as exc:
        raise VideoInputError(f"Invalid content package path {target!r}: {exc}") from exc
    if resolved.suffix.lower() != ".json":
        raise VideoInputError(f"Content package file must end with .json: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(package.model_dump_json(indent=2), encoding="utf-8")
    return resolved


def load_content_package(source: str | Path, workspace_root: Path) -> ContentPackage:
    """Load and validate a saved `ContentPackage` JSON from inside `workspace_root`."""
    try:
        resolved = resolve_within(workspace_root, source)
    except UnsafePathError as exc:
        raise VideoInputError(f"Invalid content package path {source!r}: {exc}") from exc
    if not resolved.is_file():
        raise VideoInputError(f"Content package file not found: {resolved}")
    try:
        return ContentPackage.model_validate_json(resolved.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise VideoInputError(f"Failed to parse content package {resolved}: {exc}") from exc
