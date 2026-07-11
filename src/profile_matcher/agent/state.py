"""LangGraph state schema for the matching agent.

The state is the single source of truth threaded through every node. It is a
``TypedDict`` (LangGraph's native state type) so the checkpointer can serialise it. The
``errors`` channel uses an additive reducer so failures from any node accumulate rather
than overwrite — critical for post-hoc diagnosis of partial runs.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class MatchingState(TypedDict, total=False):
    """State passed between graph nodes.

    Inputs (set by the caller):
        run_id:        unique id for this run (also the checkpoint thread id).
        job_path:      sandbox-relative path to the job description document.
        resumes_dir:   sandbox-relative directory to scan for resumes.
        top_n:         number of candidates to shortlist.
        report_path:   sandbox-relative path to write the final report to.

    Populated by nodes:
        job_text:        extracted job-description text.
        candidate_paths: discovered resume paths.
        indexed_chunks:  number of RAG chunks indexed this run.
        matches:         RAG candidate matches (ranked by retrieval score).
        shortlist:       final LLM-ranked shortlist with rationale.
        report:          rendered markdown report.
        status:          terminal status: "completed" | "failed" | "no_candidates".
        errors:          accumulated structured error records.
        stats:           timing/metrics captured during the run.
    """

    # --- inputs ---
    run_id: str
    job_path: str
    resumes_dir: str
    top_n: int
    report_path: str

    # --- working / outputs ---
    job_text: str
    candidate_paths: list[str]
    indexed_chunks: int
    matches: list[dict[str, Any]]
    shortlist: list[dict[str, Any]]
    report: str
    status: str
    errors: Annotated[list[dict[str, Any]], operator.add]
    stats: dict[str, Any]
