"""Persistent Character Library, Reference Asset Ownership, and Gemini AI Character Designer.

Separates two distinct layers:
1. Character Metadata (`CharacterSpec` name, role, personality, visual style, vector rig fallback).
2. Character Reference Assets (`CharacterReferenceAsset` user-uploaded PNG/JPG/WEBP files stored
   under `storage/characters/assets/<character_id>/` with server-generated IDs and strict binary
   validation).
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from kaytiee.core.errors import AIResponseError, KaytieeError, VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.modules.animation.image_validator import (
    MAX_CHAR_REF_IMAGES,
    ValidatedImageInfo,
    validate_character_image_bytes,
)
from kaytiee.modules.animation.schemas import (
    BodyShape,
    CharacterAccessory,
    CharacterDesignOutput,
    CharacterPalette,
    CharacterProportions,
    CharacterReferenceAsset,
    CharacterSpec,
    CharacterSpecies,
    CharacterStyle,
    ExpressionName,
    EyeStyle,
    HairStyle,
    HeadShape,
    OutfitStyle,
    VisualStylePreset,
)
from kaytiee.modules.animation.svg_builder import build_character_sheet_svg
from kaytiee.modules.content.schemas import AIUsageRecord, ContentLanguage
from kaytiee.providers.ai.base import AIProvider, AIRequest
from kaytiee.skills.compiler import SkillToGeminiCompiler
from kaytiee.skills.schemas import SkillStage, VideoStyle

DEFAULT_CHARACTERS: tuple[CharacterSpec, ...] = (
    CharacterSpec(
        id="kay_explainer",
        name="Kay",
        role="Stickman Explainer & Tech Guide",
        style=CharacterStyle.STICKMAN,
        palette=CharacterPalette(
            stroke_color="#0f172a",
            fill_color="#ffffff",
            accent_color="#4f46e5",
            outfit_color="#3b82f6",
        ),
        proportions=CharacterProportions(
            head_radius=34.0,
            torso_length=96.0,
            arm_length=74.0,
            leg_length=92.0,
            stroke_width=8.5,
        ),
        accessories=[CharacterAccessory.GLASSES, CharacterAccessory.TIE],
        default_expression=ExpressionName.HAPPY,
        signature_traits=[
            "Round indigo glasses",
            "Crisp indigo tie",
            "Energetic explainer gestures",
        ],
        created_by="preset",
    ),
    CharacterSpec(
        id="milo_cartoon",
        name="Milo",
        role="2D Cartoon Storyteller & Reviewer",
        style=CharacterStyle.CARTOON_2D,
        palette=CharacterPalette(
            stroke_color="#1e293b",
            fill_color="#fef3c7",
            accent_color="#ea580c",
            outfit_color="#0ea5e9",
        ),
        proportions=CharacterProportions(
            head_radius=38.0,
            torso_length=90.0,
            arm_length=70.0,
            leg_length=86.0,
            stroke_width=7.5,
        ),
        accessories=[CharacterAccessory.HAT, CharacterAccessory.CAPE],
        default_expression=ExpressionName.HAPPY,
        signature_traits=[
            "Bright orange cap & cape",
            "Sky-blue cartoon torso",
            "Expressive storytelling reactions",
        ],
        species_type=CharacterSpecies.HUMAN_CARTOON,
        visual_style=VisualStylePreset.CARTOON_2D,
        head_shape=HeadShape.ROUND,
        body_shape=BodyShape.STANDARD,
        hair_style=HairStyle.SPIKY,
        eye_style=EyeStyle.CARTOON_BIG,
        outfit_style=OutfitStyle.HOODIE,
        created_by="preset",
    ),
    CharacterSpec(
        id="robo_spark",
        name="Spark",
        role="Friendly AI Robot Mascot & Tech Reviewer",
        description="Compact friendly robot mascot with glowing cyan visor and antenna.",
        personality="curious, upbeat, precise",
        style=CharacterStyle.ROBOT,
        species_type=CharacterSpecies.ROBOT,
        visual_style=VisualStylePreset.BRAND_MASCOT,
        head_shape=HeadShape.ROBOT_BOX,
        body_shape=BodyShape.ROBOTIC,
        hair_style=HairStyle.ANTENNA,
        eye_style=EyeStyle.VISOR,
        outfit_style=OutfitStyle.ARMOR,
        palette=CharacterPalette(
            stroke_color="#0f172a",
            fill_color="#e2e8f0",
            accent_color="#06b6d4",
            outfit_color="#334155",
            hair_color="#06b6d4",
        ),
        proportions=CharacterProportions(
            head_radius=36.0,
            torso_length=88.0,
            arm_length=68.0,
            leg_length=84.0,
            stroke_width=7.5,
        ),
        accessories=[CharacterAccessory.NONE],
        default_expression=ExpressionName.HAPPY,
        signature_traits=[
            "Glowing cyan visor",
            "Top signal antenna",
            "Compact robotic chassis",
        ],
        category="mascot",
        tags=["robot", "tech", "mascot"],
        created_by="preset",
    ),
)


def _validate_safe_id(value: str, label: str = "character ID") -> str:
    if (
        not value
        or len(value) > 64
        or not value[0].isalnum()
        or not all(ch.isalnum() or ch in {"_", "-"} for ch in value)
    ):
        raise VideoInputError(f"Invalid {label}: {value!r}")
    return value


def resolve_character_reference_paths(
    character: CharacterSpec,
    storage_root: Path,
    *,
    max_count: int = MAX_CHAR_REF_IMAGES,
) -> list[Path]:
    """Centralized, path-traversal-safe resolver for a character's reference images.

    - Always anchors relative paths against `<storage_root>/characters` (never `cwd` or workspace).
    - Orders the primary reference image first, followed by secondary references.
    - Skips any missing or out-of-bounds paths safely without crashing.
    """
    chars_dir = (storage_root / "characters").resolve()
    resolved: list[Path] = []
    seen: set[Path] = set()
    for rel in character.ordered_reference_rel_paths():
        raw = (rel or "").strip()
        if not raw:
            continue
        cand = Path(raw)
        if cand.is_absolute():
            # Only allow absolute paths if they strictly reside inside `<storage_root>/characters`
            try:
                safe = resolve_within(chars_dir, cand)
            except KaytieeError:
                continue
        else:
            try:
                safe = resolve_within(chars_dir, raw)
            except KaytieeError:
                continue
        if safe.is_file() and safe not in seen:
            resolved.append(safe)
            seen.add(safe)
            if len(resolved) >= max_count:
                break
    return resolved


def _sync_assets_and_primary(
    assets: list[CharacterReferenceAsset],
    primary_id: str | None = None,
) -> tuple[list[CharacterReferenceAsset], str | None, list[str]]:
    """Ensure exactly one asset is marked primary (when assets exist) and sync `reference_images`."""
    if not assets:
        return [], None, []
    chosen_id = primary_id
    if not chosen_id or not any(a.id == chosen_id for a in assets):
        existing_prim = next((a.id for a in assets if a.is_primary), None)
        chosen_id = existing_prim or assets[0].id
    normalized = [a.model_copy(update={"is_primary": a.id == chosen_id}) for a in assets]
    ordered_rels = [
        *(a.rel_path for a in normalized if a.is_primary),
        *(a.rel_path for a in normalized if not a.is_primary),
    ]
    return normalized, chosen_id, ordered_rels


class CharacterLibrary:
    """Manages persistent reusable characters and their reference image assets."""

    def __init__(self, storage_root: Path) -> None:
        self._storage_root = storage_root.resolve()
        self._dir = (self._storage_root / "characters").resolve()
        self._assets_root = (self._dir / "assets").resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._assets_root.mkdir(parents=True, exist_ok=True)
        self._ensure_defaults()

    @property
    def directory(self) -> Path:
        return self._dir

    def _ensure_defaults(self) -> None:
        for preset in DEFAULT_CHARACTERS:
            json_path = self._dir / f"{preset.id}.json"
            if not json_path.is_file():
                self.save(preset)

    def _spec_path(self, character_id: str) -> Path:
        safe_id = _validate_safe_id(character_id)
        filename = f"{safe_id}.json"
        validate_filename(filename)
        return resolve_within(self._dir, filename)

    def _char_assets_dir(self, character_id: str) -> Path:
        safe_id = _validate_safe_id(character_id)
        return resolve_within(self._assets_root, safe_id)

    def sheet_svg_path(self, character_id: str) -> Path:
        safe_id = _validate_safe_id(character_id)
        filename = f"{safe_id}_sheet.svg"
        validate_filename(filename)
        return resolve_within(self._dir, filename)

    def _hydrate_legacy_assets(self, character: CharacterSpec) -> CharacterSpec:
        """Promote any legacy `reference_images` strings into structured `reference_assets`."""
        if character.reference_assets or not character.reference_images:
            return character
        hydrated: list[CharacterReferenceAsset] = []
        for idx, rel in enumerate(character.reference_images[:MAX_CHAR_REF_IMAGES]):
            try:
                safe_p = resolve_within(self._dir, rel)
            except KaytieeError:
                continue
            if not safe_p.is_file():
                continue
            try:
                info = validate_character_image_bytes(
                    safe_p.read_bytes(), filename=safe_p.name
                )
                hydrated.append(
                    CharacterReferenceAsset(
                        id=f"refimg_{safe_p.stem[-10:]}",
                        rel_path=safe_p.relative_to(self._dir).as_posix(),
                        original_filename=safe_p.name,
                        mime_type=info.mime_type,
                        width=info.width,
                        height=info.height,
                        size_bytes=info.size_bytes,
                        sha256=info.sha256,
                        is_primary=(idx == 0),
                    )
                )
            except VideoInputError:
                continue
        if not hydrated:
            return character
        norm, prim_id, ordered_rels = _sync_assets_and_primary(hydrated)
        return character.model_copy(
            update={
                "reference_assets": norm,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
            }
        )

    def list_characters(self) -> list[CharacterSpec]:
        items: list[CharacterSpec] = []
        for path in sorted(self._dir.glob("*.json")):
            try:
                spec = CharacterSpec.model_validate_json(path.read_text(encoding="utf-8"))
                items.append(self._hydrate_legacy_assets(spec))
            except (OSError, ValidationError):
                continue
        return items

    def get(self, character_id: str) -> CharacterSpec | None:
        path = self._spec_path(character_id)
        if not path.is_file():
            return None
        spec = CharacterSpec.model_validate_json(path.read_text(encoding="utf-8"))
        return self._hydrate_legacy_assets(spec)

    def resolve_reference_paths(
        self, character: CharacterSpec | str, *, max_count: int = MAX_CHAR_REF_IMAGES
    ) -> list[Path]:
        spec = self.get(character) if isinstance(character, str) else character
        if spec is None:
            return []
        return resolve_character_reference_paths(spec, self._storage_root, max_count=max_count)

    def get_reference_asset(
        self, character_id: str, image_id: str
    ) -> tuple[CharacterReferenceAsset, Path] | None:
        """Locate a specific reference image strictly owned by `character_id`."""
        spec = self.get(character_id)
        if spec is None:
            return None
        safe_img_id = _validate_safe_id(image_id, "image ID")
        asset = next((a for a in spec.reference_assets if a.id == safe_img_id), None)
        if asset is None:
            return None
        try:
            abs_path = resolve_within(self._dir, asset.rel_path)
        except KaytieeError:
            return None
        # Enforce strict ownership boundary: must be inside this character's asset folder
        # OR be a legacy `refs/<character_id>_*` file owned by this character.
        char_dir = self._char_assets_dir(spec.id)
        in_char_dir = abs_path.parent == char_dir
        in_legacy_refs = (
            abs_path.parent == (self._dir / "refs").resolve()
            and abs_path.name.startswith(f"{spec.id}_")
        )
        if not (in_char_dir or in_legacy_refs) or not abs_path.is_file():
            return None
        return asset, abs_path

    def save(self, character: CharacterSpec) -> tuple[CharacterSpec, Path]:
        """Persist `character` JSON and regenerate its multi-pose fallback SVG sheet."""
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(
            character.reference_assets, character.primary_reference_id
        )
        updates: dict[str, object] = {"updated_at": datetime.now(UTC)}
        if character.reference_assets:
            updates["reference_assets"] = norm_assets
            updates["primary_reference_id"] = prim_id
            updates["reference_images"] = ordered_rels
        updated = character.model_copy(update=updates)
        spec_path = self._spec_path(updated.id)
        spec_path.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
        svg_path = self.sheet_svg_path(updated.id)
        svg_path.write_text(build_character_sheet_svg(updated), encoding="utf-8")
        return updated, svg_path

    def _write_validated_assets(
        self,
        character_id: str,
        validated_batch: list[tuple[str, bytes, ValidatedImageInfo]],
    ) -> list[CharacterReferenceAsset]:
        char_dir = self._char_assets_dir(character_id)
        char_dir.mkdir(parents=True, exist_ok=True)
        written_paths: list[Path] = []
        created_assets: list[CharacterReferenceAsset] = []
        try:
            for orig_name, raw_bytes, info in validated_batch:
                img_id = f"refimg_{uuid4().hex[:10]}"
                filename = f"{img_id}{info.extension}"
                validate_filename(filename)
                dest = resolve_within(char_dir, filename)
                dest.write_bytes(raw_bytes)
                written_paths.append(dest)
                clean_orig = Path(orig_name or filename).name[:160]
                created_assets.append(
                    CharacterReferenceAsset(
                        id=img_id,
                        rel_path=dest.relative_to(self._dir).as_posix(),
                        original_filename=clean_orig,
                        mime_type=info.mime_type,
                        width=info.width,
                        height=info.height,
                        size_bytes=info.size_bytes,
                        sha256=info.sha256,
                        is_primary=False,
                    )
                )
        except Exception:
            for p in written_paths:
                p.unlink(missing_ok=True)
            raise
        return created_assets

    def import_character(
        self,
        *,
        name: str,
        files: list[tuple[str, bytes]],
        role: str = "Original Uploaded Character",
        description: str = "",
        personality: str = "expressive, consistent",
        species_type: CharacterSpecies = CharacterSpecies.HUMAN_CARTOON,
        visual_style: VisualStylePreset = VisualStylePreset.CARTOON_2D,
        custom_style_description: str | None = None,
        primary_index: int = 0,
        character_id: str | None = None,
    ) -> tuple[CharacterSpec, Path]:
        """Upload-first character creation from 1..6 user-owned reference images."""
        clean_name = (name or "").strip()
        if not clean_name:
            raise VideoInputError("Tên nhân vật không được để trống.")
        if not files:
            raise VideoInputError("Vui lòng chọn ít nhất 1 ảnh tham chiếu nhân vật.")
        if len(files) > MAX_CHAR_REF_IMAGES:
            raise VideoInputError(
                f"Tối đa {MAX_CHAR_REF_IMAGES} ảnh tham chiếu cho mỗi nhân vật."
            )

        # Validate EVERY file before touching disk so partial failures leave zero residue.
        validated_batch: list[tuple[str, bytes, ValidatedImageInfo]] = []
        for orig_name, raw_bytes in files:
            info = validate_character_image_bytes(raw_bytes, filename=orig_name)
            validated_batch.append((orig_name, raw_bytes, info))

        new_id = _validate_safe_id(character_id) if character_id else f"char_{uuid4().hex[:10]}"
        if self._spec_path(new_id).is_file():
            raise VideoInputError(f"Character '{new_id}' already exists.")

        char_style = (
            CharacterStyle.STICKMAN
            if species_type is CharacterSpecies.STICKMAN
            else (
                CharacterStyle.ROBOT
                if species_type is CharacterSpecies.ROBOT
                else CharacterStyle.CARTOON_2D
            )
        )
        assets = self._write_validated_assets(new_id, validated_batch)
        safe_prim_idx = max(0, min(len(assets) - 1, int(primary_index)))
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(
            assets, assets[safe_prim_idx].id
        )

        traits = [t.strip() for t in description.split(",") if t.strip()][:6]
        spec = CharacterSpec(
            id=new_id,
            name=clean_name[:80],
            role=(role or "Original Uploaded Character").strip()[:160],
            description=description.strip()[:600],
            personality=(personality or "expressive, consistent").strip()[:240],
            style=char_style,
            species_type=species_type,
            visual_style=visual_style,
            custom_style_description=(
                custom_style_description.strip()[:400] if custom_style_description else None
            ),
            body_shape=(
                BodyShape.STICK
                if species_type is CharacterSpecies.STICKMAN
                else BodyShape.STANDARD
            ),
            eye_style=(
                EyeStyle.DOT
                if species_type is CharacterSpecies.STICKMAN
                else EyeStyle.CARTOON_BIG
            ),
            outfit_style=(
                OutfitStyle.NONE
                if species_type is CharacterSpecies.STICKMAN
                else OutfitStyle.HOODIE
            ),
            signature_traits=traits or ["User-uploaded original character reference"],
            created_by="upload",
            category="uploaded",
            reference_assets=norm_assets,
            primary_reference_id=prim_id,
            reference_images=ordered_rels,
        )
        try:
            return self.save(spec)
        except Exception:
            shutil.rmtree(self._char_assets_dir(new_id), ignore_errors=True)
            raise

    def add_reference_images(
        self,
        character_id: str,
        files: list[tuple[str, bytes]],
        *,
        make_first_primary: bool = False,
    ) -> tuple[CharacterSpec, Path]:
        """Add 1..N validated reference images to an existing character (total <= 6)."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        if not files:
            raise VideoInputError("Vui lòng chọn ít nhất 1 ảnh tham chiếu để thêm.")
        if len(existing.reference_assets) + len(files) > MAX_CHAR_REF_IMAGES:
            remaining = max(0, MAX_CHAR_REF_IMAGES - len(existing.reference_assets))
            raise VideoInputError(
                f"Nhân vật '{existing.name}' đã có {len(existing.reference_assets)} ảnh "
                f"(tối đa {MAX_CHAR_REF_IMAGES} ảnh, chỉ có thể thêm tối đa {remaining} ảnh)."
            )

        validated_batch = [
            (orig_name, raw_bytes, validate_character_image_bytes(raw_bytes, filename=orig_name))
            for orig_name, raw_bytes in files
        ]
        new_assets = self._write_validated_assets(existing.id, validated_batch)
        combined = [*existing.reference_assets, *new_assets]
        target_prim = (
            new_assets[0].id
            if (make_first_primary or not existing.primary_reference_id)
            else existing.primary_reference_id
        )
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(combined, target_prim)
        return self.revise(
            existing.id,
            {
                "reference_assets": norm_assets,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
            },
            note=f"Added {len(new_assets)} reference image(s)",
        )

    def set_primary_reference(
        self, character_id: str, image_id: str
    ) -> tuple[CharacterSpec, Path]:
        """Set `image_id` as the main/primary identity reference for `character_id`."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        if not any(a.id == image_id for a in existing.reference_assets):
            raise VideoInputError(f"Reference image '{image_id}' not found on '{character_id}'.")
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(
            existing.reference_assets, image_id
        )
        return self.revise(
            existing.id,
            {
                "reference_assets": norm_assets,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
            },
            note=f"Set primary reference image to {image_id}",
        )

    def replace_primary_reference(
        self, character_id: str, filename: str, data: bytes
    ) -> tuple[CharacterSpec, Path]:
        """Atomically replace the character's main reference image (or add as primary if none)."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        info = validate_character_image_bytes(data, filename=filename)
        old_prim = next((a for a in existing.reference_assets if a.is_primary), None)
        new_asset = self._write_validated_assets(existing.id, [(filename, data, info)])[0]
        kept = [a for a in existing.reference_assets if old_prim is None or a.id != old_prim.id]
        if len(kept) >= MAX_CHAR_REF_IMAGES:
            kept = kept[: MAX_CHAR_REF_IMAGES - 1]
        combined = [new_asset, *kept]
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(combined, new_asset.id)
        revised, svg_p = self.revise(
            existing.id,
            {
                "reference_assets": norm_assets,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
            },
            note="Replaced main reference image",
        )
        if old_prim is not None:
            try:
                old_file = resolve_within(self._dir, old_prim.rel_path)
                if old_file.is_file():
                    old_file.unlink(missing_ok=True)
            except KaytieeError:
                pass
        return revised, svg_p

    def remove_reference_image(
        self, character_id: str, image_id: str
    ) -> tuple[CharacterSpec, Path]:
        """Remove one owned reference image without affecting other images or characters."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        found = self.get_reference_asset(character_id, image_id)
        if found is None:
            raise VideoInputError(f"Reference image '{image_id}' not found on '{character_id}'.")
        asset, abs_path = found
        remaining = [a for a in existing.reference_assets if a.id != asset.id]
        next_prim = (
            None
            if not remaining
            else (
                existing.primary_reference_id
                if existing.primary_reference_id != asset.id
                else remaining[0].id
            )
        )
        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(remaining, next_prim)
        revised, svg_p = self.revise(
            existing.id,
            {
                "reference_assets": norm_assets,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
            },
            note=f"Removed reference image {asset.original_filename}",
        )
        abs_path.unlink(missing_ok=True)
        return revised, svg_p

    def save_reference_image(
        self, character_id: str, filename: str, data: bytes
    ) -> tuple[CharacterSpec, Path]:
        """Backward-compatible single-image upload helper using strict binary validation."""
        return self.add_reference_images(character_id, [(filename, data)])

    def revise(
        self, character_id: str, updates: dict[str, object], *, note: str = ""
    ) -> tuple[CharacterSpec, Path]:
        """Update character attributes while recording immutable version history."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        snapshot = {
            "version": existing.version,
            "at": datetime.now(UTC).isoformat(),
            "note": note or "Character updated",
            "name": existing.name,
            "style": existing.style.value,
            "species_type": existing.species_type.value,
            "visual_style": existing.visual_style.value,
            "reference_count": len(existing.reference_assets),
        }
        merged = existing.model_dump()
        for k, v in updates.items():
            if k not in {"id", "created_at", "version", "version_history"} and (
                v is not None or k == "primary_reference_id"
            ):
                merged[k] = v
        merged["version"] = existing.version + 1
        merged["version_history"] = [*existing.version_history, snapshot][-20:]
        revised = CharacterSpec.model_validate(merged)
        return self.save(revised)

    def duplicate(
        self, character_id: str, *, new_name: str | None = None
    ) -> tuple[CharacterSpec, Path]:
        """Duplicate character metadata AND independently copy all owned reference image files."""
        existing = self.get(character_id)
        if existing is None:
            raise VideoInputError(f"Character '{character_id}' not found.")
        new_id = f"char_{uuid4().hex[:10]}"
        cloned_assets: list[CharacterReferenceAsset] = []
        new_prim_id: str | None = None

        if existing.reference_assets:
            dest_dir = self._char_assets_dir(new_id)
            dest_dir.mkdir(parents=True, exist_ok=True)
            for asset in existing.reference_assets:
                try:
                    src_file = resolve_within(self._dir, asset.rel_path)
                except KaytieeError:
                    continue
                if not src_file.is_file():
                    continue
                new_img_id = f"refimg_{uuid4().hex[:10]}"
                ext = src_file.suffix.lower() or ".png"
                new_filename = f"{new_img_id}{ext}"
                validate_filename(new_filename)
                dst_file = resolve_within(dest_dir, new_filename)
                shutil.copy2(src_file, dst_file)
                cloned_item = asset.model_copy(
                    update={
                        "id": new_img_id,
                        "rel_path": dst_file.relative_to(self._dir).as_posix(),
                        "created_at": datetime.now(UTC),
                    }
                )
                cloned_assets.append(cloned_item)
                if asset.is_primary:
                    new_prim_id = new_img_id

        norm_assets, prim_id, ordered_rels = _sync_assets_and_primary(cloned_assets, new_prim_id)
        clone = existing.model_copy(
            update={
                "id": new_id,
                "name": (new_name or f"{existing.name} Copy")[:80],
                "version": 1,
                "version_history": [],
                "reference_assets": norm_assets,
                "primary_reference_id": prim_id,
                "reference_images": ordered_rels,
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
            }
        )
        return self.save(clone)

    def delete(self, character_id: str) -> bool:
        """Delete character metadata, SVG sheet, and strictly owned reference image files."""
        spec_path = self._spec_path(character_id)
        svg_path = self.sheet_svg_path(character_id)
        ai_ref_path = resolve_within(self._dir, f"{_validate_safe_id(character_id)}_ref.png")
        char_assets_dir = self._char_assets_dir(character_id)

        removed = False
        if spec_path.is_file():
            spec_path.unlink()
            removed = True
        if svg_path.is_file():
            svg_path.unlink(missing_ok=True)
        if ai_ref_path.is_file():
            ai_ref_path.unlink(missing_ok=True)
        if char_assets_dir.is_dir():
            shutil.rmtree(char_assets_dir, ignore_errors=True)

        # Clean up any legacy `refs/<character_id>_*` files strictly owned by this character
        legacy_refs_dir = self._dir / "refs"
        if legacy_refs_dir.is_dir():
            prefix = f"{character_id}_"
            for item in legacy_refs_dir.iterdir():
                if item.is_file() and item.name.startswith(prefix):
                    item.unlink(missing_ok=True)
        return removed


