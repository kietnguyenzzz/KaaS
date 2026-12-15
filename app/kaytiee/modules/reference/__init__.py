"""Reference Video Studio: upload, ffprobe inspection, FFmpeg sampling & reusable Style Profiles."""

from kaytiee.modules.reference.analyzer import (
    analyze_reference_video,
    build_style_profile_from_record,
    probe_reference_video,
)
from kaytiee.modules.reference.library import ReferenceLibrary
from kaytiee.modules.reference.schemas import (
    ExtractedFrameInfo,
    ReferenceVideoMetadata,
    ReferenceVideoRecord,
    StyleProfile,
)
from kaytiee.modules.reference.url_importer import (
    ReferenceImportError,
    URLImportResult,
    import_reference_from_url,
)

__all__ = [
    "ExtractedFrameInfo",
    "ReferenceImportError",
    "ReferenceLibrary",
    "ReferenceVideoMetadata",
    "ReferenceVideoRecord",
    "StyleProfile",
    "URLImportResult",
    "analyze_reference_video",
    "build_style_profile_from_record",
    "import_reference_from_url",
    "probe_reference_video",
]
