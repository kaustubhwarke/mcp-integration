"""Graph node implementations for the matching agent.

Each node is an async method that receives the :class:`MatchingState` and returns a
*partial* state update (LangGraph merges it). Nodes are deliberately small and single
-purpose so the workflow diagram reads 1:1 with the code, and so a failure is localised
to one node and recorded structurally in ``state['errors']`` rather than crashing the
run — the clearer error handling called for in prior feedback.

Filesystem access is exclusively through :class:`ToolGateway` (the MCP client). The LLM
is only invoked in :meth:`rank`. Retrieval uses the injected :class:`RagPipeline`.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..errors import ProfileMatcherError
from ..logging_config import get_logger
from ..observability import METRICS, span
from ..rag.pipeline import RagPipeline
from .gateway import ToolGateway
from .llm import Reasoner
from .state import MatchingState

log = get_logger("agent.nodes")


def _error_record(node: str, exc: Exception) -> dict[str, Any]:
    code = exc.code if isinstance(exc, ProfileMatcherError) else -32603
    return {"node": node, "kind": type(exc).__name__, "message": str(exc), "code": code}


class MatchingNodes:
    """Bundle of node callables sharing gateway / pipeline / reasoner dependencies."""

    def __init__(self, gateway: ToolGateway, pipeline: RagPipeline, reasoner: Reasoner) -> None:
        self.gateway = gateway
        self.pipeline = pipeline
        self.reasoner = reasoner

    # ------------------------------------------------------------------ #
    async def load_job(self, state: MatchingState) -> dict[str, Any]:
        """Read + extract the job description via MCP (handles txt/md/json/pdf)."""

        node = "load_job"
        with span(f"node.{node}"):
            try:
                path = state["job_path"]
                batch = await self.gateway.batch_extract([path])
                results = batch.get("results", [])
                if not results or not results[0].get("ok"):
                    raise ProfileMatcherError(
                        "could not extract job description",
                        data={"path": path, "detail": results[0].get("error") if results else None},
                    )
                text = results[0].get("text", "").strip()
                if not text:
                    raise ProfileMatcherError("job description is empty", data={"path": path})
                log.info("node.load_job.ok", chars=len(text))
                return {"job_text": text}
            except Exception as exc:  # noqa: BLE001
                log.warning("node.load_job.failed", error=str(exc))
                return {"status": "failed", "errors": [_error_record(node, exc)]}

    async def discover(self, state: MatchingState) -> dict[str, Any]:
        """Discover candidate resume files under the configured directory via MCP."""

        node = "discover"
        with span(f"node.{node}"):
            try:
                directory = state.get("resumes_dir", "resumes")
                paths = await self.gateway.list_resumes(directory)
                # Never treat the job description itself as a candidate.
                job = state.get("job_path")
                paths = [p for p in paths if p != job]
                log.info("node.discover.ok", count=len(paths), directory=directory)
                if not paths:
                    return {"candidate_paths": [], "status": "no_candidates"}
                return {"candidate_paths": paths}
            except Exception as exc:  # noqa: BLE001
                log.warning("node.discover.failed", error=str(exc))
                return {"status": "failed", "errors": [_error_record(node, exc)]}

    async def ingest(self, state: MatchingState) -> dict[str, Any]:
        """Extract candidate text via MCP batch_process, then index into the RAG store."""

        node = "ingest"
        with span(f"node.{node}"):
            try:
                paths = state["candidate_paths"]
                batch = await self.gateway.batch_extract(paths)
                indexed = 0
                errors: list[dict[str, Any]] = []
                for item in batch.get("results", []):
                    if not item.get("ok"):
                        errors.append({"node": node, "path": item.get("path"), "message": "extract failed", "code": -32004, "kind": "ExtractError"})
                        continue
                    text = item.get("text", "")
                    source = _basename(item.get("path", ""))
                    # Indexing is CPU-bound (embeddings) — run off the event loop.
                    indexed += await asyncio.to_thread(
                        self.pipeline.index_text,
                        source=source,
                        text=text,
                        extractor=item.get("extractor", "external"),
                        extra_metadata={"path": item.get("path")},
                    )
                METRICS.incr("agent.docs_ingested", value=len(paths))
                log.info("node.ingest.ok", indexed_chunks=indexed, docs=len(paths), extract_errors=len(errors))
                update: dict[str, Any] = {"indexed_chunks": indexed}
                if errors:
                    update["errors"] = errors  # non-fatal: some docs may still index
                if indexed == 0:
                    update["status"] = "no_candidates"
                return update
            except Exception as exc:  # noqa: BLE001
                log.warning("node.ingest.failed", error=str(exc))
                return {"status": "failed", "errors": [_error_record(node, exc)]}

    async def retrieve(self, state: MatchingState) -> dict[str, Any]:
        """Rank candidates against the job description via RAG retrieval."""

        node = "retrieve"
        with span(f"node.{node}"):
            try:
                top_n = int(state.get("top_n", 5))
                matches = await asyncio.to_thread(
                    self.pipeline.match_candidates, state["job_text"], k=max(20, top_n * 4), top_n=top_n
                )
                out = [m.as_dict() for m in matches]
                log.info("node.retrieve.ok", candidates=len(out))
                if not out:
                    return {"matches": [], "status": "no_candidates"}
                return {"matches": out}
            except Exception as exc:  # noqa: BLE001
                log.warning("node.retrieve.failed", error=str(exc))
                return {"status": "failed", "errors": [_error_record(node, exc)]}

    async def rank(self, state: MatchingState) -> dict[str, Any]:
        """Produce the LLM-ranked, justified shortlist (Claude, or offline stub)."""

        node = "rank"
        with span(f"node.{node}"):
            try:
                top_n = int(state.get("top_n", 5))
                result = await asyncio.to_thread(
                    self.reasoner.shortlist, state["job_text"], state["matches"], top_n
                )
                shortlist = [item.model_dump() for item in result.shortlist]
                log.info("node.rank.ok", shortlisted=len(shortlist), reasoner=self.reasoner.name)
                return {
                    "shortlist": shortlist,
                    "stats": {**state.get("stats", {}), "summary": result.summary, "reasoner": self.reasoner.name},
                }
            except Exception as exc:  # noqa: BLE001
                # Degrade gracefully: fall back to retrieval order rather than fail the run.
                log.warning("node.rank.degraded", error=str(exc))
                fallback = [
                    {
                        "source": m["source"],
                        "rank": i + 1,
                        "fit_score": round(m["score"] * 100, 1),
                        "strengths": [],
                        "gaps": [],
                        "recommendation": "review (LLM ranking unavailable)",
                    }
                    for i, m in enumerate(state.get("matches", []))
                ]
                return {
                    "shortlist": fallback,
                    "errors": [_error_record(node, exc)],
                    "stats": {**state.get("stats", {}), "summary": "LLM ranking failed; showing retrieval order.", "reasoner": "fallback"},
                }

    async def report(self, state: MatchingState) -> dict[str, Any]:
        """Render the markdown report and persist it via MCP write_file."""

        node = "report"
        with span(f"node.{node}"):
            # Render against the *final* status so the report reflects the completed run
            # rather than the transient pre-report state.
            completed_view = {**state, "status": "completed"}
            report = _render_report(completed_view)
            try:
                report_path = state.get("report_path", "reports/match_report.md")
                await self.gateway.write_file(report_path, report)
                log.info("node.report.ok", path=report_path, bytes=len(report))
                return {"report": report, "status": "completed"}
            except Exception as exc:  # noqa: BLE001
                log.warning("node.report.failed", error=str(exc))
                # The report content is still valuable even if persistence failed.
                failed_view = {**state, "status": "failed"}
                return {"report": _render_report(failed_view), "status": "failed", "errors": [_error_record(node, exc)]}

    async def finalize(self, state: MatchingState) -> dict[str, Any]:
        """Terminal node for failed / no-candidate runs: write a diagnostic report."""

        node = "finalize"
        with span(f"node.{node}"):
            report = _render_report(state)
            try:
                await self.gateway.write_file(state.get("report_path", "reports/match_report.md"), report)
            except Exception as exc:  # noqa: BLE001
                log.warning("node.finalize.write_failed", error=str(exc))
            status = state.get("status", "failed")
            log.info("node.finalize", status=status, errors=len(state.get("errors", [])))
            return {"report": report, "status": status}


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
def route_after(state: MatchingState, ok_next: str) -> str:
    """Route to ``ok_next`` unless the run has failed or found no candidates."""

    status = state.get("status")
    if status in {"failed", "no_candidates"}:
        return "finalize"
    return ok_next


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def _basename(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").split("/")[-1] or path


def _render_report(state: MatchingState) -> str:
    """Render a human-readable markdown match report from the final state."""

    lines: list[str] = []
    lines.append("# Candidate Match Report")
    lines.append("")
    lines.append(f"- **Run ID:** `{state.get('run_id', 'n/a')}`")
    lines.append(f"- **Job description:** `{state.get('job_path', 'n/a')}`")
    lines.append(f"- **Resumes scanned:** {len(state.get('candidate_paths', []))}")
    lines.append(f"- **Chunks indexed:** {state.get('indexed_chunks', 0)}")
    lines.append(f"- **Status:** `{state.get('status', 'unknown')}`")
    reasoner = state.get("stats", {}).get("reasoner")
    if reasoner:
        lines.append(f"- **Reasoner:** `{reasoner}`")
    lines.append("")

    summary = state.get("stats", {}).get("summary")
    if summary:
        lines.append("## Summary")
        lines.append("")
        lines.append(summary)
        lines.append("")

    shortlist = state.get("shortlist", [])
    if shortlist:
        lines.append("## Shortlist")
        lines.append("")
        for item in sorted(shortlist, key=lambda x: x.get("rank", 999)):
            lines.append(f"### {item.get('rank')}. {item.get('source')}  —  fit {item.get('fit_score')}/100")
            lines.append(f"- **Recommendation:** {item.get('recommendation', 'n/a')}")
            if item.get("strengths"):
                lines.append("- **Strengths:**")
                lines.extend(f"  - {s}" for s in item["strengths"])
            if item.get("gaps"):
                lines.append("- **Gaps:**")
                lines.extend(f"  - {g}" for g in item["gaps"])
            lines.append("")
    else:
        lines.append("_No candidates were shortlisted._")
        lines.append("")

    errors = state.get("errors", [])
    if errors:
        lines.append("## Diagnostics")
        lines.append("")
        for e in errors:
            lines.append(f"- `{e.get('node')}` — {e.get('kind')} ({e.get('code')}): {e.get('message')}")
        lines.append("")

    return "\n".join(lines)
