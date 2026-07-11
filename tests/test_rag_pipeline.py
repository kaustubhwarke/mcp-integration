"""Tests for the RAG pipeline: indexing, retrieval, and candidate ranking."""

from __future__ import annotations

from pathlib import Path

from profile_matcher.rag.pipeline import RagPipeline


def _fresh_pipeline() -> RagPipeline:
    p = RagPipeline()
    p.reset()
    return p


def test_index_and_retrieve(sandbox: Path) -> None:
    p = _fresh_pipeline()
    n = p.index_document(sandbox / "resumes" / "alice.md")
    assert n >= 1
    assert p.count() == n
    hits = p.retrieve("python kafka postgresql aws", k=3)
    assert hits and hits[0].source == "alice.md"


def test_match_candidates_ranks_backend_over_frontend(sandbox: Path) -> None:
    p = _fresh_pipeline()
    p.index_document(sandbox / "resumes" / "alice.md")
    p.index_document(sandbox / "resumes" / "bob.md")
    p.index_document(sandbox / "resumes" / "carol.json")

    job = (sandbox / "jobs" / "job.md").read_text(encoding="utf-8")
    matches = p.match_candidates(job, top_n=3)
    sources = [m.source for m in matches]
    assert sources[0] in {"alice.md", "carol.json"}
    # The frontend resume must not outrank a backend one for a backend role.
    assert sources.index("bob.md") == len(sources) - 1


def test_index_text_seam(sandbox: Path) -> None:
    # The agent indexes text obtained over MCP (never touching disk here).
    p = _fresh_pipeline()
    n = p.index_text(source="x.md", text="python kafka aws postgresql " * 50, extractor="external")
    assert n >= 1 and p.count() == n


def test_empty_text_indexes_nothing(sandbox: Path) -> None:
    p = _fresh_pipeline()
    assert p.index_text(source="empty.md", text="   ") == 0
