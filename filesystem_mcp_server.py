#!/usr/bin/env python
"""filesystem_mcp_server.py — Part A deliverable entry point.

Launches the Model Context Protocol filesystem server. This thin wrapper exists so the
server can be started exactly as the assignment specifies:

    python filesystem_mcp_server.py

It ensures ``src/`` is importable even without ``pip install -e .``, then delegates to
:func:`profile_matcher.mcp_server.server.main`, which reads configuration from the
environment / ``.env`` (see ``.env.example``) and serves over the configured transport
(``stdio`` by default; ``streamable-http`` / ``sse`` for networked deployments).

MCP tools exposed:  read_file, write_file, list_directory, file_exists,
get_file_metadata, search_files, watch_directory, batch_process, server_metrics.
MCP resources exposed:  resumes://index, resume://{path}, config://server.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the src/ layout importable when run as a script.
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from profile_matcher.mcp_server.server import main  # noqa: E402

if __name__ == "__main__":
    main()
