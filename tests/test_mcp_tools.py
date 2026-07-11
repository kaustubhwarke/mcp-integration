"""Tests for Part A MCP tool registration and the new watch/batch capabilities."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from profile_matcher.mcp_server.filesystem import SandboxedFileSystem
from profile_matcher.mcp_server.server import _await_new_files, _run_single, build_server

EXPECTED_TOOLS = {
    "read_file",
    "write_file",
    "list_directory",
    "file_exists",
    "get_file_metadata",
    "search_files",
    "watch_directory",
    "batch_process",
    "server_metrics",
}


async def test_all_tools_registered(sandbox: Path) -> None:
    server = build_server()
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert EXPECTED_TOOLS.issubset(names)


async def test_resources_registered(sandbox: Path) -> None:
    server = build_server()
    resources = await server.list_resource_templates()
    static = await server.list_resources()
    template_uris = {str(r.uriTemplate) for r in resources}
    static_uris = {str(r.uri) for r in static}
    assert any("resume://" in u for u in template_uris)
    assert any("resumes://index" in u for u in static_uris)


def test_batch_single_read(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox)
    entry = _run_single(fs, "resumes/alice.md", "read")
    assert entry["ok"] and "Python" in entry["content"]


def test_batch_extract_text_json(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox)
    entry = _run_single(fs, "resumes/carol.json", "extract_text")
    assert entry["ok"] and entry["extractor"] == "json" and "Kafka" in entry["text"]


def test_batch_captures_error_per_item(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox)
    entry = _run_single(fs, "resumes/missing.md", "read")
    assert entry["ok"] is False
    assert entry["error"]["code"] == -32002  # NotFound


async def test_watch_detects_new_file(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox)
    base = fs.resolve("resumes")

    async def _add_later() -> None:
        await asyncio.sleep(0.4)
        (base / "late.md").write_text("new candidate", encoding="utf-8")

    task = asyncio.create_task(_add_later())
    new_files, timed_out = await _await_new_files(fs, base, timeout=5.0, recursive=True)
    await task
    assert not timed_out
    assert any(f.endswith("late.md") for f in new_files)


async def test_watch_times_out_when_idle(sandbox: Path) -> None:
    fs = SandboxedFileSystem(sandbox)
    base = fs.resolve("resumes")
    new_files, timed_out = await _await_new_files(fs, base, timeout=0.8, recursive=True)
    assert timed_out and new_files == set()