def design_character_with_ai(
    *,
    concept: str,
    style: CharacterStyle,
    video_style: VideoStyle,
    language: ContentLanguage,
    provider: AIProvider,
    compiler: SkillToGeminiCompiler | None = None,
    character_id: str | None = None,
) -> tuple[CharacterSpec, AIUsageRecord]:
    """Use Gemini (or Mock) + Character Consistency Skill to design a reusable CharacterSpec."""
    active_compiler = compiler or SkillToGeminiCompiler()
    base_instruction = (
        "You are an expert 2D faceless character designer for short-form animated videos. "
        "Design a cohesive, memorable, reusable character matching the CharacterDesignOutput "
        "JSON schema with high-contrast hex colors (#RRGGBB) and ergonomic rig proportions."
    )
    compiled = active_compiler.compile(
        base_instruction=base_instruction,
        video_style=video_style,
        stage=SkillStage.CHARACTER,
    )
    user_prompt = (
        f"Design a reusable {style.value} character for '{video_style.value}' videos.\n"
        f"- Concept / Brief: {concept}\n"
        f"- Language: {language.value}\n"
        f"- Preferred style: {style.value}\n"
        "Return valid JSON for CharacterDesignOutput: name, role, style, palette "
        "(stroke_color, fill_color, accent_color, outfit_color in #RRGGBB), proportions, "
        "accessories (0-2 items from none/glasses/tie/hat/cape/pointer), default_expression, "
        "and signature_traits."
    )
    req = AIRequest(
        prompt_name="character_design",
        prompt_version="1.0.0",
        language=language.value,
        system_instruction=compiled.system_instruction,
        user_prompt=user_prompt,
        response_schema=CharacterDesignOutput.model_json_schema(),
        temperature=0.5,
        context={"concept": concept, "style": style.value, "video_style": video_style.value},
    )
    response = provider.generate_structured(req)
    try:
        designed = CharacterDesignOutput.model_validate(response.parsed_json)
    except ValidationError as exc:
        raise AIResponseError(
            f"AI character design failed CharacterDesignOutput validation: {exc}"
        ) from exc

    spec_kwargs = designed.model_dump()
    if character_id:
        spec_kwargs["id"] = character_id
    spec = CharacterSpec(
        **spec_kwargs,
        created_by="gemini" if provider.provider_name == "gemini" else "mock",
        model=provider.model_name,
    )
    usage = AIUsageRecord(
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
    return spec, usage
