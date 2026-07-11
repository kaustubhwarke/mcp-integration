"""Part B — LangGraph matching agent (MCP client).

The agent is a LangGraph state machine. It reaches the filesystem **only** through the
MCP server (Part A) via a :class:`~profile_matcher.agent.gateway.ToolGateway`, retrieves
candidate evidence through the RAG pipeline, and uses Claude to produce a ranked,
justified shortlist. State is checkpointed to SQLite for durability and resumability.

Public entry point: :func:`profile_matcher.agent.matching_agent.main`, also exposed at
the repo root as ``matching_agent.py``.
"""

from __future__ import annotations

from .graph import build_matching_graph
from .state import MatchingState

__all__ = ["build_matching_graph", "MatchingState"]
