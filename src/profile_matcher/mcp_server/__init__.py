"""Part A — Model Context Protocol filesystem server.

Exposes the Milestone-1 filesystem tools as MCP tools over a JSON-RPC 2.0 transport,
adds the MCP-specific ``watch_directory`` and ``batch_process`` capabilities, and
publishes resume files as discoverable MCP *resources*.

The public entry point is :func:`profile_matcher.mcp_server.server.main`, also exposed
at the repository root as ``filesystem_mcp_server.py``.
"""

from __future__ import annotations

from .filesystem import SandboxedFileSystem

__all__ = ["SandboxedFileSystem"]
