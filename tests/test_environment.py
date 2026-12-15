import shutil
import subprocess

import pytest

from kaytiee.config.settings import VideoEncoderPreference
from kaytiee.services import environment as env
from kaytiee.services.environment import CheckStatus, resolve_video_encoder, run_healthcheck

ENCODERS_OUTPUT = """Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264 / AVC
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder (codec h264)
 A....D aac                  AAC (Advanced Audio Coding)
"""


class FakeRunner:
    def __init__(self, nvenc_ok: bool = True, encoders: str = ENCODERS_OUTPUT):
        self.nvenc_ok = nvenc_ok
        self.encoders = encoders
        self.calls: list[list[str]] = []

    def __call__(self, args, timeout):
        self.calls.append(args)
        if "-version" in args:
            return subprocess.CompletedProcess(args, 0, "ffmpeg version 8.1.2\n", "")
        if "-encoders" in args:
            return subprocess.CompletedProcess(args, 0, self.encoders, "")
        if "h264_nvenc" in args:
            rc = 0 if self.nvenc_ok else 1
            return subprocess.CompletedProcess(args, rc, "", "" if rc == 0 else "No NVENC device")
        raise AssertionError(f"unexpected call {args}")


@pytest.fixture
def fake_tools(monkeypatch):
    monkeypatch.setattr(env.shutil, "which", lambda name: f"C:/tools/{name}.exe")


def by_name(results):
    return {r.name: r for r in results}


def test_list_encoders_parses_rows():
    runner = FakeRunner()
    assert env.list_encoders("ffmpeg", runner) == {"libx264", "h264_nvenc", "aac"}


def test_healthcheck_all_ok_selects_nvenc(settings, fake_tools):
    results = by_name(run_healthcheck(settings, runner=FakeRunner()))
    assert all(r.status is not CheckStatus.FAIL for r in results.values())
    assert results["nvenc_test"].status is CheckStatus.OK
    assert "h264_nvenc" in results["video_encoder"].detail


def test_healthcheck_falls_back_to_cpu(settings, fake_tools):
    results = by_name(run_healthcheck(settings, runner=FakeRunner(nvenc_ok=False)))
    assert results["nvenc_test"].status is CheckStatus.WARN
    assert "No NVENC device" in results["nvenc_test"].detail
    assert results["video_encoder"].detail.startswith("libx264")
    assert results["video_encoder"].status is CheckStatus.OK


def test_healthcheck_skips_gpu_test(settings, fake_tools):
    runner = FakeRunner()
    results = by_name(run_healthcheck(settings, gpu_test=False, runner=runner))
    assert "nvenc_test" not in results
    assert not any("h264_nvenc" in call for call in runner.calls)


def test_missing_ffmpeg_fails(settings, monkeypatch):
    monkeypatch.setattr(env.shutil, "which", lambda name: None)
    results = by_name(run_healthcheck(settings, runner=FakeRunner()))
    assert results["ffmpeg"].status is CheckStatus.FAIL
    assert "video_encoder" not in results


def test_blocked_executable_reported(settings, fake_tools):
    def blocked(args, timeout):
        raise OSError(4551, "An Application Control policy has blocked this file")

    results = by_name(run_healthcheck(settings, runner=blocked))
    assert results["ffmpeg"].status is CheckStatus.FAIL
    assert "Application Control" in results["ffmpeg"].detail


@pytest.mark.parametrize(
    ("pref", "encoders", "works", "expected", "status"),
    [
        (VideoEncoderPreference.AUTO, {"h264_nvenc", "libx264"}, True, "h264_nvenc", "ok"),
        (VideoEncoderPreference.AUTO, {"h264_nvenc", "libx264"}, None, "libx264", "ok"),
        (VideoEncoderPreference.CPU, {"h264_nvenc", "libx264"}, True, "libx264", "ok"),
        (VideoEncoderPreference.NVENC, {"libx264"}, None, "h264_nvenc", "fail"),
        (VideoEncoderPreference.NVENC, {"h264_nvenc"}, False, "h264_nvenc", "fail"),
        (VideoEncoderPreference.AUTO, set(), None, "No usable", "fail"),
    ],
)
def test_resolve_video_encoder(pref, encoders, works, expected, status):
    r = resolve_video_encoder(pref, encoders, works)
    assert expected in r.detail
    assert r.status == status


def test_storage_check_creates_dirs(settings):
    assert env.check_storage(settings).status is CheckStatus.OK
    assert settings.temp_dir.is_dir()


def test_disk_warns_below_threshold(tmp_path):
    from kaytiee.config.settings import load_settings

    s = load_settings(home=tmp_path, min_free_disk_gb=10**9)
    assert env.check_disk(s).status is CheckStatus.WARN


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_real_ffmpeg_healthcheck(settings):
    results = by_name(run_healthcheck(settings, gpu_test=True))
    assert results["ffmpeg"].status is CheckStatus.OK
    assert results["video_encoder"].status is CheckStatus.OK
