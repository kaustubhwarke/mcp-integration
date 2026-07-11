"""FastMCP server exposing filesystem tools over JSON-RPC 2.0 (Part A).

The official ``mcp`` SDK implements the Model Context Protocol on a JSON-RPC 2.0 wire
format; ``FastMCP`` gives us a decorator-based way to register tools and resources and
handles the ``initialize``/``tools/list``/``tools/call``/``resources/list`` handshake,
capability negotiation, and error framing for us.

Tool result contract
---------------------
Every tool returns a JSON object with a stable shape so the *client* (our LangGraph
agent) can branch programmatically rather than parse prose:

    success  -> {"ok": true,  "result": <payload>}
    failure  -> {"ok": false, "error": {"code": int, "message": str, "kind": str}}

Failures are returned as content (not raised across the RPC boundary) so a single bad
file in a batch never aborts the whole call — this is the robust per-item error
handling the agent depends on.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..config import Settings, get_settings
from ..errors import InvalidParamsError, OperationTimeoutError, ProfileMatcherError, ToolError
from ..logging_config import configure_logging, get_logger
from ..observability import METRICS
from .filesystem import RESUME_EXTENSIONS, SandboxedFileSystem

log = get_logger("mcp_server")


# --------------------------------------------------------------------------- #
# Result helpers
# --------------------------------------------------------------------------- #
def _ok(result: Any) -> dict:
    return {"ok": True, "result": result}


def _err(exc: Exception) -> dict:
    te = ToolError.from_exc(exc)
    METRICS.incr("tool.error", kind=te.kind)
    log.warning("tool.error", code=te.code, kind=te.kind, message=te.message)
    return {"ok": False, "error": {"code": te.code, "message": te.message, "kind": te.kind}}


def build_server(settings: Settings | None = None, fs: SandboxedFileSystem | None = None) -> FastMCP:
    """Construct and return a configured :class:`FastMCP` instance.

    Factored out of :func:`main` so tests can build a server against a temporary
    sandbox without launching a transport.
    """

    settings = settings or get_settings()
    fs = fs or SandboxedFileSystem(settings.mcp.sandbox_root, max_read_bytes=settings.mcp.max_read_bytes)
    mcp = FastMCP(settings.mcp.server_name)

    # ------------------------------------------------------------------ #
    # Milestone-1 filesystem tools (converted to MCP)
    # ------------------------------------------------------------------ #
    @mcp.tool()
    def read_file(path: str, encoding: str = "utf-8") -> dict:
        """Read a UTF-8 text file from the sandbox. Returns its full contents.

        Use for resumes/job-descriptions stored as text/markdown/json. Binary files
        (e.g. PDFs) should be handled via ``batch_process`` with operation
        ``extract_text``.
        """
        try:
            with METRICS.timer("tool.read_file"):
                return _ok({"path": path, "content": fs.read_file(path, encoding=encoding)})
        except Exception as exc:  # noqa: BLE001 - deliberate: convert to structured error
            return _err(exc)

    @mcp.tool()
    def write_file(path: str, content: str, overwrite: bool = True) -> dict:
        """Write ``content`` to ``path`` inside the sandbox, creating parents as needed."""
        try:
            with METRICS.timer("tool.write_file"):
                meta = fs.write_file(path, content, overwrite=overwrite)
            return _ok(meta.as_dict())
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    @mcp.tool()
    def list_directory(path: str = ".", recursive: bool = False) -> dict:
        """List entries under a sandbox directory with metadata."""
        try:
            entries = [m.as_dict() for m in fs.list_directory(path, recursive=recursive)]
            return _ok({"path": path, "entries": entries, "count": len(entries)})
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    @mcp.tool()
    def file_exists(path: str) -> dict:
        """Return whether ``path`` exists inside the sandbox (never raises on escape)."""
        return _ok({"path": path, "exists": fs.file_exists(path)})

    @mcp.tool()
    def get_file_metadata(path: str) -> dict:
        """Return size/type/mtime metadata for a sandbox path."""
        try:
            return _ok(fs.get_file_metadata(path).as_dict())
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    @mcp.tool()
    def search_files(pattern: str = "*", path: str = ".", recursive: bool = True) -> dict:
        """Find files matching a glob ``pattern`` (e.g. ``*.pdf``) under ``path``."""
        try:
            matches = fs.search_files(pattern, rel_path=path, recursive=recursive)
            return _ok({"pattern": pattern, "matches": matches, "count": len(matches)})
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------------ #
    # New MCP-specific capabilities
    # ------------------------------------------------------------------ #
    @mcp.tool()
    async def watch_directory(
        path: str = ".",
        timeout_s: float | None = None,
        recursive: bool = True,
    ) -> dict:
        """Monitor a directory for newly added files (e.g. incoming resumes).

        Blocks until at least one file is added, or until ``timeout_s`` elapses
        (default from config). Returns the sandbox-relative paths of new files and
        whether the watch timed out. Designed for an ingestion loop: call it, process
        the returned files, call it again.
        """
        timeout = timeout_s if timeout_s is not None else settings.mcp.watch_default_timeout_s
        try:
            base = fs.resolve(path)
            if not base.is_dir():
                raise InvalidParamsError("watch path is not a directory", data={"path": path})
            with METRICS.timer("tool.watch_directory"):
                new_files, timed_out = await _await_new_files(fs, base, timeout, recursive)
            return _ok({"path": path, "new_files": sorted(new_files), "timed_out": timed_out})
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    @mcp.tool()
    def batch_process(paths: list[str], operation: str = "read") -> dict:
        """Process many files in one call, capturing per-file success/failure.

        ``operation`` is one of: ``read`` (text content), ``metadata`` (stat info),
        ``exists`` (presence check), or ``extract_text`` (structured text extraction
        via the document extractors, handles PDFs). A failure on one path is recorded
        in that path's entry and never aborts the batch.
        """
        try:
            if not isinstance(paths, list) or not paths:
                raise InvalidParamsError("paths must be a non-empty list")
            if len(paths) > settings.mcp.max_batch_size:
                raise InvalidParamsError(
                    "batch too large",
                    data={"size": len(paths), "limit": settings.mcp.max_batch_size},
                )
            valid_ops = {"read", "metadata", "exists", "extract_text"}
            if operation not in valid_ops:
                raise InvalidParamsError("unsupported operation", data={"operation": operation, "valid": sorted(valid_ops)})

            results: list[dict] = []
            succeeded = failed = 0
            with METRICS.timer("tool.batch_process", operation=operation):
                for p in paths:
                    entry = _run_single(fs, p, operation)
                    results.append(entry)
                    if entry["ok"]:
                        succeeded += 1
                    else:
                        failed += 1
            METRICS.incr("batch.items", value=len(paths), operation=operation)
            return _ok(
                {
                    "operation": operation,
                    "total": len(paths),
                    "succeeded": succeeded,
                    "failed": failed,
                    "results": results,
                }
            )
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    @mcp.tool()
    def server_metrics() -> dict:
        """Return an in-process metrics snapshot (tool call counts, latencies, errors)."""
        return _ok(METRICS.snapshot())

    # ------------------------------------------------------------------ #
    # Resources (discovery)
    # ------------------------------------------------------------------ #
    @mcp.resource("resumes://index", name="resume-index", mime_type="application/json")
    def resume_index() -> str:
        """A JSON index of all resume/profile documents currently in the sandbox."""
        import json

        files = fs.list_resume_files()
        return json.dumps({"count": len(files), "resumes": files}, indent=2)

    @mcp.resource("resume://{path}", name="resume", mime_type="text/plain")
    def resume_content(path: str) -> str:
        """The text content of a single resume document, by sandbox-relative path."""
        return fs.read_file(path)

    @mcp.resource("config://server", name="server-config", mime_type="application/json")
    def server_config() -> str:
        """Non-sensitive server configuration, for client capability discovery."""
        import json

        return json.dumps(
            {
                "server_name": settings.mcp.server_name,
                "sandbox_root": str(fs.root),
                "max_batch_size": settings.mcp.max_batch_size,
                "watch_default_timeout_s": settings.mcp.watch_default_timeout_s,
                "resume_extensions": sorted(RESUME_EXTENSIONS),
            },
            indent=2,
        )

    log.info("server.built", name=settings.mcp.server_name, sandbox=str(fs.root))
    return mcp


# --------------------------------------------------------------------------- #
# watch_directory internals
# --------------------------------------------------------------------------- #
async def _await_new_files(
    fs: SandboxedFileSystem, base: Path, timeout: float, recursive: bool
) -> tuple[set[str], bool]:
    """Wait for newly added files under ``base`` within ``timeout`` seconds.

    Prefers the efficient OS-level watcher (``watchfiles``); falls back to snapshot
    polling if it is unavailable. Returns (new_files, timed_out).
    """

    rel_base = fs._to_rel(base)
    before = fs.snapshot(rel_base)
    try:
        from watchfiles import awatch  # type: ignore
    except ImportError:
        return await _poll_new_files(fs, base, before, timeout)

    # Diff snapshots on every change event rather than trusting the reported change
    # type: on some platforms (notably Windows) a newly-created file is reported as a
    # `modified` event, not `added`, so filtering on `added` alone misses new files.
    try:
        async with asyncio.timeout(timeout):
            async for _changes in awatch(str(base), recursive=recursive):
                added = fs.snapshot(rel_base) - before
                if added:
                    return added, False
    except (asyncio.TimeoutError, TimeoutError):
        pass
    added = fs.snapshot(rel_base) - before  # final check in case the last write raced the timeout
    return added, (len(added) == 0)


async def _poll_new_files(
    fs: SandboxedFileSystem, base: Path, before: set[str], timeout: float
) -> tuple[set[str], bool]:
    """Snapshot-diff polling fallback used when watchfiles is not installed."""

    deadline = asyncio.get_event_loop().time() + timeout
    interval = 0.5
    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(interval)
        now = fs.snapshot(fs._to_rel(base))
        added = now - before
        if added:
            return added, False
    return set(), True


# --------------------------------------------------------------------------- #
# batch_process internals
# --------------------------------------------------------------------------- #
def _run_single(fs: SandboxedFileSystem, path: str, operation: str) -> dict:
    """Run one batch operation on one path, capturing failure structurally."""

    try:
        if operation == "read":
            return {"path": path, "ok": True, "content": fs.read_file(path)}
        if operation == "metadata":
            return {"path": path, "ok": True, "metadata": fs.get_file_metadata(path).as_dict()}
        if operation == "exists":
            return {"path": path, "ok": True, "exists": fs.file_exists(path)}
        if operation == "extract_text":
            # Lazy import keeps Part A usable without RAG/PDF deps for other ops.
            from ..rag.extractors import extract_document

            abs_path = fs.resolve(path)
            doc = extract_document(abs_path)
            return {"path": path, "ok": True, "text": doc.text, "extractor": doc.extractor, "pages": doc.pages}
        raise InvalidParamsError("unsupported operation", data={"operation": operation})
    except ProfileMatcherError as exc:
        return {"path": path, "ok": False, "error": ToolError.from_exc(exc).as_dict()["error"]}
    except Exception as exc:  # noqa: BLE001
        return {"path": path, "ok": False, "error": ToolError.from_exc(exc).as_dict()["error"]}


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> None:
    """CLI entry point. Launches the MCP server on the configured transport.

    Usage:
        python filesystem_mcp_server.py               # stdio (default)
        PM_MCP__TRANSPORT=streamable-http python filesystem_mcp_server.py
    """

    settings = get_settings()
    # Logs MUST go to stderr: stdout is the JSON-RPC channel on the stdio transport.
    configure_logging(level=settings.obs.log_level, fmt=settings.obs.log_format, stream=sys.stderr)
    log.info(
        "server.start",
        transport=settings.mcp.transport,
        sandbox=str(settings.mcp.sandbox_root),
        host=settings.mcp.host,
        port=settings.mcp.port,
    )

    server = build_server(settings)

    transport = settings.mcp.transport
    if transport == "stdio":
        server.run(transport="stdio")
    elif transport == "streamable-http":
        server.settings.host = settings.mcp.host
        server.settings.port = settings.mcp.port
        server.run(transport="streamable-http")
    elif transport == "sse":
        server.settings.host = settings.mcp.host
        server.settings.port = settings.mcp.port
        server.run(transport="sse")
    else:  # pragma: no cover - guarded by config validation
        raise OperationTimeoutError(f"unknown transport: {transport}")


if __name__ == "__main__":  # pragma: no cover
    main()
