"""SSRF-protected URL importer for Reference Video Studio.

Supports:
- Direct public video URLs (`.mp4`, `.mov`, `.webm`, `.mkv` or `video/*` streams validated via
  `ffprobe`, NOT just filename extensions).
- YouTube URLs via official, permitted YouTube oEmbed metadata API (never scrapes protected
  streams or bypasses authentication/DRM).

Security controls:
- Rejects non-HTTP(S) schemes, localhost, private/loopback/link-local/reserved IPv4 & IPv6.
- Validates DNS resolution before the first request AND on every redirect hop.
- Blocks HTTPS -> HTTP downgrade and non-standard ports (only 80/443).
- Enforces strict redirect cap (5), download size cap (200 MB), per-read timeout, and total
  download duration limit.
- Streams into safe temporary storage inside `temp_dir`, validates actual media with `ffprobe`,
  and cleans up temporary files on any failure.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from kaytiee.core.errors import KaytieeError, VideoInputError
from kaytiee.core.logging import get_logger
from kaytiee.core.paths import resolve_within
from kaytiee.modules.reference.library import (
    ALLOWED_VIDEO_EXTENSIONS,
    MAX_REFERENCE_UPLOAD_BYTES,
    ReferenceLibrary,
)
from kaytiee.modules.reference.schemas import ReferenceVideoRecord, StyleProfile

log = get_logger("reference.url_importer")

MAX_REDIRECTS = 5
DEFAULT_TIMEOUT_SECONDS = 25.0
DEFAULT_MAX_DOWNLOAD_SECONDS = 90.0
ALLOWED_PORTS = frozenset({80, 443, None})
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

_YOUTUBE_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}
)
_UNSUPPORTED_SOCIAL_HOSTS: dict[str, str] = {
    "tiktok.com": "TikTok",
    "vm.tiktok.com": "TikTok",
    "vt.tiktok.com": "TikTok",
    "instagram.com": "Instagram",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "x.com": "X (Twitter)",
    "twitter.com": "X (Twitter)",
    "douyin.com": "Douyin",
    "bilibili.com": "Bilibili",
    "vimeo.com": "Vimeo",
}
_CONTENT_TYPE_TO_EXT: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
}

DnsResolver = Callable[[str, int], list[str]]
StreamOpener = Callable[[str, float], object]


class ReferenceImportError(KaytieeError):
    """Typed import error with structured `error_code` and HTTP status mapping."""

    def __init__(
        self,
        message: str,
        *,
        error_code: Literal[
            "invalid_url",
            "unsupported_platform",
            "private_or_inaccessible",
            "authentication_required",
            "download_blocked",
            "file_too_large",
            "invalid_video_content",
            "duplicate_reference",
            "analysis_failed",
        ],
        http_status: int = 422,
        existing_reference_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status
        self.existing_reference_id = existing_reference_id


@dataclass(frozen=True)
class URLImportResult:
    reference: ReferenceVideoRecord
    style_profile: StyleProfile | None
    source_kind: Literal["direct_url", "youtube_oembed"]
    message: str


def _default_dns_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port)
    return [str(info[4][0]) for info in infos]


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_public_media_url(
    url: str,
    *,
    require_https: bool = False,
    dns_resolver: DnsResolver = _default_dns_resolver,
) -> urllib.parse.ParseResult:
    """Validate a URL against SSRF, unsafe schemes, private IPs, and non-standard ports."""
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        raise ReferenceImportError(
            "URL không hợp lệ hoặc quá dài (tối đa 2048 ký tự).",
            error_code="invalid_url",
            http_status=422,
        )
    parsed = urllib.parse.urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ReferenceImportError(
            f"Giao thức '{parsed.scheme or '(trống)'}' không được phép. Chỉ hỗ trợ http:// hoặc https://.",
            error_code="invalid_url",
            http_status=422,
        )
    if require_https and scheme != "https":
        raise ReferenceImportError(
            "Từ chối hạ cấp từ HTTPS xuống HTTP khi chuyển hướng (HTTPS downgrade).",
            error_code="invalid_url",
            http_status=422,
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ReferenceImportError(
            "URL không có tên miền hợp lệ.",
            error_code="invalid_url",
            http_status=422,
        )
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith((".local", ".internal")):
        raise ReferenceImportError(
            "Từ chối địa chỉ nội bộ/localhost vì lý do bảo mật (SSRF protection).",
            error_code="invalid_url",
            http_status=422,
        )
    if parsed.port not in ALLOWED_PORTS:
        raise ReferenceImportError(
            f"Từ chối cổng mạng không tiêu chuẩn ({parsed.port}) vì lý do bảo mật.",
            error_code="invalid_url",
            http_status=422,
        )

    # Reject literal private IPv4/IPv6 immediately before DNS lookup.
    try:
        ipaddress.ip_address(host)
        if _is_blocked_ip(host):
            raise ReferenceImportError(
                f"Từ chối địa chỉ IP nội bộ ({host}) vì lý do bảo mật (SSRF protection).",
                error_code="invalid_url",
                http_status=422,
            )
    except ValueError:
        pass

    try:
        ips = dns_resolver(host, parsed.port or (443 if scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ReferenceImportError(
            f"Không phân giải được tên miền '{host}': {exc}",
            error_code="download_blocked",
            http_status=502,
        ) from exc
    except OSError as exc:
        raise ReferenceImportError(
            f"Lỗi mạng khi kiểm tra tên miền '{host}': {exc}",
            error_code="download_blocked",
            http_status=502,
        ) from exc

    if not ips:
        raise ReferenceImportError(
            f"Tên miền '{host}' không trả về địa chỉ IP hợp lệ.",
            error_code="download_blocked",
            http_status=502,
        )
    for ip_str in ips:
        if _is_blocked_ip(ip_str):
            raise ReferenceImportError(
                f"Từ chối tên miền '{host}' vì trỏ tới IP nội bộ (SSRF protection).",
                error_code="invalid_url",
                http_status=422,
            )
    return parsed


def classify_reference_url(parsed: urllib.parse.ParseResult) -> tuple[str, str]:
    """Classify a validated public URL into `(source_kind, platform_label)`.

    Raises `ReferenceImportError(error_code="unsupported_platform")` for social platforms
    without a compliant direct download integration.
    """
    host = (parsed.hostname or "").lower()
    if host in _YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        return "youtube_oembed", "youtube"

    for suffix, label in _UNSUPPORTED_SOCIAL_HOSTS.items():
        if host == suffix or host.endswith(f".{suffix}"):
            raise ReferenceImportError(
                f"Nền tảng {label} không hỗ trợ tải video trực tiếp qua URL một cách tuân thủ. "
                "Vui lòng tải video bạn có quyền sử dụng về máy rồi dùng chế độ 'Tải file video'.",
                error_code="unsupported_platform",
                http_status=422,
            )

    return "direct_url", "direct"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every redirect hop against SSRF, private IPs, and redirect loops."""

    def __init__(
        self,
        *,
        initial_https: bool,
        dns_resolver: DnsResolver = _default_dns_resolver,
    ) -> None:
        super().__init__()
        self._initial_https = initial_https
        self._dns_resolver = dns_resolver
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise ReferenceImportError(
                f"Vượt quá giới hạn chuyển hướng tối đa ({MAX_REDIRECTS} lần).",
                error_code="download_blocked",
                http_status=502,
            )
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_public_media_url(
            resolved,
            require_https=self._initial_https,
            dns_resolver=self._dns_resolver,
        )
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _open_url_safely(
    url: str,
    *,
    timeout_seconds: float,
    dns_resolver: DnsResolver = _default_dns_resolver,
):
    parsed = validate_public_media_url(url, dns_resolver=dns_resolver)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(
            initial_https=(parsed.scheme.lower() == "https"),
            dns_resolver=dns_resolver,
        )
    )
    req = urllib.request.Request(  # noqa: S310
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "*/*"},
        method="GET",
    )
    try:
        return opener.open(req, timeout=timeout_seconds)
    except ReferenceImportError:
        raise
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        if code == 401:
            raise ReferenceImportError(
                "Nguồn video yêu cầu đăng nhập hoặc xác thực (HTTP 401).",
                error_code="authentication_required",
                http_status=401,
            ) from exc
        if code == 403:
            raise ReferenceImportError(
                "Truy cập video bị từ chối hoặc yêu cầu quyền/xác thực (HTTP 403).",
                error_code="authentication_required",
                http_status=401,
            ) from exc
        if code in {404, 410}:
            raise ReferenceImportError(
                f"Video không tồn tại, đã bị xóa hoặc ở chế độ riêng tư (HTTP {code}).",
                error_code="private_or_inaccessible",
                http_status=404,
            ) from exc
        if code == 429:
            raise ReferenceImportError(
                "Nguồn video đang giới hạn tốc độ tải (HTTP 429). Vui lòng thử lại sau.",
                error_code="download_blocked",
                http_status=502,
            ) from exc
        raise ReferenceImportError(
            f"Không thể tải video từ URL (HTTP {code}).",
            error_code="download_blocked",
            http_status=502,
        ) from exc
    except TimeoutError as exc:
        raise ReferenceImportError(
            "Hết thời gian chờ khi tải video từ URL (timeout).",
            error_code="download_blocked",
            http_status=504,
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ReferenceImportError):
            raise exc.reason from exc
        if isinstance(exc.reason, TimeoutError):
            raise ReferenceImportError(
                "Hết thời gian chờ khi kết nối tới URL video (timeout).",
                error_code="download_blocked",
                http_status=504,
            ) from exc
        raise ReferenceImportError(
            f"Không thể kết nối tới URL video: {exc.reason}",
            error_code="download_blocked",
            http_status=502,
        ) from exc


