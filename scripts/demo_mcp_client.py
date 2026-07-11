#!/usr/bin/env python
"""Self-contained Part A demonstration.

Launches the MCP filesystem server as a subprocess and drives it over a single, stable
MCP client session to showcase the full Part A surface over JSON-RPC 2.0:

  1. Tool discovery        (tools/list)
  2. Resource discovery    (resources/read  resumes://index)
  3. batch_process         (one MCP call → many files, per-item results)
  4. watch_directory       (blocks, then detects a file dropped in mid-watch)

A persistent session is used so the server keeps watching across the whole demo (an
ephemeral per-call connection would not have started listening before the file drop).

Run (from the repo root, venv activated):

    python scripts/demo_mcp_client.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from langchain_mcp_adapters.client import MultiServerMCPClient  # noqa: E402


def _banner(title: str) -> None:
    print(f"\n{'=' * 70}\n  {title}\n{'=' * 70}")


def _tool_json(result) -> dict:  # noqa: ANN001
    """Extract and parse the JSON text from an mcp CallToolResult."""
    for item in result.content:
        text = getattr(item, "text", None)
        if text:
            return json.loads(text)
    return {}


async def main() -> None:
    sandbox = _ROOT / "data"
    server = _ROOT / "filesystem_mcp_server.py"
    env = {**os.environ, "PM_MCP__TRANSPORT": "stdio", "PM_OBS__LOG_LEVEL": "WARNING"}
    env.setdefault("PM_MCP__SANDBOX_ROOT", str(sandbox))

    client = MultiServerMCPClient(
        {
            "filesystem": {
                "command": sys.executable,
                "args": [str(server)],
                "transport": "stdio",
                "env": env,
            }
        }
    )

    async with client.session("filesystem") as session:
        _banner("1. Discovering tools over MCP (tools/list)")
        listed = await session.list_tools()
        print("Discovered tools:", ", ".join(sorted(t.name for t in listed.tools)))

        _banner("2. Reading the resumes://index MCP resource (discovery)")
        res = await session.read_resource("resumes://index")
        for content in res.contents:
            text = getattr(content, "text", None)
            if text:
                print(json.dumps(json.loads(text), indent=2))

        _banner("3. batch_process — metadata for several files in one MCP call")
        result = await session.call_tool(
            "batch_process",
            {"paths": ["resumes/alice_backend.md", "resumes/carol_platform.json"], "operation": "metadata"},
        )
        payload = _tool_json(result)
        print(f"ok={payload['ok']}  succeeded={payload['result']['succeeded']}  failed={payload['result']['failed']}")
        for r in payload["result"]["results"]:
            print(f"  - {r['path']}: {r['metadata']['size_bytes']} bytes")

        _banner("4. watch_directory — detecting a new resume dropped mid-watch")
        new_file = sandbox / "resumes" / "NEW_candidate.md"

        async def drop_file_after_delay() -> None:
            await asyncio.sleep(2.0)  # session is already live, so the watch is listening
            print("   >> dropping a new resume into data/resumes/ ...")
            new_file.write_text("# New Candidate\nPython, Kafka, AWS, PostgreSQL.\n", encoding="utf-8")

        try:
            _writer, watch = await asyncio.gather(
                drop_file_after_delay(),
                session.call_tool("watch_directory", {"path": "resumes", "timeout_s": 15, "recursive": True}),
            )
            payload = _tool_json(watch)
            print(json.dumps(payload, indent=2))
        finally:
            new_file.unlink(missing_ok=True)  # keep the sample corpus clean

    _banner("Demo complete — Part A MCP server exercised end to end")


if __name__ == "__main__":
    asyncio.run(main())
