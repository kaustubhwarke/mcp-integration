"""LLM reasoning layer for the agent.

The only place the agent invokes a language model is the ranking/explanation step:
given the job description and the RAG-retrieved candidate evidence, produce a ranked
shortlist with concrete strengths, gaps, and a recommendation. Retrieval does the
heavy lifting of *finding* candidates; the LLM does the *judgement and articulation*.

Two implementations behind one :class:`Reasoner` protocol:

* :class:`ClaudeReasoner` — Anthropic Claude via ``langchain-anthropic`` with structured
  output, wrapped in retry/observability.
* :class:`StubReasoner` — deterministic, dependency-free ranking used when no API key is
  present (offline dev/CI). Keeps the whole graph runnable without a live model.
"""

from __future__ import annotations

import os
from typing import Any, Protocol

from pydantic import BaseModel, Field

from ..config import LLMSettings, get_settings
from ..errors import ProfileMatcherError, UpstreamProviderError
from ..logging_config import get_logger
from ..observability import METRICS, retryable, span

log = get_logger("agent.llm")


# --------------------------------------------------------------------------- #
# Structured output schema
# --------------------------------------------------------------------------- #
class ShortlistItem(BaseModel):
    """One ranked candidate with justification."""

    source: str = Field(description="resume file name")
    rank: int = Field(description="1-based rank, 1 = best fit")
    fit_score: float = Field(description="0-100 overall fit score")
    strengths: list[str] = Field(default_factory=list, description="specific strengths vs the job")
    gaps: list[str] = Field(default_factory=list, description="notable gaps or missing requirements")
    recommendation: str = Field(description="one-line hiring recommendation")


class ShortlistResult(BaseModel):
    """The full ranked shortlist plus an overall summary."""

    summary: str = Field(description="2-3 sentence overview of the candidate pool vs the role")
    shortlist: list[ShortlistItem] = Field(default_factory=list)


class Reasoner(Protocol):
    name: str

    def shortlist(self, job_text: str, candidates: list[dict[str, Any]], top_n: int) -> ShortlistResult: ...


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #
_SYSTEM = (
    "You are an expert technical recruiter. Given a job description and a set of "
    "candidate resume excerpts (already retrieved as most-relevant by a semantic "
    "search), rank the candidates by fit for the role. Be specific and evidence-based: "
    "cite concrete skills/experience from the excerpts. Never invent facts not present "
    "in the excerpts. Return at most the requested number of candidates."
)


def _render_candidates(candidates: list[dict[str, Any]]) -> str:
    blocks = []
    for i, c in enumerate(candidates, 1):
        blocks.append(
            f"### Candidate {i}: {c.get('source')}\n"
            f"retrieval_score: {c.get('score')}\n"
            f"matched_chunks: {c.get('matched_chunks')}\n"
            f"excerpt:\n{c.get('top_snippet', '')}\n"
        )
    return "\n".join(blocks)


def _build_user_prompt(job_text: str, candidates: list[dict[str, Any]], top_n: int) -> str:
    return (
        f"JOB DESCRIPTION:\n{job_text.strip()}\n\n"
        f"CANDIDATES (retrieved by semantic search, best-first):\n"
        f"{_render_candidates(candidates)}\n\n"
        f"Rank the top {top_n} candidates for this role."
    )


# --------------------------------------------------------------------------- #
# Error classification
# --------------------------------------------------------------------------- #
def _is_retryable_llm_error(exc: Exception) -> bool:
    """Return True only for transient LLM failures worth retrying.

    Retryable: rate limits (429), server errors (5xx), and connection/timeout faults.
    Non-retryable: all other 4xx (400 bad-request incl. *billing/credit* errors, 401
    auth, 403 permission, 404) — these fail identically on every attempt, so retrying
    them just wastes time and spams logs.
    """

    # Prefer a structured HTTP status if the SDK exposes one.
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)

    try:
        import anthropic  # type: ignore

        if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError, anthropic.RateLimitError)):
            return True
        if isinstance(exc, anthropic.APIStatusError):
            status = status or exc.status_code
        # Deterministic client errors — never retry.
        if isinstance(exc, (anthropic.BadRequestError, anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError)):
            return False
    except Exception:  # noqa: BLE001 - anthropic may be absent in some paths
        pass

    if isinstance(status, int):
        return status == 429 or status >= 500

    # Unknown shape: err on the side of not retrying so failures surface fast to the
    # graceful fallback rather than looping on a permanent error.
    return False