def _infer_video_filename(url: str, content_type: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    raw_name = Path(urllib.parse.unquote(parsed.path)).name or "reference_video"
    ext = Path(raw_name).suffix.lower()
    clean_ct = content_type.split(";", 1)[0].strip().lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        ext = _CONTENT_TYPE_TO_EXT.get(clean_ct, ".mp4")
        raw_name = f"{Path(raw_name).stem or 'reference_video'}{ext}"
    safe_stem = "".join(
        ch if ch.isalnum() or ch in {"_", "-", " "} else "_" for ch in Path(raw_name).stem
    )
    safe_name = f"{(safe_stem.strip() or 'reference_video')[:120]}{ext}"
    return safe_name, ext


def _import_youtube_oembed(
    *,
    url: str,
    library: ReferenceLibrary,
    display_name: str | None,
    timeout_seconds: float,
    dns_resolver: DnsResolver,
    opener: StreamOpener | None,
) -> URLImportResult:
    oembed_url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode(
        {"url": url, "format": "json"}
    )
    resp = (
        opener(oembed_url, timeout_seconds)
        if opener is not None
        else _open_url_safely(
            oembed_url, timeout_seconds=timeout_seconds, dns_resolver=dns_resolver
        )
    )
    try:
        raw_body = resp.read(256 * 1024)
    finally:
        close_fn = getattr(resp, "close", None)
        if callable(close_fn):
            close_fn()

    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReferenceImportError(
            "YouTube oEmbed trả về dữ liệu không hợp lệ.",
            error_code="download_blocked",
            http_status=502,
        ) from exc

    if not isinstance(data, dict) or not data.get("title"):
        raise ReferenceImportError(
            "Không đọc được metadata từ YouTube (video có thể ở chế độ riêng tư).",
            error_code="private_or_inaccessible",
            http_status=404,
        )

    thumb_bytes: bytes | None = None
    thumb_url = str(data.get("thumbnail_url") or "").strip()
    if thumb_url:
        try:
            t_resp = (
                opener(thumb_url, min(timeout_seconds, 10.0))
                if opener is not None
                else _open_url_safely(
                    thumb_url,
                    timeout_seconds=min(timeout_seconds, 10.0),
                    dns_resolver=dns_resolver,
                )
            )
            try:
                thumb_bytes = t_resp.read(2 * 1024 * 1024)
            finally:
                t_close = getattr(t_resp, "close", None)
                if callable(t_close):
                    t_close()
        except Exception:
            thumb_bytes = None

    rec, profile = library.register_youtube_metadata(
        source_url=url,
        title=str(data["title"]),
        author_name=str(data.get("author_name") or "").strip() or None,
        width=int(data["width"]) if isinstance(data.get("width"), int) else None,
        height=int(data["height"]) if isinstance(data.get("height"), int) else None,
        thumbnail_bytes=thumb_bytes,
        display_name=display_name,
    )
    return URLImportResult(
        reference=rec,
        style_profile=profile,
        source_kind="youtube_oembed",
        message=(
            "Đã nhập metadata hợp lệ qua YouTube oEmbed (kèm thumbnail). "
            "Lưu ý: YouTube không cho phép tải trực tiếp file MP4 — nếu muốn phân tích khung hình "
            "và nhịp cắt chi tiết bằng FFmpeg, hãy tải lên file video cục bộ."
        ),
    )


def import_reference_from_url(
    *,
    url: str,
    library: ReferenceLibrary,
    temp_dir: Path,
    display_name: str | None = None,
    auto_analyze: bool = True,
    ffprobe_path: str = "ffprobe",
    ffmpeg_path: str = "ffmpeg",
    max_bytes: int = MAX_REFERENCE_UPLOAD_BYTES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_download_seconds: float = DEFAULT_MAX_DOWNLOAD_SECONDS,
    dns_resolver: DnsResolver = _default_dns_resolver,
    opener: StreamOpener | None = None,
) -> URLImportResult:
    """Securely import a reference video from a public URL and run existing analysis."""
    clean_url = (url or "").strip()
    parsed = validate_public_media_url(clean_url, dns_resolver=dns_resolver)
    source_kind, platform = classify_reference_url(parsed)

    existing = library.find_duplicate(source_url=clean_url)
    if existing is not None:
        raise ReferenceImportError(
            f"Video tham chiếu từ URL này đã tồn tại trong thư viện ('{existing.name}').",
            error_code="duplicate_reference",
            http_status=409,
            existing_reference_id=existing.id,
        )

    if source_kind == "youtube_oembed":
        return _import_youtube_oembed(
            url=clean_url,
            library=library,
            display_name=display_name,
            timeout_seconds=timeout_seconds,
            dns_resolver=dns_resolver,
            opener=opener,
        )

    temp_dir.mkdir(parents=True, exist_ok=True)
    resp = (
        opener(clean_url, timeout_seconds)
        if opener is not None
        else _open_url_safely(clean_url, timeout_seconds=timeout_seconds, dns_resolver=dns_resolver)
    )

    temp_file: Path | None = None
    try:
        headers = getattr(resp, "headers", {}) or {}
        content_type = str(headers.get("Content-Type") or "").strip()
        clean_ct = content_type.split(";", 1)[0].strip().lower()
        if clean_ct.startswith(("text/", "image/", "application/json", "application/xml")):
            raise ReferenceImportError(
                f"URL không trả về file video hợp lệ (Content-Type: '{clean_ct}'). "
                "Hãy dùng đường dẫn trực tiếp tới file MP4/MOV/WEBM/MKV.",
                error_code="invalid_video_content",
                http_status=422,
            )

        content_len_raw = headers.get("Content-Length")
        if content_len_raw:
            try:
                if int(content_len_raw) > max_bytes:
                    limit_mb = round(max_bytes / (1024 * 1024), 1)
                    raise ReferenceImportError(
                        f"File video vượt quá dung lượng tối đa ({limit_mb} MB).",
                        error_code="file_too_large",
                        http_status=413,
                    )
            except ValueError:
                pass

        final_url = str(getattr(resp, "geturl", lambda: clean_url)() or clean_url)
        safe_name, ext = _infer_video_filename(final_url, content_type)
        temp_file = resolve_within(temp_dir.resolve(), f"urlref_{uuid4().hex[:12]}{ext}")

        hasher = hashlib.sha256()
        total_bytes = 0
        started = time.monotonic()
        with temp_file.open("wb") as fh:
            while True:
                if time.monotonic() - started > max_download_seconds:
                    raise ReferenceImportError(
                        f"Quá thời gian tải tối đa ({int(max_download_seconds)}s).",
                        error_code="download_blocked",
                        http_status=504,
                    )
                chunk = resp.read(65536)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    limit_mb = round(max_bytes / (1024 * 1024), 1)
                    raise ReferenceImportError(
                        f"File video vượt quá dung lượng tối đa ({limit_mb} MB).",
                        error_code="file_too_large",
                        http_status=413,
                    )
                hasher.update(chunk)
                fh.write(chunk)

        if total_bytes == 0:
            raise ReferenceImportError(
                "File tải về rỗng (0 bytes).",
                error_code="invalid_video_content",
                http_status=422,
            )

        sha256 = hasher.hexdigest()
        dup_by_hash = library.find_duplicate(sha256=sha256)
        if dup_by_hash is not None:
            raise ReferenceImportError(
                f"Nội dung video này đã tồn tại trong thư viện ('{dup_by_hash.name}').",
                error_code="duplicate_reference",
                http_status=409,
                existing_reference_id=dup_by_hash.id,
            )

        try:
            record = library.register_uploaded_file(
                temp_file=temp_file,
                original_filename=safe_name,
                display_name=display_name,
                ffprobe_path=ffprobe_path,
                source_type="direct_url",
                source_url=clean_url,
                source_platform=platform,
                source_sha256=sha256,
            )
            temp_file = None  # moved into reference storage
        except VideoInputError as exc:
            raise ReferenceImportError(
                f"Dữ liệu tải về không phải video hợp lệ: {exc}",
                error_code="invalid_video_content",
                http_status=422,
            ) from exc

        profile: StyleProfile | None = None
        if auto_analyze:
            try:
                record, profile = library.analyze_and_create_profile(
                    record.id,
                    ffmpeg_path=ffmpeg_path,
                )
            except KaytieeError as exc:
                raise ReferenceImportError(
                    f"Đã tải video nhưng phân tích FFmpeg thất bại: {exc}",
                    error_code="analysis_failed",
                    http_status=422,
                ) from exc

        return URLImportResult(
            reference=record,
            style_profile=profile,
            source_kind="direct_url",
            message=(
                "Đã nhập video từ URL, kiểm tra FFprobe, trích khung hình và tạo Style Profile!"
                if profile is not None
                else "Đã nhập video từ URL và kiểm tra FFprobe thành công."
            ),
        )
    finally:
        close_fn = getattr(resp, "close", None)
        if callable(close_fn):
            close_fn()
        if temp_file is not None and temp_file.exists():
            temp_file.unlink(missing_ok=True)
