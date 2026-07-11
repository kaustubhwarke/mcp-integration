#!/usr/bin/env python
"""matching_agent.py — Part B deliverable entry point.

Runs the LangGraph matching agent. The agent connects to the Part A MCP server as a
*client* (no direct filesystem access), retrieves candidate evidence via the RAG
pipeline, and produces a ranked, justified shortlist with Claude.

    python matching_agent.py --job jobs/backend_engineer.md --resumes-dir resumes --top-n 3

Run ``python matching_agent.py --help`` for all options. Configuration (LLM model,
embedding provider, sandbox root, checkpoint path, …) is read from the environment /
``.env`` — see ``.env.example``.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the src/ layout importable when run as a script.
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from profile_matcher.agent.matching_agent import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
