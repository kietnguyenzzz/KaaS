"""Persistent storage and safe file handling for Reference Videos and Style Profiles."""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from kaytiee.core.errors import VideoInputError
from kaytiee.core.paths import resolve_within, validate_filename
from kaytiee.modules.reference.analyzer import (
    analyze_reference_video,
    build_style_profile_from_record,
    probe_reference_video,
)
from kaytiee.modules.reference.schemas import ReferenceVideoRecord, StyleProfile

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}
MAX_REFERENCE_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB


def _safe_id(value: str, label: str) -> str:
    if not value or len(value) > 64 or not all(ch.isalnum() or ch in {"_", "-"} for ch in value):
        raise VideoInputError(f"Invalid {label}: {value!r}")
    return value


class ReferenceLibrary:
    """Manages uploaded reference videos and reusable Style Profiles inside `storage_root`."""

    def __init__(self, storage_root: Path) -> None:
        self._storage_root = storage_root.resolve()
        self._refs_dir = self._storage_root / "references"
        self._profiles_dir = self._storage_root / "style_profiles"
        self._refs_dir.mkdir(parents=True, exist_ok=True)
        self._profiles_dir.mkdir(parents=True, exist_ok=True)

    def _ref_dir(self, ref_id: str) -> Path:
        return resolve_within(self._refs_dir, _safe_id(ref_id, "reference_id"))

    def _profile_path(self, profile_id: str) -> Path:
        safe = _safe_id(profile_id, "profile_id")
        filename = f"{safe}.json"
        validate_filename(filename)
        return resolve_within(self._profiles_dir, filename)

    def find_duplicate(
        self,
        *,
        source_url: str | None = None,
        sha256: str | None = None,
    ) -> ReferenceVideoRecord | None:
        norm_url = source_url.strip().rstrip("/").lower() if source_url else None
        for rec in self.list_references(limit=500):
            if (
                norm_url
                and rec.source_url
                and rec.source_url.strip().rstrip("/").lower() == norm_url
            ):
                return rec
            if sha256 and rec.source_sha256 and rec.source_sha256 == sha256:
                return rec
        return None

    def register_uploaded_file(
        self,
        *,
        temp_file: Path,
        original_filename: str,
        display_name: str | None = None,
        ffprobe_path: str = "ffprobe",
        source_type: Literal["upload", "direct_url"] = "upload",
        source_url: str | None = None,
        source_platform: str | None = None,
        source_sha256: str | None = None,
    ) -> ReferenceVideoRecord:
        """Validate uploaded/downloaded media with `ffprobe` and persist under `references/`."""
        clean_name = Path(original_filename or "reference.mp4").name
        suffix = Path(clean_name).suffix.lower()
        if suffix not in ALLOWED_VIDEO_EXTENSIONS:
            raise VideoInputError(
                f"Unsupported video format '{suffix or '(none)'}'. "
                f"Allowed formats: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}."
            )
        if not temp_file.is_file() or temp_file.stat().st_size == 0:
            raise VideoInputError("Uploaded reference video file is empty.")
        if temp_file.stat().st_size > MAX_REFERENCE_UPLOAD_BYTES:
            raise VideoInputError("Uploaded reference video exceeds 200 MB limit.")

        # Validate actual media streams via ffprobe before accepting.
        metadata = probe_reference_video(temp_file, ffprobe_path=ffprobe_path)

        if source_sha256 is None:
            hasher = hashlib.sha256()
            with temp_file.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    hasher.update(chunk)
            source_sha256 = hasher.hexdigest()

        ref_id = f"ref_{uuid4().hex[:10]}"
        ref_dir = self._ref_dir(ref_id)
        ref_dir.mkdir(parents=True, exist_ok=True)
        dest_media = resolve_within(ref_dir, f"source{suffix}")
        shutil.move(str(temp_file), str(dest_media))

        record = ReferenceVideoRecord(
            id=ref_id,
            name=(display_name or Path(clean_name).stem or ref_id).strip()[:160],
            original_filename=clean_name[:255],
            source_type=source_type,
            source_url=source_url,
            source_platform=source_platform,
            source_sha256=source_sha256,
            media_rel_path=dest_media.resolve().relative_to(self._storage_root).as_posix(),
            metadata=metadata,
        )
        self._save_reference_record(record)
        return record

    def register_youtube_metadata(
        self,
        *,
        source_url: str,
        title: str,
        author_name: str | None = None,
        width: int | None = None,
        height: int | None = None,
        thumbnail_bytes: bytes | None = None,
        display_name: str | None = None,
    ) -> tuple[ReferenceVideoRecord, StyleProfile]:
        """Persist a compliant YouTube oEmbed metadata reference (no unauthorized video scrape)."""
        ref_id = f"ref_{uuid4().hex[:10]}"
        ref_dir = self._ref_dir(ref_id)
        ref_dir.mkdir(parents=True, exist_ok=True)
        thumb_rel: str | None = None
        if thumbnail_bytes:
            thumb_path = resolve_within(ref_dir, "thumbnail.jpg")
            thumb_path.write_bytes(thumbnail_bytes)
            thumb_rel = thumb_path.resolve().relative_to(self._storage_root).as_posix()

        aspect = "16:9"
        if width and height:
            ratio = width / max(height, 1)
            aspect = "9:16" if ratio < 0.8 else ("1:1" if ratio <= 1.25 else "16:9")

        clean_title = (display_name or title or ref_id).strip()[:160]
        record = ReferenceVideoRecord(
            id=ref_id,
            name=clean_title,
            original_filename=f"{ref_id}_youtube_oembed.json",
            source_type="youtube_oembed",
            source_url=source_url,
            source_platform="youtube",
            source_author=author_name,
            media_rel_path=None,
            thumbnail_rel_path=thumb_rel,
            metadata=None,
            analysis_status="metadata_only",
            analyzed_at=datetime.now(UTC),
        )
        profile = StyleProfile(
            name=f"Style: {clean_title}"[:140],
            description=(
                "Metadata tham chiếu trích xuất hợp lệ qua YouTube oEmbed API "
                "(không tải stream video; tải file MP4 cục bộ nếu cần phân tích khung hình)."
            ),
            reference_id=ref_id,
            source_filename=source_url[:255],
            analysis_mode="youtube_metadata",
            extracted_facts={
                "source_url": source_url,
                "platform": "youtube",
                "title": title,
                "author_name": author_name,
                "oembed_width": width,
                "oembed_height": height,
                "media_downloaded": False,
            },
            visual_direction=(
                f"Bố cục khung hình {aspect}, phân tách chủ thể rõ nét trên nền có chiều sâu."
            ),
            lighting_direction="Ánh sáng cân bằng, dẫn mắt vào tâm điểm hành động của cảnh.",
            environment_direction="Bối cảnh có lớp tiền cảnh/hậu cảnh rõ ràng, không rối chi tiết.",
            camera_language="Kết hợp trung cảnh hành động và cận cảnh biểu cảm nhân vật.",
            scene_pacing="Nhịp cắt gọn theo từng bước chuyển tình tiết.",
            recommended_aspect_ratio=aspect,
            recommended_fps=24,
            recommended_video_style="2d_cartoon",
            reusable_prompt_instructions=(
                f"Visual framing reference ({aspect}): clean subject silhouette, layered "
                "background depth, and clear lighting contrast. Keep 100% of the user's own "
                "topic, characters, and story plot."
            ),
        )
        self.save_profile(profile)
        record = record.model_copy(update={"style_profile_id": profile.id})
        self._save_reference_record(record)
        return record, profile

    def _save_reference_record(self, record: ReferenceVideoRecord) -> None:
        ref_dir = self._ref_dir(record.id)
        ref_dir.mkdir(parents=True, exist_ok=True)
        meta_file = resolve_within(ref_dir, "record.json")
        meta_file.write_text(record.model_dump_json(indent=2), encoding="utf-8")

    def get_reference(self, ref_id: str) -> ReferenceVideoRecord | None:
        meta_file = resolve_within(self._ref_dir(ref_id), "record.json")
        if not meta_file.is_file():
            return None
        return ReferenceVideoRecord.model_validate_json(meta_file.read_text(encoding="utf-8"))

    def list_references(self, limit: int = 100) -> list[ReferenceVideoRecord]:
        items: list[ReferenceVideoRecord] = []
        for meta_file in sorted(
            self._refs_dir.glob("*/record.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]:
            try:
                items.append(
                    ReferenceVideoRecord.model_validate_json(meta_file.read_text(encoding="utf-8"))
                )
            except (OSError, ValidationError):
                continue
        return items

    def delete_reference(self, ref_id: str) -> bool:
        ref_dir = self._ref_dir(ref_id)
        if not ref_dir.is_dir():
            return False
        shutil.rmtree(ref_dir, ignore_errors=True)
        return True

    def resolve_asset_path(self, rel_path: str | None) -> Path | None:
        if not rel_path:
            return None
        target = resolve_within(self._storage_root, rel_path)
        return target if target.is_file() else None

    def analyze_and_create_profile(
        self,
        ref_id: str,
        *,
        profile_name: str | None = None,
        ffmpeg_path: str = "ffmpeg",
    ) -> tuple[ReferenceVideoRecord, StyleProfile]:
        record = self.get_reference(ref_id)
        if record is None:
            raise VideoInputError(f"Reference video '{ref_id}' not found.")
        if not record.media_rel_path:
            raise VideoInputError(
                "Bản ghi tham chiếu này chỉ chứa metadata (YouTube oEmbed) và chưa có file video "
                "cục bộ để phân tích khung hình bằng FFmpeg. Hãy tải lên file MP4 nếu bạn sở hữu "
                "hoặc có quyền sử dụng video."
            )
        media_path = resolve_within(self._storage_root, record.media_rel_path)
        if not media_path.is_file():
            raise VideoInputError("Reference video source file is missing on disk.")
        ref_dir = self._ref_dir(ref_id)
        analyzed = analyze_reference_video(
            record,
            video_path=media_path,
            work_dir=ref_dir,
            storage_root=self._storage_root,
            ffmpeg_path=ffmpeg_path,
        )
        profile = build_style_profile_from_record(analyzed, profile_name=profile_name)
        self.save_profile(profile)
        analyzed = analyzed.model_copy(update={"style_profile_id": profile.id})
        self._save_reference_record(analyzed)
        return analyzed, profile

    # -------------------- Style Profile CRUD --------------------

    def save_profile(self, profile: StyleProfile) -> StyleProfile:
        path = self._profile_path(profile.id)
        updated = profile.model_copy(update={"updated_at": datetime.now(UTC)})
        path.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
        return updated

    def get_profile(self, profile_id: str) -> StyleProfile | None:
        path = self._profile_path(profile_id)
        if not path.is_file():
            return None
        return StyleProfile.model_validate_json(path.read_text(encoding="utf-8"))

    def list_profiles(self, limit: int = 100) -> list[StyleProfile]:
        items: list[StyleProfile] = []
        for path in sorted(
            self._profiles_dir.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]:
            try:
                items.append(StyleProfile.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValidationError):
                continue
        return items

    def update_profile(self, profile_id: str, updates: dict[str, object]) -> StyleProfile | None:
        existing = self.get_profile(profile_id)
        if existing is None:
            return None
        clean_updates = {k: v for k, v in updates.items() if v is not None}
        clean_updates["version"] = existing.version + 1
        clean_updates["updated_at"] = datetime.now(UTC)
        revised = existing.model_copy(update=clean_updates)
        return self.save_profile(revised)

    def duplicate_profile(self, profile_id: str) -> StyleProfile | None:
        existing = self.get_profile(profile_id)
        if existing is None:
            return None
        cloned = existing.model_copy(
            update={
                "id": f"style_{uuid4().hex[:10]}",
                "name": f"{existing.name} (Copy)",
                "version": 1,
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
            }
        )
        return self.save_profile(cloned)

    def delete_profile(self, profile_id: str) -> bool:
        path = self._profile_path(profile_id)
        if not path.is_file():
            return False
        path.unlink()
        return True
