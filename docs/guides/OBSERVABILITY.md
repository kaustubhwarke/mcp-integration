# Observability, Error Handling & Resilience

> **Feedback addressed (Agentic Profile Matching):** *"Production-readiness could be
> strengthened with more robust state persistence, clearer error handling, and better
> observability for LLM/tool failures and retries."*

This document describes the four mechanisms that answer that feedback: **state
persistence**, **error handling**, **observability**, and **retries/resilience**.

## 1. State persistence

- The agent compiles its LangGraph with a **SQLite checkpointer**
  (`langgraph-checkpoint-sqlite`, `AsyncSqliteSaver`), configured at
  `PM_CHECKPOINT__PATH`. Each run is keyed by `thread_id = run_id`.
- Effect: a run's state is durable and inspectable; the graph can be resumed and its
  history queried. If SQLite is unavailable, it degrades to an in-memory saver with a
  warning (never a hard failure).
- The **RAG vector store is external and on-disk** (Chroma persistent or JSON-on-disk),
  so the index also survives restarts. Verified by `test_embeddings_store.py`
  (reopen-from-disk) and the SQLite path in `matching_agent.py`.

## 2. Error handling

Errors are **typed and structured end to end**, so failures are diagnosable and callers
branch on codes, not strings.

| Boundary | Behaviour |
|----------|-----------|
| Filesystem | Raises typed `ProfileMatcherError` subclasses mapped to JSON-RPC codes (`errors.py`) |
| MCP tool | Catches and returns `{ok:false, error:{code,message,kind}}` — never raises across RPC |
| `batch_process` | Captures failure **per item**; one bad file never aborts the batch |
| Gateway | Converts a non-`ok` tool result back into a typed exception on the agent side |
| Node | Catches, appends a structured record to `state.errors`, sets `status`, routes to `finalize` |
| `rank` node | **Graceful degradation** — LLM failure falls back to retrieval order; the run still completes and reports |
| `finalize` | **Always** writes a diagnostic report (with a `## Diagnostics` section listing every error) |

Every error record carries `{node, kind, code, message}`; the additive `errors` reducer in
`MatchingState` means failures from multiple nodes accumulate for post-hoc analysis rather
than overwriting.

## 3. Observability

### Structured logging
- `structlog` with a stable event vocabulary (`node.<name>.<outcome>`, `tool.error`,
  `gateway.mcp.connected`, `rag.index.done`, …), `json` or `console` renderer.
- **Routed to stderr**, because on the stdio MCP transport stdout is the JSON-RPC channel
  — logging to stdout would corrupt the protocol. This is enforced in `main()`.

### Tracing
- `span(name, **attrs)` / `traced()` open OpenTelemetry spans when `opentelemetry` is
  installed and `PM_OBS__ENABLE_TRACING=true`; otherwise they are logging no-ops. Node
  bodies, retrieval, indexing, and LLM calls are all spanned, so a full trace is
  reconstructable even from logs alone.

### Metrics
- A thread-safe in-process `Metrics` registry records the signals that matter:
  `tool.<name>` timers, `tool.error{kind}`, `retry.exhausted`, `llm.calls`, `llm.errors`,
  `rag.chunks_indexed`, `agent.run`, `batch.items`. `snapshot()` yields counters plus
  p50/p95/max latencies.
- Exposed live over MCP via the `server_metrics` tool — an operator can poll the running
  server for its call/error/latency profile without external infrastructure.

## 4. Retries & resilience for LLM/tool failures

- `@retryable(attempts, initial_s, max_s, exc_types=(UpstreamProviderError,))` wraps calls
  to external providers (Claude, Voyage, OpenAI). It uses **exponential backoff with
  jitter** (Tenacity) and retries **only** retryable upstream errors — deterministic
  client errors (bad params, not-found, path-not-allowed) are never retried, so bugs
  surface instead of being masked.
- Each retry attempt is logged (`before_sleep`); exhaustion increments
  `retry.exhausted` and re-raises so the node's graceful-degradation path engages.
- The LLM client's own retries are disabled (`max_retries=0`) so retry behaviour is
  centralised and uniformly observable in one place.

## 5. What an operator sees

For a normal run (log excerpt, verified):

```
gateway.mcp.connected   tools=[batch_process, file_exists, ...]  servers=[filesystem]
node.load_job.ok        chars=1272
gateway.mcp.resource_index count=6
node.discover.ok        count=3 directory=resumes
node.ingest.ok          indexed_chunks=5 docs=3 extract_errors=0
node.retrieve.ok        candidates=3
node.rank.ok            reasoner=stub shortlisted=3
node.report.ok          path=reports/run-backend_engineer.md
agent.run.done          status=completed errors=0 shortlisted=3
```

Failures surface with the same vocabulary (`node.<name>.failed`, `tool.error`,
`retry.exhausted`) and land in both the logs and the report's `## Diagnostics` section.
