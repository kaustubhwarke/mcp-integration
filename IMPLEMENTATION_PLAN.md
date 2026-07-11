# Implementation Plan

Phased plan used to build the system, with status. Each phase produced verifiable output;
all phases are complete and verified (38 passing tests, live offline + MCP-subprocess
runs).

## Phase 0 — Foundations ✅
- Typed configuration (`config.py`), typed error hierarchy ↔ JSON-RPC codes (`errors.py`).
- Structured logging (`logging_config.py`) and observability primitives — spans, metrics,
  retry policy (`observability.py`).
- Project meta: `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`.
- **Exit criteria:** modules import; settings resolve from env; logging goes to stderr.

## Phase 1 — Part A: MCP server ✅
- `SandboxedFileSystem` with path-containment (security choke point).
- FastMCP server exposing Milestone-1 tools as MCP tools with the `{ok,error}` contract.
- New capabilities: `watch_directory` (watchfiles + polling fallback), `batch_process`
  (per-item error capture).
- Resources for discovery: `resumes://index`, `resume://{path}`, `config://server`.
- `filesystem_mcp_server.py` entry point.
- **Exit criteria:** `tools/list` shows all tools; traversal rejected; watch/batch tested.

## Phase 2 — RAG layer ✅
- Pluggable extractors (txt/md/json/pdf) + chunker.
- Pluggable embedders (local/voyage/openai/hash) — all L2-normalised.
- External vector stores (Chroma persistent / disk fallback).
- `RagPipeline`: index + retrieve + candidate aggregation.
- **Exit criteria:** backend resume outranks frontend for a backend job; persistence works.

## Phase 3 — Part B: Agent ✅
- `ToolGateway` (MCP client + in-process), dependency-inverted from the workflow.
- `Reasoner` (Claude structured output + offline stub).
- LangGraph state machine with conditional error routing + SQLite checkpointing.
- `matching_agent.py` orchestration + CLI.
- **Exit criteria:** end-to-end run over the real MCP subprocess produces a ranked report;
  failure/empty paths finalize cleanly.

## Phase 4 — Feedback incorporation ✅
- RAG: ablation harness (`scripts/ablation.py`) + [docs/ABLATION.md](docs/ABLATION.md).
- Agentic: durable state, structured per-node errors + graceful degradation, structured
  logging/tracing/metrics/retries — [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md).

## Phase 5 — Tests, data & docs ✅
- `tests/` unit + integration (offline; integration marker for MCP subprocess).
- Sample data (`data/`) + `scripts/seed_data.py`.
- Documentation suite (this plan, ARCHITECTURE/HLD/LLD/PROJECT_STRUCTURE, workflow diagram,
  demo script).

## Verification performed
- `python -m py_compile` across all modules — clean.
- Offline E2E (`in_process` gateway) — ranked report produced.
- Real MCP E2E (`mcp` gateway subprocess) — tool discovery + `resumes://index` resource +
  `write_file` verified over JSON-RPC.
- `pytest` — 38 passing (unit + integration).
- `scripts/ablation.py` — top-1 correct, MRR 1.0, positive separation.

## Future work (out of scope, noted for completeness)
- Swap disk store → Chroma/pgvector at larger corpus scale.
- Add a web-search MCP server via `extra_servers` (multi-MCP bonus is wired; enabling a
  concrete second server is a config addition).
- OTLP exporter wiring for a real trace backend.
