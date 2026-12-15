import os

import pytest

from kaytiee.core.errors import UnsafePathError
from kaytiee.core.paths import resolve_within, validate_filename, validate_input_file


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "sub").mkdir(parents=True)
    return r


def test_relative_path_inside_root(root):
    assert resolve_within(root, "sub/file.mp4") == (root / "sub" / "file.mp4").resolve()


def test_absolute_path_inside_root_allowed(root):
    target = root / "sub" / "a.png"
    assert resolve_within(root, target) == target.resolve()


@pytest.mark.parametrize(
    "bad",
    [
        "../outside.txt",
        "sub/../../outside.txt",
        "..\\..\\Windows\\System32",
        "C:relative.txt",
        "\\\\server\\share\\file.txt",
        "//server/share/file.txt",
        "sub/file.txt:hidden_stream",
        "",
        "   ",
    ],
)
def test_unsafe_paths_rejected(root, bad):
    with pytest.raises(UnsafePathError):
        resolve_within(root, bad)


def test_absolute_path_outside_root_rejected(root, tmp_path):
    with pytest.raises(UnsafePathError):
        resolve_within(root, tmp_path / "elsewhere.txt")


def test_symlink_escape_rejected(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation not permitted (needs Developer Mode or admin on Windows)")
    with pytest.raises(UnsafePathError):
        resolve_within(root, "link/secret.txt")


@pytest.mark.parametrize("name", ["video.mp4", "voice_vi.wav", "Thumb 01.png"])
def test_valid_filenames(name):
    assert validate_filename(name) == name


@pytest.mark.parametrize(
    "name", ["", ".", "..", "a/b", "a\\b", "CON", "nul.txt", "COM1.log", "x:y", "bad?.mp4", "end."]
)
def test_invalid_filenames(name):
    with pytest.raises(UnsafePathError):
        validate_filename(name)


def test_validate_input_file(root):
    f = root / "sub" / "clip.MP4"
    f.write_bytes(b"\x00" * 10)
    assert validate_input_file(root, "sub/clip.MP4", {".mp4"}, max_bytes=100) == f.resolve()


@pytest.mark.parametrize(
    ("content", "suffixes", "max_bytes"),
    [
        (b"data", {".png"}, 100),  # wrong type
        (b"", {".mp4"}, 100),  # empty
        (b"x" * 200, {".mp4"}, 100),  # too large
    ],
)
def test_validate_input_file_rejects(root, content, suffixes, max_bytes):
    (root / "f.mp4").write_bytes(content)
    with pytest.raises(UnsafePathError):
        validate_input_file(root, "f.mp4", suffixes, max_bytes)


def test_validate_input_file_missing(root):
    with pytest.raises(UnsafePathError):
        validate_input_file(root, "nope.mp4", {".mp4"}, 100)
