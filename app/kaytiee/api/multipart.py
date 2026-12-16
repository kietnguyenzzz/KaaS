"""Streaming, size-bounded RFC-7578 `multipart/form-data` parser using Python stdlib (`email`).

Why this module exists:
- Allows FastAPI endpoints to accept multi-file `FormData` uploads directly from `Request.stream()`
  while enforcing total request size, per-file byte size, and file count caps BEFORE buffering
  unbounded payloads in memory, without failing when `python-multipart` is absent in restricted
  environments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from email.parser import BytesFeedParser
from email.policy import HTTP

from fastapi import HTTPException, Request

from kaytiee.modules.animation.image_validator import (
    MAX_CHAR_REF_IMAGE_BYTES,
    MAX_CHAR_REF_IMAGES,
    MAX_CHAR_TOTAL_UPLOAD_BYTES,
)


@dataclass(frozen=True)
class UploadedPartFile:
    field_name: str
    filename: str
    content_type: str
    data: bytes


@dataclass
class ParsedMultipartForm:
    fields: dict[str, list[str]] = field(default_factory=dict)
    files: list[UploadedPartFile] = field(default_factory=list)

    def get_str(self, key: str, default: str = "") -> str:
        vals = self.fields.get(key)
        return vals[0].strip() if vals else default

    def get_optional_str(self, key: str) -> str | None:
        val = self.get_str(key, "")
        return val if val else None


async def parse_multipart_request(
    request: Request,
    *,
    max_total_bytes: int = MAX_CHAR_TOTAL_UPLOAD_BYTES,
    max_file_bytes: int = MAX_CHAR_REF_IMAGE_BYTES,
    max_files: int = MAX_CHAR_REF_IMAGES,
) -> ParsedMultipartForm:
    """Stream and parse a `multipart/form-data` HTTP request safely with strict size bounds."""
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type.lower() or "boundary=" not in content_type.lower():
        raise HTTPException(
            status_code=415,
            detail="Yêu cầu định dạng multipart/form-data để tải ảnh lên.",
        )

    content_len = request.headers.get("content-length")
    if content_len:
        try:
            if int(content_len) > max_total_bytes:
                limit_mb = round(max_total_bytes / (1024 * 1024), 1)
                raise HTTPException(
                    status_code=413,
                    detail=f"Tổng dung lượng tải lên vượt quá giới hạn ({limit_mb} MB).",
                )
        except ValueError:
            pass

    parser = BytesFeedParser(policy=HTTP)
    parser.feed(f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin1"))

    total_bytes = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total_bytes += len(chunk)
        if total_bytes > max_total_bytes:
            limit_mb = round(max_total_bytes / (1024 * 1024), 1)
            raise HTTPException(
                status_code=413,
                detail=f"Tổng dung lượng tải lên vượt quá giới hạn ({limit_mb} MB).",
            )
        parser.feed(chunk)

    root_msg = parser.close()
    if not root_msg.is_multipart():
        raise HTTPException(status_code=400, detail="Dữ liệu multipart không hợp lệ.")

    result = ParsedMultipartForm()
    for part in root_msg.iter_parts():
        disp = part.get_content_disposition()
        if disp != "form-data":
            continue
        name = part.get_param("name", header="content-disposition")
        if not isinstance(name, str) or not name:
            continue
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        raw_bytes = payload if isinstance(payload, bytes) else b""

        if filename is not None:
            if len(result.files) >= max_files:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Vượt quá số lượng ảnh tối đa ({max_files} ảnh tham chiếu "
                        "cho mỗi nhân vật)."
                    ),
                )
            if len(raw_bytes) > max_file_bytes:
                limit_mb = round(max_file_bytes / (1024 * 1024), 1)
                raise HTTPException(
                    status_code=413,
                    detail=f"Ảnh '{filename}' vượt quá dung lượng tối đa ({limit_mb} MB/ảnh).",
                )
            result.files.append(
                UploadedPartFile(
                    field_name=name,
                    filename=filename,
                    content_type=part.get_content_type(),
                    data=raw_bytes,
                )
            )
        else:
            text_val = raw_bytes.decode("utf-8", errors="replace")
            result.fields.setdefault(name, []).append(text_val)

    return result
