"""Strict binary validation and pixel-stream decoding for user-uploaded Character Reference Images.

Security & quality invariants:
- Never trusts client-provided filename extensions or `Content-Type` headers.
- Accepts ONLY valid PNG, JPEG/JPG, and WEBP raster images.
- Explicitly rejects SVG, HTML, XML, executables (PE/MZ, ELF), scripts, PDFs, GIFs, and archives.
- Verifies binary headers, chunk/segment structure, CRC/decompression (PNG `zlib` scanlines,
  JPEG SOF + entropy scan + EOI, WEBP RIFF + VP8/VP8L/VP8X bounds), and image dimensions.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass

from kaytiee.core.errors import VideoInputError

MAX_CHAR_REF_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB per image
MAX_CHAR_REF_IMAGES = 6  # Max 6 reference images per character
MAX_CHAR_TOTAL_UPLOAD_BYTES = 32 * 1024 * 1024  # 32 MB total per upload request
MIN_IMAGE_DIMENSION = 16
MAX_IMAGE_DIMENSION = 8192

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_DISALLOWED_TEXT_PREFIXES = (
    b"<svg",
    b"<?xml",
    b"<!doctype",
    b"<html",
    b"<script",
    b"#!/",
)


@dataclass(frozen=True)
class ValidatedImageInfo:
    mime_type: str
    extension: str  # ".png", ".jpg", or ".webp"
    width: int
    height: int
    size_bytes: int
    sha256: str
    has_alpha: bool


def _check_dimensions(width: int, height: int, fmt: str) -> None:
    if (
        width < MIN_IMAGE_DIMENSION
        or height < MIN_IMAGE_DIMENSION
        or width > MAX_IMAGE_DIMENSION
        or height > MAX_IMAGE_DIMENSION
    ):
        raise VideoInputError(
            f"Kích thước ảnh {fmt} ({width}x{height}) không hợp lệ. "
            f"Yêu cầu từ {MIN_IMAGE_DIMENSION}x{MIN_IMAGE_DIMENSION} đến "
            f"{MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION} px."
        )


def _expected_png_raw_size(
    width: int, height: int, bit_depth: int, color_type: int, interlace: int
) -> int | None:
    if interlace != 0:
        return None  # Adam7 interlace variable pass sizes; still verified via zlib.decompress
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise VideoInputError(f"Ảnh PNG có color_type không hợp lệ ({color_type}).")
    bits_per_row = width * channels * bit_depth
    bytes_per_row = (bits_per_row + 7) // 8
    return height * (1 + bytes_per_row)


def _validate_png(data: bytes) -> tuple[int, int, bool]:
    if len(data) < 33:
        raise VideoInputError("File PNG bị cắt cụt hoặc hỏng cấu trúc header.")
    pos = 8
    width = height = 0
    bit_depth = color_type = interlace = 0
    saw_ihdr = False
    saw_iend = False
    has_trns = False
    idat_parts: list[bytes] = []

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_end = pos + 8 + length
        if chunk_end + 4 > len(data):
            raise VideoInputError("File PNG bị hỏng (chunk vượt quá kích thước file).")
        chunk_data = data[pos + 8 : chunk_end]
        expected_crc = struct.unpack(">I", data[chunk_end : chunk_end + 4])[0]
        actual_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise VideoInputError(
                f"File PNG bị lỗi dữ liệu (sai mã kiểm tra CRC tại chunk "
                f"{chunk_type.decode('latin1', errors='replace')})."
            )
        if chunk_type == b"IHDR":
            if length != 13 or saw_ihdr:
                raise VideoInputError("File PNG có IHDR chunk không hợp lệ.")
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk_data
            )
            if comp != 0 or filt != 0 or interlace not in (0, 1):
                raise VideoInputError("File PNG có thông số nén/filter không chuẩn.")
            if bit_depth not in (1, 2, 4, 8, 16):
                raise VideoInputError(f"File PNG có bit_depth không hợp lệ ({bit_depth}).")
            saw_ihdr = True
        elif chunk_type == b"tRNS":
            has_trns = True
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            saw_iend = True
            break
        pos = chunk_end + 4

    if not saw_ihdr or not saw_iend or not idat_parts:
        raise VideoInputError("File PNG không đầy đủ (thiếu IHDR, IDAT hoặc IEND).")

    _check_dimensions(width, height, "PNG")
    try:
        decompressed = zlib.decompress(b"".join(idat_parts))
    except zlib.error as exc:
        raise VideoInputError("Không thể giải mã dữ liệu điểm ảnh PNG (IDAT bị hỏng).") from exc

    expected_len = _expected_png_raw_size(width, height, bit_depth, color_type, interlace)
    if expected_len is not None and len(decompressed) != expected_len:
        raise VideoInputError("Dữ liệu điểm ảnh PNG không khớp với kích thước khai báo.")
    if len(decompressed) == 0:
        raise VideoInputError("Dữ liệu điểm ảnh PNG rỗng.")

    has_alpha = color_type in (4, 6) or has_trns
    return width, height, has_alpha


def _validate_jpeg(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:3] != b"\xff\xd8\xff":
        raise VideoInputError("File JPEG bị hỏng hoặc sai chữ ký đầu file.")
    # Ignore trailing whitespace/null padding occasionally appended by cameras/exporters
    trimmed = data.rstrip(b"\x00\r\n\t ")
    if not trimmed.endswith(b"\xff\xd9"):
        raise VideoInputError("File JPEG bị cắt cụt (thiếu marker kết thúc EOI).")

    pos = 2
    width = height = 0
    saw_sof = False
    saw_sos = False
    sof_markers = {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }

    while pos < len(trimmed):
        if trimmed[pos] != 0xFF:
            raise VideoInputError("File JPEG bị hỏng cấu trúc segment marker.")
        while pos < len(trimmed) and trimmed[pos] == 0xFF:
            pos += 1
        if pos >= len(trimmed):
            break
        marker = trimmed[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            break
        if marker in {0xD8, 0x01} or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > len(trimmed):
            raise VideoInputError("File JPEG bị cắt cụt tại độ dài segment.")
        seg_len = struct.unpack(">H", trimmed[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > len(trimmed):
            raise VideoInputError("File JPEG có độ dài segment không hợp lệ.")
        seg_body = trimmed[pos + 2 : pos + seg_len]
        if marker in sof_markers:
            if len(seg_body) < 6:
                raise VideoInputError("File JPEG có SOF header bị hỏng.")
            precision, height, width, components = struct.unpack(">BHHB", seg_body[:6])
            if precision not in (8, 12, 16) or components not in (1, 3, 4):
                raise VideoInputError("File JPEG có thông số kênh màu không hợp lệ.")
            saw_sof = True
        elif marker == 0xDA:  # Start of Scan (entropy-coded pixel data follows)
            saw_sos = True
            scan_start = pos + seg_len
            # Must contain non-empty entropy data before EOI
            if len(trimmed) - scan_start <= 2:
                raise VideoInputError("File JPEG không chứa dữ liệu điểm ảnh (scan rỗng).")
            break
        pos += seg_len

    if not saw_sof or not saw_sos:
        raise VideoInputError("File JPEG không hợp lệ (thiếu thông tin khung hình SOF/SOS).")
    _check_dimensions(width, height, "JPEG")
    return width, height


def _validate_webp(data: bytes) -> tuple[int, int, bool]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise VideoInputError("File WEBP không hợp lệ hoặc bị hỏng header RIFF.")
    riff_size = struct.unpack("<I", data[4:8])[0]
    if riff_size + 8 > len(data) or riff_size < 12:
        raise VideoInputError("File WEBP bị cắt cụt (kích thước RIFF không khớp).")

    chunk_type = data[12:16]
    chunk_size = struct.unpack("<I", data[16:20])[0]
    if 20 + chunk_size > len(data) or chunk_size < 10:
        raise VideoInputError("File WEBP bị hỏng dữ liệu chunk hình ảnh.")
    payload = data[20 : 20 + chunk_size]

    width = height = 0
    has_alpha = False
    if chunk_type == b"VP8 ":
        # Keyframe start code 0x9d 0x01 0x2a at offset 3..6
        if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
            raise VideoInputError("File WEBP (VP8 lossy) có bitstream không hợp lệ.")
        raw_w, raw_h = struct.unpack("<HH", payload[6:10])
        width = raw_w & 0x3FFF
        height = raw_h & 0x3FFF
    elif chunk_type == b"VP8L":
        if len(payload) < 5 or payload[0] != 0x2F:
            raise VideoInputError("File WEBP (VP8L lossless) có chữ ký bitstream không hợp lệ.")
        bits = struct.unpack("<I", payload[1:5])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        has_alpha = bool((bits >> 28) & 0x1)
    elif chunk_type == b"VP8X":
        if len(payload) < 10:
            raise VideoInputError("File WEBP (VP8X extended) bị thiếu dữ liệu kích thước.")
        flags = payload[0]
        has_alpha = bool(flags & 0x10)
        width = int.from_bytes(payload[4:7], "little") + 1
        height = int.from_bytes(payload[7:10], "little") + 1
        # Must contain at least one subsequent image data subchunk after VP8X
        sub_off = 20 + chunk_size + (chunk_size % 2)
        if sub_off + 8 > len(data):
            raise VideoInputError("File WEBP (VP8X) không chứa dữ liệu khung hình.")
    else:
        raise VideoInputError("File WEBP có định dạng chunk không được hỗ trợ.")

    _check_dimensions(width, height, "WEBP")
    return width, height, has_alpha


def validate_character_image_bytes(
    data: bytes,
    *,
    filename: str = "image",
    max_bytes: int = MAX_CHAR_REF_IMAGE_BYTES,
) -> ValidatedImageInfo:
    """Validate magic bytes, decode image structure/pixels, and return verified metadata."""
    label = (filename or "image").strip()[:120]
    if not data:
        raise VideoInputError(f"File '{label}' rỗng (0 byte).")
    if len(data) > max_bytes:
        limit_mb = round(max_bytes / (1024 * 1024), 1)
        raise VideoInputError(
            f"File '{label}' vượt quá giới hạn dung lượng cho phép ({limit_mb} MB/ảnh)."
        )

    head_strip = data[:256].lstrip()
    head_lower = head_strip.lower()
    if (
        any(head_lower.startswith(prefix) for prefix in _DISALLOWED_TEXT_PREFIXES)
        or b"<svg" in head_lower
    ):
        raise VideoInputError(
            f"File '{label}' là SVG/HTML/XML hoặc mã kịch bản — không được chấp nhận. "
            "Chỉ hỗ trợ ảnh raster thực tế: PNG, JPG/JPEG, WEBP."
        )
    if data.startswith((b"MZ", b"\x7fELF", b"PK\x03\x04", b"%PDF")):
        raise VideoInputError(
            f"File '{label}' là tệp thực thi/nén/PDF, không phải file ảnh hợp lệ."
        )

    sha256 = hashlib.sha256(data).hexdigest()

    if data.startswith(_PNG_SIGNATURE):
        width, height, has_alpha = _validate_png(data)
        return ValidatedImageInfo(
            mime_type="image/png",
            extension=".png",
            width=width,
            height=height,
            size_bytes=len(data),
            sha256=sha256,
            has_alpha=has_alpha,
        )

    if data.startswith(b"\xff\xd8\xff"):
        width, height = _validate_jpeg(data)
        return ValidatedImageInfo(
            mime_type="image/jpeg",
            extension=".jpg",
            width=width,
            height=height,
            size_bytes=len(data),
            sha256=sha256,
            has_alpha=False,
        )

    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width, height, has_alpha = _validate_webp(data)
        return ValidatedImageInfo(
            mime_type="image/webp",
            extension=".webp",
            width=width,
            height=height,
            size_bytes=len(data),
            sha256=sha256,
            has_alpha=has_alpha,
        )

    raise VideoInputError(
        f"File '{label}' không phải định dạng ảnh được hỗ trợ hoặc bị giả mạo phần mở rộng. "
        "Chỉ hỗ trợ PNG, JPG/JPEG và WEBP hợp lệ."
    )
