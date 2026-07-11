"""Tests for document extraction and chunking."""

from __future__ import annotations

from pathlib import Path

import pytest

from profile_matcher.errors import NotFoundError, UnsupportedError
from profile_matcher.rag.extractors import chunk_text, extract_document


def test_extract_markdown(sandbox: Path) -> None:
    doc = extract_document(sandbox / "resumes" / "alice.md")
    assert doc.extractor == "text"
    assert "Python" in doc.text


def test_extract_json_renders_structure(sandbox: Path) -> None:
    doc = extract_document(sandbox / "resumes" / "carol.json")
    assert doc.extractor == "json"
    # Structured fields should be rendered as readable text, not raw JSON punctuation.
    assert "Kafka" in doc.text and "PostgreSQL" in doc.text
    assert "{" not in doc.text  # not a raw dump


def test_unsupported_type(tmp_path: Path) -> None:
    p = tmp_path / "photo.png"
    p.write_bytes(b"\x89PNG")
    with pytest.raises(UnsupportedError):
        extract_document(p)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        extract_document(tmp_path / "nope.txt")


def test_chunking_overlap_and_bounds() -> None:
    text = " ".join(f"word{i}" for i in range(500))
    chunks = chunk_text(text, chunk_size=200, overlap=40)
    assert len(chunks) > 1
    assert all(len(c) <= 220 for c in chunks)  # allow small word-boundary slack
    # Reassembled coverage: every original word appears somewhere.
    joined = " ".join(chunks)
    assert "word0" in joined and "word499" in joined


def test_chunking_small_text_single_chunk() -> None:
    assert chunk_text("short", chunk_size=100, overlap=10) == ["short"]


def test_chunking_rejects_bad_overlap() -> None:
    with pytest.raises(ValueError):
        chunk_text("abc", chunk_size=10, overlap=10)
