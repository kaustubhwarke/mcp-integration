"""End-to-end integration test over the real MCP client/server boundary.

Unlike the other agent tests (which use the in-process gateway), this launches the
Part A server as a stdio subprocess and drives it through the MCP client gateway,
exercising the JSON-RPC protocol, tool discovery, resource reads, and the write-back —
the full Part A + Part B contract.

Marked ``integration`` and skipped automatically if ``langchain-mcp-adapters`` is not
installed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("langchain_mcp_adapters", reason="MCP client adapters not installed")

from profile_matcher.agent.matching_agent import run_matching  # noqa: E402

pytestmark = pytest.mark.integration


async def test_full_stack_over_mcp(sandbox: Path) -> None:
    final = await run_matching(
        job_path="jobs/job.md",
        resumes_dir="resumes",
        top_n=3,
        gateway_mode="mcp",
    )
    assert final["status"] == "completed"
    assert len(final["shortlist"]) == 3
    ranked = sorted(final["shortlist"], key=lambda x: x["rank"])
    assert ranked[-1]["source"] == "bob.md"
