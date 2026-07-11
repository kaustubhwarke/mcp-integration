# Demo Script (5–6 minutes)

A tested, copy-pasteable walkthrough for the demo video. Commands are **Windows
PowerShell** (the environment this was built and verified on). Everything runs in the
project venv; the LLM step works with or without an `ANTHROPIC_API_KEY`.

---

## 0. One-time setup (before recording)

```powershell
cd C:\Actions\kaustubhwarke\mcp-integration
python -m venv .venv                     # if not already created
.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"                  # base + dev (light; offline path works)
Copy-Item .env.example .env              # optional; edit as needed
python scripts\seed_data.py --root .\data
# Optional, for Claude-grade reasoning in step 3:
#   $env:ANTHROPIC_API_KEY = "sk-ant-..."
```

> Prefer offline for a deterministic recording. To force it explicitly:
> ```powershell
> $env:PM_EMBEDDING__PROVIDER = "hash"
> $env:PM_VECTOR_STORE__PROVIDER = "disk"
> $env:PM_LLM__FORCE_STUB = "true"
> ```

---

## 1. (0:00–0:45) Framing

- One line: *"An MCP filesystem server (Part A) and a LangGraph agent (Part B) that talks
  to it **only** through MCP to do RAG-based resume matching."*
- Show the two entry points at the repo root: `filesystem_mcp_server.py`,
  `matching_agent.py`, and the architecture diagram in `README.md`.

---

## 2. (0:45–2:15) Part A — the MCP server, over the wire

Run the self-contained Part A demo. It launches the server as a subprocess and drives it
as an MCP client, showing tool discovery, resource discovery, `batch_process`, and
`watch_directory` detecting a file dropped **while it is watching**:

```powershell
python scripts\demo_mcp_client.py
```

Narrate the four sections it prints:
1. **Tool discovery** — all 9 MCP tools (Milestone-1 + `watch_directory` + `batch_process`).
2. **`resumes://index` resource** — clean list of the 4 source documents.
3. **`batch_process`** — one MCP call returns per-file metadata.
4. **`watch_directory`** — prints "dropping a new resume…", then returns
   `new_files: ["resumes/NEW_candidate.md"], timed_out: false`.

Point out the sandbox security choke point:
```powershell
python -m pytest tests\test_filesystem.py -k traversal -q     # path escape rejected
```

*(Optional) start the server standalone — note it then waits for a client on stdin:*
```powershell
python filesystem_mcp_server.py         # Ctrl-C to stop
```

---

## 3. (2:15–3:45) Part B — the agent as an MCP client

Run the full stack. The agent **spawns the Part A server as a subprocess** and drives it:

```powershell
python matching_agent.py --job jobs\backend_engineer.md --resumes-dir resumes --top-n 3
```

Follow the streamed logs (stderr) and call out:
- `gateway.mcp.connected tools=[...]` — the agent discovered the server's tools.
- `gateway.mcp.resource_index count=4` — it read the `resumes://index` **resource**.
- `node.ingest.ok indexed_chunks=…` — extraction over MCP + RAG indexing.
- `node.rank.ok reasoner=…` — Claude (or the offline stub) ranked the candidates.
- `node.report.ok path=reports/…` — report written back via the `write_file` tool.

Then open the generated report:
```powershell
Get-Content .\data\reports\run-backend_engineer.md
```
Backend (Alice) and platform (Carol) rank above the frontend candidate (Bob), each with
strengths, gaps, and a recommendation.

---

## 4. (3:45–4:30) Workflow & resilience

- Show the state machine: `docs\diagrams\workflow.md` — the exact nodes just executed.
- Demonstrate graceful failure (missing job → clean `failed` status + `## Diagnostics`):
  ```powershell
  python matching_agent.py --job jobs\nope.md --resumes-dir resumes --top-n 3 --json
  ```

---

## 5. (4:30–5:30) How prior feedback was addressed

- **RAG (ablation):**
  ```powershell
  python scripts\ablation.py --providers hash
  ```
  Show the metrics table (top-1, MRR, separation, cost); reference `docs\ABLATION.md`.
- **Agentic (observability):** reference `docs\OBSERVABILITY.md` — SQLite checkpointing,
  structured per-node errors + graceful degradation, spans/metrics, scoped retries.

---

## 6. (5:30–6:00) Wrap

```powershell
pytest -q                                # 38 passing (clean venv, no workaround)
```
Recap: MCP boundary via dependency inversion; everything pluggable and measured; runs
fully offline or with Claude.

---

## Quick reference — demo commands

> **`demo_mcp_client.py` shows Part A only** (the MCP server surface). Part B is the
> agent, run via `matching_agent.py` — it launches the Part A server itself and drives it
> over MCP, which is the real end-to-end integration. For a single command that shows
> **both**, use `demo_e2e.py`.

| Purpose | Command |
|---------|---------|
| **Part A + Part B in one run** (recommended for the video) | `python scripts\demo_e2e.py` |
| Part A only (MCP server surface) | `python scripts\demo_mcp_client.py` |
| Part B only (full agent over MCP) | `python matching_agent.py --job jobs\backend_engineer.md --resumes-dir resumes --top-n 3` |
| Tests | `pytest -q` |

For a deterministic offline recording, prefix with:
```powershell
$env:PM_LLM__FORCE_STUB="true"; $env:PM_EMBEDDING__PROVIDER="hash"; $env:PM_VECTOR_STORE__PROVIDER="disk"
```
With `ANTHROPIC_API_KEY` set (or in `.env`), Part B uses Claude for the ranking instead of
the offline stub.
