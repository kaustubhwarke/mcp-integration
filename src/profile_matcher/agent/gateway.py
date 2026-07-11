"""Tool gateway — the agent's filesystem boundary.

Part B's central refactor: the agent no longer touches the filesystem directly. Every
file operation goes through a :class:`ToolGateway`, whose production implementation is
an **MCP client** talking to the Part A server. This is dependency inversion — the
graph depends on the abstract gateway, not on any concrete filesystem — which is what
makes the architecture "cleaner" while preserving identical functionality.

Two implementations:

* :class:`McpClientGateway` — connects to one or more MCP servers over stdio via
  ``langchain-mcp-adapters``, discovers tools/resources, and invokes them by name.
  This is the real, protocol-compliant path used in production and integration tests.
* :class:`InProcessGateway` — calls the sandboxed filesystem directly, no MCP. Used for
  fast unit tests and offline dev. Same async surface, so nodes can't tell them apart.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Protocol

from ..config import Settings, get_settings
from ..errors import ProfileMatcherError, UpstreamProviderError
from ..logging_config import get_logger

log = get_logger("agent.gateway")

RESUME_PATTERNS = ("*.txt", "*.md", "*.markdown", "*.pdf", "*.json")


class ToolGateway(Protocol):
    """Async surface the agent uses for all filesystem access."""

    async def connect(self) -> None: ...
    async def aclose(self) -> None: ...
    async def read_file(self, path: str) -> str: ...
    async def list_resumes(self, directory: str) -> list[str]: ...
    async def batch_extract(self, paths: list[str]) -> dict[str, Any]: ...
    async def write_file(self, path: str, content: str) -> dict[str, Any]: ...
    async def discover(self) -> dict[str, Any]: ...


# --------------------------------------------------------------------------- #
# MCP client implementation (production)
# --------------------------------------------------------------------------- #
class McpClientGateway:
    """Talks to the MCP filesystem server (and optional extra servers) as a client."""

    def __init__(self, settings: Settings | None = None, extra_servers: dict[str, dict] | None = None) -> None:
        self.settings = settings or get_settings()
        self._extra_servers = extra_servers or {}
        self._client: Any = None
        self._tools: dict[str, Any] = {}

    def _connections(self) -> dict[str, dict]:
        """Build the MultiServerMCPClient connection map.

        The filesystem server is launched as a stdio subprocess running the Part A
        entry point, inheriting our environment so it shares the same sandbox/config.
        Extra servers (e.g. web-search, database — the multi-MCP bonus) merge in here.
        """

        repo_root = Path(__file__).resolve().parents[3]
        server_script = repo_root / "filesystem_mcp_server.py"
        env = {**os.environ}
        # Ensure the child serves the same sandbox and speaks stdio.
        env.setdefault("PM_MCP__SANDBOX_ROOT", str(self.settings.mcp.sandbox_root))
        env["PM_MCP__TRANSPORT"] = "stdio"

        connections: dict[str, dict] = {
            "filesystem": {
                "command": sys.executable,
                "args": [str(server_script)],
                "transport": "stdio",
                "env": env,
            }
        }
        connections.update(self._extra_servers)
        return connections

    async def connect(self) -> None:
        try:
            from langchain_mcp_adapters.client import MultiServerMCPClient  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise UpstreamProviderError("langchain-mcp-adapters not installed") from exc

        self._client = MultiServerMCPClient(self._connections())
        tools = await self._client.get_tools()
        self._tools = {t.name: t for t in tools}
        log.info("gateway.mcp.connected", tools=sorted(self._tools), servers=list(self._connections()))
        if "read_file" not in self._tools:
            raise UpstreamProviderError("MCP server did not expose expected tools", data={"got": sorted(self._tools)})

    async def aclose(self) -> None:
        # MultiServerMCPClient uses per-call ephemeral sessions; nothing persistent to
        # close in current versions. Kept for interface symmetry / future transports.
        self._client = None
        self._tools = {}

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        if tool not in self._tools:
            raise UpstreamProviderError(f"MCP tool not available: {tool}", data={"have": sorted(self._tools)})
        raw = await self._tools[tool].ainvoke(args)
        payload = _parse_tool_output(raw)
        if not payload.get("ok", False):
            err = payload.get("error", {})
            raise ProfileMatcherError(err.get("message", "tool error"), data=err)
        return payload.get("result")

    async def read_file(self, path: str) -> str:
        result = await self._call("read_file", {"path": path})
        return result["content"]

    async def list_resumes(self, directory: str) -> list[str]:
        # Prefer the resource-based index (demonstrates MCP resource discovery);
        # fall back to tool-based search if resources are unavailable.
        found = await self._list_via_resource()
        if found is not None:
            return [p for p in found if p.startswith(directory.rstrip("/")) or directory in (".", "")]
        # Tool-based discovery: union of glob patterns.
        acc: set[str] = set()
        for pattern in RESUME_PATTERNS:
            result = await self._call("search_files", {"pattern": pattern, "path": directory, "recursive": True})
            acc.update(result.get("matches", []))
        return sorted(acc)

    async def _list_via_resource(self) -> list[str] | None:
        try:
            async with self._client.session("filesystem") as session:  # type: ignore[union-attr]
                res = await session.read_resource("resumes://index")
                for content in res.contents:
                    text = getattr(content, "text", None)
                    if text:
                        data = json.loads(text)
                        log.info("gateway.mcp.resource_index", count=data.get("count"))
                        return list(data.get("resumes", []))
        except Exception as exc:  # noqa: BLE001 - resource path is best-effort
            log.debug("gateway.mcp.resource_unavailable", error=str(exc))
        return None

    async def batch_extract(self, paths: list[str]) -> dict[str, Any]:
        return await self._call("batch_process", {"paths": paths, "operation": "extract_text"})

    async def write_file(self, path: str, content: str) -> dict[str, Any]:
        return await self._call("write_file", {"path": path, "content": content})

    async def discover(self) -> dict[str, Any]:
        return {"tools": sorted(self._tools), "servers": list(self._connections())}


# --------------------------------------------------------------------------- #
# In-process implementation (tests / offline)
# --------------------------------------------------------------------------- #
class InProcessGateway:
    """Direct sandboxed-filesystem gateway (no MCP). For unit tests and offline dev."""

    def __init__(self, settings: Settings | None = None) -> None:
        from ..mcp_server.filesystem import SandboxedFileSystem

        self.settings = settings or get_settings()
        self.fs = SandboxedFileSystem(self.settings.mcp.sandbox_root, max_read_bytes=self.settings.mcp.max_read_bytes)

    async def connect(self) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def read_file(self, path: str) -> str:
        return self.fs.read_file(path)

    async def list_resumes(self, directory: str) -> list[str]:
        acc: set[str] = set()
        for pattern in RESUME_PATTERNS:
            acc.update(self.fs.search_files(pattern, rel_path=directory, recursive=True))
        return sorted(acc)

    async def batch_extract(self, paths: list[str]) -> dict[str, Any]:
        from ..mcp_server.server import _run_single

        results = [_run_single(self.fs, p, "extract_text") for p in paths]
        succeeded = sum(1 for r in results if r["ok"])
        return {
            "operation": "extract_text",
            "total": len(paths),
            "succeeded": succeeded,
            "failed": len(paths) - succeeded,
            "results": results,
        }

    async def write_file(self, path: str, content: str) -> dict[str, Any]:
        return self.fs.write_file(path, content).as_dict()

    async def discover(self) -> dict[str, Any]:
        return {"tools": ["read_file", "search_files", "batch_process", "write_file"], "servers": ["in-process"]}


# --------------------------------------------------------------------------- #
# Helpers / factory
# --------------------------------------------------------------------------- #
def _parse_tool_output(raw: Any) -> dict[str, Any]:
    """Normalise a LangChain-MCP tool result into our ``{ok, result|error}`` dict."""

    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"ok": False, "error": {"message": raw, "code": -32603, "kind": "ParseError"}}
    # Some adapter versions return a list of content parts.
    if isinstance(raw, list) and raw:
        first = raw[0]
        text = getattr(first, "text", None) or (first.get("text") if isinstance(first, dict) else None)
        if text:
            return _parse_tool_output(text)
    return {"ok": False, "error": {"message": f"unrecognised tool output: {type(raw)}", "code": -32603, "kind": "ParseError"}}


def get_gateway(mode: str = "mcp", settings: Settings | None = None, **kwargs: Any) -> ToolGateway:
    """Factory: ``mcp`` (production, real MCP client) or ``in_process`` (tests)."""

    if mode == "mcp":
        return McpClientGateway(settings=settings, extra_servers=kwargs.get("extra_servers"))
    if mode == "in_process":
        return InProcessGateway(settings=settings)
    raise ValueError(f"unknown gateway mode: {mode}")
