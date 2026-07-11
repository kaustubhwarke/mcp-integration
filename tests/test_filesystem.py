"""Unit tests for the sandboxed filesystem — the security-critical core of Part A."""

from __future__ import annotations

from pathlib import Path

import pytest

from profile_matcher.errors import NotFoundError, PathNotAllowedError, PayloadTooLargeError
from profile_matcher.mcp_server.filesystem import SandboxedFileSystem


@pytest.fixture()
def fs(sandbox: Path) -> SandboxedFileSystem:
    return SandboxedFileSystem(sandbox)


def test_read_and_metadata(fs: SandboxedFileSystem) -> None:
    content = fs.read_file("resumes/alice.md")
    assert "Backend Engineer" in content
    meta = fs.get_file_metadata("resumes/alice.md")
    assert meta.is_file and meta.size_bytes > 0 and meta.suffix == ".md"


def test_write_creates_parents(fs: SandboxedFileSystem) -> None:
    meta = fs.write_file("nested/deep/out.txt", "hello")
    assert meta.path == "nested/deep/out.txt"
    assert fs.read_file("nested/deep/out.txt") == "hello"


@pytest.mark.parametrize("evil", ["../../etc/passwd", "/etc/passwd", "resumes/../../../secret"])
def test_path_traversal_rejected(fs: SandboxedFileSystem, evil: str) -> None:
    with pytest.raises(PathNotAllowedError):
        fs.resolve(evil)


def test_file_exists_never_raises_on_escape(fs: SandboxedFileSystem) -> None:
    # An out-of-sandbox path reads as "not present", not an exception.
    assert fs.file_exists("../../../nope") is False
    assert fs.file_exists("resumes/alice.md") is True


def test_missing_file_raises_not_found(fs: SandboxedFileSystem) -> None:
    with pytest.raises(NotFoundError):
        fs.read_file("resumes/ghost.md")


def test_search_and_resume_discovery(fs: SandboxedFileSystem) -> None:
    md = fs.search_files("*.md", rel_path="resumes")
    assert "resumes/alice.md" in md and "resumes/bob.md" in md
    resumes = fs.list_resume_files()
    assert "resumes/carol.json" in resumes  # json counts as a resume doc


def test_max_read_bytes_guard(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox, max_read_bytes=10)
    fs.write_file("big.txt", "x" * 100)
    with pytest.raises(PayloadTooLargeError):
        fs.read_file("big.txt")


def test_relative_paths_returned_not_absolute(fs: SandboxedFileSystem) -> None:
    entries = fs.list_directory("resumes")
    for e in entries:
        assert not Path(e.path).is_absolute()
        assert e.path.startswith("resumes/")
