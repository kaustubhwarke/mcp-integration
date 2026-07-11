"""Tests for the LangGraph matching agent (offline, in-process gateway)."""

from __future__ import annotations

from pathlib import Path

import pytest

from profile_matcher.agent.llm import StubReasoner
from profile_matcher.agent.matching_agent import run_matching


async def test_end_to_end_completes_and_ranks(sandbox: Path) -> None:
    final = await run_matching(
        job_path="jobs/job.md",
        resumes_dir="resumes",
        top_n=3,
        gateway_mode="in_process",
    )
    assert final["status"] == "completed"
    assert final["indexed_chunks"] >= 3
    assert len(final["shortlist"]) == 3

    ranked = sorted(final["shortlist"], key=lambda x: x["rank"])
    # Backend/platform candidates outrank the frontend one for a backend role.
    assert ranked[0]["source"] in {"alice.md", "carol.json"}
    assert ranked[-1]["source"] == "bob.md"
    # A report was rendered and persisted via the gateway, reflecting the final status.
    assert "# Candidate Match Report" in final["report"]
    assert "`completed`" in final["report"]


async def test_no_candidates_finalizes_gracefully(sandbox: Path) -> None:
    (sandbox / "empty_dir").mkdir()
    final = await run_matching(
        job_path="jobs/job.md",
        resumes_dir="empty_dir",
        top_n=3,
        gateway_mode="in_process",
    )
    assert final["status"] == "no_candidates"
    assert final.get("shortlist", []) == []
    assert "# Candidate Match Report" in final["report"]


async def test_missing_job_fails_cleanly(sandbox: Path) -> None:
    final = await run_matching(
        job_path="jobs/does_not_exist.md",
        resumes_dir="resumes",
        top_n=3,
        gateway_mode="in_process",
    )
    assert final["status"] == "failed"
    assert final["errors"]
    assert final["errors"][0]["node"] == "load_job"


def test_llm_error_retry_classification() -> None:
    from profile_matcher.agent.llm import _is_retryable_llm_error

    class _HttpErr(Exception):
        def __init__(self, status: int) -> None:
            self.status_code = status

    # Transient → retry.
    assert _is_retryable_llm_error(_HttpErr(429)) is True
    assert _is_retryable_llm_error(_HttpErr(503)) is True
    # Permanent client errors (incl. 400 billing/credit) → do NOT retry.
    assert _is_retryable_llm_error(_HttpErr(400)) is False
    assert _is_retryable_llm_error(_HttpErr(401)) is False
    assert _is_retryable_llm_error(_HttpErr(404)) is False
    # Unknown shape → fail fast (no retry).
    assert _is_retryable_llm_error(Exception("mystery")) is False


def test_stub_reasoner_shape() -> None:
    reasoner = StubReasoner()
    result = reasoner.shortlist(
        "python kafka aws",
        [{"source": "a.md", "score": 0.8, "matched_chunks": 2, "top_snippet": "python kafka aws expert"}],
        top_n=1,
    )
    assert len(result.shortlist) == 1
    item = result.shortlist[0]
    assert item.source == "a.md" and item.rank == 1 and 0 <= item.fit_score <= 100
