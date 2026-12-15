"""Security, unit, and end-to-end integration tests for Reference Video URL Import."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from kaytiee.api.app import create_app  # noqa: E402
from kaytiee.config.settings import Settings  # noqa: E402
from kaytiee.core.credentials import MemoryCredentialStore  # noqa: E402
from kaytiee.modules.reference.library import ReferenceLibrary  # noqa: E402
from kaytiee.modules.reference.url_importer import (  # noqa: E402
    ReferenceImportError,
    _SafeRedirectHandler,
    import_reference_from_url,
    validate_public_media_url,
)


def _public_dns(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


class _FakeStreamResponse:
    def __init__(
        self,
        data: bytes,
        *,
        content_type: str = "video/mp4",
        url: str = "https://cdn.example.com/clip.mp4",
        content_length: int | None = None,
    ) -> None:
        self._buf = io.BytesIO(data)
        self._url = url
        self.headers = {"Content-Type": content_type}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def geturl(self) -> str:
        return self._url

    def close(self) -> None:
        self._buf.close()


def _generate_tiny_mp4(dest: Path) -> bytes:
    """Create a real 2-second 320x180 H.264 MP4 using FFmpeg for genuine ffprobe/analysis tests."""
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x180:rate=12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return dest.read_bytes()


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(home=tmp_path, storage_dir=tmp_path / "storage", log_to_file=False)


def test_invalid_urls_and_ssrf_targets_rejected():
    bad_urls = [
        "not-a-url",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/video.mp4",
        "http://localhost/video.mp4",
        "http://127.0.0.1/video.mp4",
        "https://192.168.1.50/video.mp4",
        "https://10.0.0.5/video.mp4",
        "https://[::1]/video.mp4",
        "https://cdn.example.com:8080/video.mp4",
    ]
    for bad in bad_urls:
        with pytest.raises(ReferenceImportError) as exc_info:
            validate_public_media_url(bad, dns_resolver=_public_dns)
        assert exc_info.value.error_code == "invalid_url", bad

    # DNS resolving to private IP is also rejected
    with pytest.raises(ReferenceImportError) as exc_info:
        validate_public_media_url(
            "https://rebind.example.com/clip.mp4",
            dns_resolver=lambda _h, _p: ["169.254.169.254"],
        )
    assert exc_info.value.error_code == "invalid_url"


def test_redirect_to_private_ip_and_https_downgrade_blocked():
    handler = _SafeRedirectHandler(
        initial_https=True,
        dns_resolver=lambda host, _port: ["10.0.0.8"] if "internal" in host else ["93.184.216.34"],
    )
    req = urllib.request.Request("https://cdn.example.com/start.mp4")

    # Redirect to private IP hostname
    with pytest.raises(ReferenceImportError) as exc_info:
        handler.redirect_request(req, None, 302, "Found", {}, "https://internal.corp/secret.mp4")
    assert exc_info.value.error_code == "invalid_url"

    # HTTPS -> HTTP downgrade
    handler2 = _SafeRedirectHandler(initial_https=True, dns_resolver=_public_dns)
    with pytest.raises(ReferenceImportError) as exc_info2:
        handler2.redirect_request(req, None, 302, "Found", {}, "http://cdn.example.com/plain.mp4")
    assert exc_info2.value.error_code == "invalid_url"


def test_unsupported_platform_rejected_cleanly(tmp_path: Path):
    settings = _make_settings(tmp_path)
    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
        reference_dns_resolver=_public_dns,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/references/import-url",
            json={"url": "https://www.tiktok.com/@creator/video/123456789"},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error_code"] == "unsupported_platform"


def test_oversized_file_and_network_timeout_and_invalid_content(tmp_path: Path):
    lib = ReferenceLibrary(tmp_path / "storage")
    temp_dir = tmp_path / "temp"

    # 1. Oversized file via Content-Length
    with pytest.raises(ReferenceImportError) as exc_len:
        import_reference_from_url(
            url="https://cdn.example.com/huge.mp4",
            library=lib,
            temp_dir=temp_dir,
            max_bytes=1024,
            dns_resolver=_public_dns,
            opener=lambda _u, _t: _FakeStreamResponse(b"x" * 10, content_length=2048),
        )
    assert exc_len.value.error_code == "file_too_large"
    assert exc_len.value.http_status == 413

    # 2. Oversized file mid-stream (without Content-Length)
    with pytest.raises(ReferenceImportError) as exc_stream:
        import_reference_from_url(
            url="https://cdn.example.com/huge_stream.mp4",
            library=lib,
            temp_dir=temp_dir,
            max_bytes=1024,
            dns_resolver=_public_dns,
            opener=lambda _u, _t: _FakeStreamResponse(b"x" * 2048),
        )
    assert exc_stream.value.error_code == "file_too_large"
    assert list(temp_dir.glob("*")) == []  # temp file cleaned up

    # 3. Network timeout
    def _raise_timeout(_u: str, _t: float):
        raise ReferenceImportError(
            "Hết thời gian chờ khi tải video từ URL (timeout).",
            error_code="download_blocked",
            http_status=504,
        )

    with pytest.raises(ReferenceImportError) as exc_to:
        import_reference_from_url(
            url="https://cdn.example.com/slow.mp4",
            library=lib,
            temp_dir=temp_dir,
            dns_resolver=_public_dns,
            opener=_raise_timeout,
        )
    assert exc_to.value.error_code == "download_blocked"
    assert exc_to.value.http_status == 504

    # 4. HTML page disguised as .mp4 -> invalid_video_content
    with pytest.raises(ReferenceImportError) as exc_html:
        import_reference_from_url(
            url="https://cdn.example.com/fake.mp4",
            library=lib,
            temp_dir=temp_dir,
            dns_resolver=_public_dns,
            opener=lambda _u, _t: _FakeStreamResponse(
                b"<html><body>Not a video</body></html>",
                content_type="text/html; charset=utf-8",
            ),
        )
    assert exc_html.value.error_code == "invalid_video_content"


def test_youtube_oembed_compliant_import_and_duplicate_check(tmp_path: Path):
    settings = _make_settings(tmp_path)

    def fake_opener(url: str, _timeout: float):
        if "youtube.com/oembed" in url:
            body = json.dumps(
                {
                    "title": "Stickman Storytelling Pacing Study",
                    "author_name": "Demo Studio",
                    "width": 200,
                    "height": 113,
                    "thumbnail_url": "https://i.ytimg.com/vi/abc123/hqdefault.jpg",
                }
            ).encode("utf-8")
            return _FakeStreamResponse(body, content_type="application/json", url=url)
        return _FakeStreamResponse(b"\xff\xd8\xff\xe0fakejpeg", content_type="image/jpeg", url=url)

    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
        reference_dns_resolver=_public_dns,
        reference_url_opener=fake_opener,
    )
    with TestClient(app) as client:
        yt_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        res = client.post("/api/references/import-url", json={"url": yt_url})
        assert res.status_code == 201, res.text
        data = res.json()
        assert data["source_kind"] == "youtube_oembed"
        assert data["reference"]["source_type"] == "youtube_oembed"
        assert data["reference"]["analysis_status"] == "metadata_only"
        assert data["style_profile"]["analysis_mode"] == "youtube_metadata"

        # Duplicate URL returns 409 with existing_reference_id
        dup = client.post("/api/references/import-url", json={"url": yt_url})
        assert dup.status_code == 409
        assert dup.json()["detail"]["error_code"] == "duplicate_reference"
        assert dup.json()["detail"]["existing_reference_id"] == data["reference"]["id"]


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/ffprobe required for real direct MP4 URL import & analysis",
)
def test_direct_mp4_url_import_analysis_duplicate_and_upload_preserved(tmp_path: Path):
    mp4_bytes = _generate_tiny_mp4(tmp_path / "sample.mp4")
    settings = _make_settings(tmp_path)

    def fake_mp4_opener(url: str, _timeout: float):
        return _FakeStreamResponse(mp4_bytes, content_type="video/mp4", url=url)

    app = create_app(
        settings,
        credential_store=MemoryCredentialStore(),
        start_worker=False,
        reference_dns_resolver=_public_dns,
        reference_url_opener=fake_mp4_opener,
    )
    with TestClient(app) as client:
        # 1. Valid direct MP4 URL -> downloads, probes, extracts frames, creates Style Profile
        mp4_url = "https://cdn.example.com/videos/demo_clip.mp4"
        res = client.post(
            "/api/references/import-url",
            json={"url": mp4_url, "display_name": "Direct Demo Clip", "auto_analyze": True},
        )
        assert res.status_code == 201, res.text
        payload = res.json()
        ref = payload["reference"]
        assert payload["source_kind"] == "direct_url"
        assert ref["source_type"] == "direct_url"
        assert ref["source_url"] == mp4_url
        assert ref["analysis_status"] == "analyzed"
        assert ref["metadata"]["width"] == 320
        assert ref["metadata"]["height"] == 180
        assert ref["contact_sheet_url"] is not None
        assert payload["style_profile"] is not None
        assert payload["style_profile"]["reference_id"] == ref["id"]

        # 2. Visible in Reference Library and Style Profiles
        refs = client.get("/api/references").json()
        assert refs["count"] == 1
        profiles = client.get("/api/style-profiles").json()
        assert profiles["count"] == 1

        # 3. Duplicate URL rejected
        dup_url = client.post("/api/references/import-url", json={"url": mp4_url})
        assert dup_url.status_code == 409
        assert dup_url.json()["detail"]["error_code"] == "duplicate_reference"

        # 4. Duplicate identical video bytes from a different URL also rejected
        dup_bytes = client.post(
            "/api/references/import-url",
            json={"url": "https://cdn.example.com/videos/mirror_copy.mp4"},
        )
        assert dup_bytes.status_code == 409
        assert dup_bytes.json()["detail"]["error_code"] == "duplicate_reference"

        # 5. Existing file upload endpoint remains fully functional
        up = client.post(
            "/api/references/upload",
            content=mp4_bytes,
            headers={"x-filename": "manual_upload.mp4", "x-display-name": "Manual Upload"},
        )
        assert up.status_code == 201, up.text
        assert up.json()["source_type"] == "upload"
        assert client.get("/api/references").json()["count"] == 2
