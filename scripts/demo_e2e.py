#!/usr/bin/env python
"""End-to-end demonstration — Part A + Part B in one run (for the demo video).

Runs, in sequence:

  PART A — the MCP filesystem server surface, driven directly as an MCP client:
           tool discovery, the resumes://index resource, batch_process, watch_directory.

  PART B — the full LangGraph matching agent, which *itself* launches the Part A server
           as a subprocess and drives it over MCP: discover → ingest → retrieve →
           rank (Claude or offline stub) → write report. Prints the ranked shortlist and
           the generated report.

Run (repo root, venv activated):

    python scripts/demo_e2e.py

    # deterministic / offline (recommended for recording — no API key, no network):
    #   PowerShell:
    #     $env:PM_LLM__FORCE_STUB="true"; $env:PM_EMBEDDING__PROVIDER="hash"; $env:PM_VECTOR_STORE__PROVIDER="disk"
    #     python scripts/demo_e2e.py
    #   With Claude reasoning: set ANTHROPIC_API_KEY (or put it in .env) and just run it.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "scripts"))

# Part A demo (reused verbatim).
from demo_mcp_client import main as run_part_a_demo  # noqa: E402

from profile_matcher.agent.matching_agent import run_matching  # noqa: E402
from profile_matcher.config import get_settings  # noqa: E402
from profile_matcher.logging_config import configure_logging  # noqa: E402


def _rule(title: str) -> None:
    print("\n" + "#" * 74)
    print(f"#  {title}")
    print("#" * 74)


async def main() -> None:
    # UTF-8 stdout so the report's em-dashes render on a legacy Windows console.
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass

    settings = get_settings()
    configure_logging(level=settings.obs.log_level, fmt=settings.obs.log_format, stream=sys.stderr)

    _rule("PART A — MCP filesystem server surface (server driven as an MCP client)")
    await run_part_a_demo()

    _rule("PART B — LangGraph agent (connects to the MCP server as a client)")
    print(
        "The agent now launches filesystem_mcp_server.py as a subprocess and drives it\n"
        "over MCP for every file operation. Watch the streamed logs (stderr):\n"
        "  gateway.mcp.connected  → discovered the server's tools\n"
        "  gateway.mcp.resource_index → read the resumes://index resource\n"
        "  node.ingest / node.retrieve / node.rank / node.report → the workflow\n"
    )

    final = await run_matching(
        job_path="jobs/backend_engineer.md",
        resumes_dir="resumes",
        top_n=3,
        gateway_mode="mcp",  # real MCP client → server subprocess (true E2E)
        run_id="demo-e2e",
    )

    _rule("RESULT — ranked shortlist")
    print(f"status         : {final.get('status')}")
    print(f"resumes scanned: {len(final.get('candidate_paths', []))}")
    print(f"chunks indexed : {final.get('indexed_chunks')}")
    print(f"reasoner       : {final.get('stats', {}).get('reasoner')}")
    print(f"errors         : {len(final.get('errors', []))}")
    print()
    for item in sorted(final.get("shortlist", []), key=lambda x: x.get("rank", 999)):
        print(f"  #{item.get('rank')}  {item.get('source'):<28} fit {item.get('fit_score')}/100  — {item.get('recommendation')}")

    report_path = _ROOT / "data" / f"reports/demo-e2e.md"
    print(f"\nFull report written via the MCP write_file tool → {report_path}")

    _rule("DEMO COMPLETE — Part A + Part B exercised end to end over MCP")


if __name__ == "__main__":
    asyncio.run(main())
