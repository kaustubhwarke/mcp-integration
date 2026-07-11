"""Profile Matcher MCP — enterprise resume/profile matching over Model Context Protocol.

Two cooperating components:

* **Part A — MCP filesystem server** (:mod:`profile_matcher.mcp_server`): a JSON-RPC 2.0
  Model Context Protocol server exposing sandboxed filesystem tools plus MCP-specific
  ``watch_directory`` and ``batch_process`` capabilities, and resume resources for
  discovery.
* **Part B — Matching agent** (:mod:`profile_matcher.agent`): a LangGraph agent that
  connects to the MCP server(s) as a *client*, retrieves candidate profiles via a RAG
  pipeline (:mod:`profile_matcher.rag`), and produces ranked job/candidate matches.

Cross-cutting concerns (config, structured logging, tracing, retries, typed errors)
live at the package root so both components share one operational contract.
"""

from __future__ import annotations

__version__ = "1.0.0"

__all__ = ["__version__"]