# --------------------------------------------------------------------------- #
# Claude implementation
# --------------------------------------------------------------------------- #
class ClaudeReasoner:
    name = "anthropic"

    def __init__(self, settings: LLMSettings) -> None:
        try:
            from langchain_anthropic import ChatAnthropic  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise UpstreamProviderError("langchain-anthropic not installed") from exc

        self._settings = settings
        self._llm = ChatAnthropic(
            model=settings.model,
            max_tokens=settings.max_tokens,
            temperature=settings.temperature,
            timeout=120,
            max_retries=0,  # we own retries via @retryable for uniform observability
        )
        # Structured output guarantees a parseable shortlist (no brittle regex parsing).
        self._structured = self._llm.with_structured_output(ShortlistResult)
        log.info("reasoner.claude.init", model=settings.model)

    @retryable()
    def shortlist(self, job_text: str, candidates: list[dict[str, Any]], top_n: int) -> ShortlistResult:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = [
            SystemMessage(content=_SYSTEM),
            HumanMessage(content=_build_user_prompt(job_text, candidates, top_n)),
        ]
        try:
            with span("llm.shortlist", model=self._settings.model), METRICS.timer("llm.shortlist"):
                result = self._structured.invoke(messages)
            METRICS.incr("llm.calls", provider=self.name)
            if isinstance(result, ShortlistResult):
                return result
            # with_structured_output may return a dict depending on version.
            return ShortlistResult.model_validate(result)
        except Exception as exc:  # noqa: BLE001
            METRICS.incr("llm.errors", provider=self.name)
            # Only transient failures (429 / 5xx / network) are worth retrying. Permanent
            # client errors — bad request, auth, permission, and billing/credit 400s —
            # will fail identically on every retry, so surface them immediately as a
            # non-retryable error (which the rank node turns into a graceful fallback).
            if _is_retryable_llm_error(exc):
                raise UpstreamProviderError(f"claude shortlist failed (transient): {exc}") from exc
            raise ProfileMatcherError(f"claude shortlist failed (non-retryable): {exc}") from exc


# --------------------------------------------------------------------------- #
# Deterministic offline stub
# --------------------------------------------------------------------------- #
class StubReasoner:
    """Offline, deterministic reasoner used when no LLM key is available.

    Preserves the retrieval ranking and produces plausible, evidence-derived text so the
    full graph, report, and tests run without a network call. Clearly labelled so nobody
    mistakes its output for real model judgement.
    """

    name = "stub"

    def shortlist(self, job_text: str, candidates: list[dict[str, Any]], top_n: int) -> ShortlistResult:
        job_terms = _keywords(job_text)
        items: list[ShortlistItem] = []
        for rank, c in enumerate(sorted(candidates, key=lambda x: x.get("score", 0), reverse=True)[:top_n], 1):
            snippet = c.get("top_snippet", "")
            snippet_terms = _keywords(snippet)
            overlap = sorted(job_terms & snippet_terms)
            missing = sorted(job_terms - snippet_terms)[:5]
            items.append(
                ShortlistItem(
                    source=c.get("source", "unknown"),
                    rank=rank,
                    fit_score=round(min(100.0, float(c.get("score", 0)) * 100), 1),
                    strengths=[f"matches: {t}" for t in overlap[:5]] or ["semantic match to role"],
                    gaps=[f"not evidenced: {t}" for t in missing] or ["none detected from excerpt"],
                    recommendation="advance to screen" if rank <= max(1, top_n // 2) else "hold",
                )
            )
        return ShortlistResult(
            summary=(
                f"[offline stub reasoner] Ranked {len(items)} of {len(candidates)} candidates by "
                f"semantic retrieval score against the role. Set ANTHROPIC_API_KEY for LLM-grade reasoning."
            ),
            shortlist=items,
        )


def _keywords(text: str) -> set[str]:
    import re

    stop = {"the", "and", "for", "with", "you", "are", "our", "will", "have", "this", "that", "from", "your"}
    return {w for w in re.findall(r"[a-zA-Z][a-zA-Z+#.]{2,}", (text or "").lower()) if w not in stop}


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #
def get_reasoner(settings: LLMSettings | None = None) -> Reasoner:
    """Build the configured reasoner, auto-falling back to the stub when offline.

    The stub is engaged only when the provider is ``stub``, ``force_stub`` is set, or no
    ``ANTHROPIC_API_KEY`` is present — never silently masking a real provider error at
    runtime.
    """

    settings = settings or get_settings().llm
    if settings.provider == "stub" or settings.force_stub:
        log.info("reasoner.stub.selected", reason="config")
        return StubReasoner()
    if settings.provider == "anthropic":
        if not os.getenv("ANTHROPIC_API_KEY"):
            log.warning("reasoner.stub.selected", reason="no ANTHROPIC_API_KEY")
            return StubReasoner()
        return ClaudeReasoner(settings)
    log.warning("reasoner.stub.selected", reason=f"unknown provider {settings.provider}")
    return StubReasoner()
