# Low-Level Design (LLD)

Module-, class-, and contract-level detail. Companion to [HLD.md](HLD.md).

## 1. Configuration — `config.py`

- `Settings` (pydantic-settings root) aggregates nested settings: `LLMSettings`,
  `EmbeddingSettings`, `VectorStoreSettings`, `ExtractorSettings`, `MCPSettings`,
  `CheckpointSettings`, `ObservabilitySettings`.
- Env mapping: `PM_<SECTION>__<FIELD>` (e.g. `PM_LLM__MODEL`).
- `get_settings()` returns an `lru_cache` singleton; `reset_settings()` is the test seam.
- Validator resolves `mcp.sandbox_root` to an absolute path once.

## 2. Errors — `errors.py`

- `ProfileMatcherError(message, data)` base carries a JSON-RPC `code` and `to_jsonrpc()`.
- Subclasses ↔ codes: `InvalidParamsError` (-32602), `PathNotAllowedError` (-32001),
  `NotFoundError` (-32002), `PayloadTooLargeError` (-32003), `UnsupportedError` (-32004),
  `OperationTimeoutError` (-32005), `UpstreamProviderError` (-32010, retryable).
- `ToolError.from_exc()` / `as_dict()` produce the structured error carried in tool
  results.

## 3. Observability — `observability.py`, `logging_config.py`

- `configure_logging(level, fmt, stream)` — structlog; **stderr** stream so stdio MCP
  isn't corrupted; `json` or `console` renderer.
- `span(name, **attrs)` / `traced()` — OTEL span if available, else a logging no-op.
- `Metrics` — thread-safe counters + timers; `METRICS` process singleton; `snapshot()`
  yields counts + p50/p95/max latencies.
- `retryable(attempts, initial_s, max_s, exc_types=(UpstreamProviderError,))` — Tenacity
  exponential backoff + jitter, **only** on retryable exceptions; logs each attempt.

## 4. Part A — MCP server

### 4.1 `filesystem.py`
- `SandboxedFileSystem(root, max_read_bytes)`:
  - `resolve(rel_path) -> Path` — the containment choke point (raises
    `PathNotAllowedError` / `InvalidParamsError`).
  - `read_file`, `read_bytes`, `write_file`, `list_directory(recursive)`, `file_exists`,
    `get_file_metadata`, `search_files(pattern, rel_path, recursive)`.
  - `list_resume_files()`, `snapshot(rel_path)` — discovery / watch support.
  - All inputs/outputs are **sandbox-relative**; `FileMetadata` is a frozen dataclass.

### 4.2 `server.py`
- `build_server(settings, fs) -> FastMCP` — registers tools + resources (factory used by
  tests). `main(argv)` — configures logging and runs the configured transport.
- Tools return `_ok(result)` / `_err(exc)`.
- `watch_directory(path, timeout_s, recursive)` → `_await_new_files` (watchfiles if
  present, else `_poll_new_files` snapshot-diff), returns `{new_files, timed_out}`.
- `batch_process(paths, operation)` → `_run_single` per path, capturing failures
  individually; operations: `read | metadata | exists | extract_text`.
- Resources: `resumes://index`, `resume://{path}`, `config://server`.

## 5. RAG

### 5.1 `extractors.py`
- `Document(source_path, text, extractor, pages, metadata)`.
- `extract_document(path, pdf_backend)` — dispatch by suffix; JSON resumes rendered to
  readable prose (not raw dump); PDF via `pdfplumber`→`pypdf` fallback.
- `chunk_text(text, chunk_size, overlap)` — overlapping windows nudged to word boundaries.

### 5.2 `embeddings.py`
- `EmbeddingProvider` protocol: `name`, `dimensions`, `embed_documents`, `embed_query`.
- Impls: `HashEmbedder` (offline, deterministic, L2-normalised), `LocalEmbedder`
  (sentence-transformers), `VoyageEmbedder`, `OpenAIEmbedder` (both `@retryable`).
- `get_embedder(settings)` factory; cloud errors surface, never silently downgrade.

### 5.3 `vector_store.py`
- `VectorStore` protocol: `add`, `query(embedding,k) -> [{id,document,metadata,score}]`,
  `count`, `reset`.
- `ChromaVectorStore` (PersistentClient, cosine, `upsert`) and `DiskVectorStore`
  (JSON-on-disk, exact cosine). `get_vector_store()` prefers Chroma, degrades to disk.

### 5.4 `pipeline.py`
- `RagPipeline(settings, embedder, store)`.
- `index_document(path)` → `index_text(source, text, extractor, extra_metadata)` (the
  agent's seam — no disk reach-back). `index_paths()` captures per-doc failure.
- `retrieve(query, k) -> [RetrievedChunk]`.
- `match_candidates(query, k, top_n) -> [CandidateMatch]` — aggregates each source's
  top-3 chunk similarities + a small breadth bonus.

## 6. Part B — Agent

### 6.1 `gateway.py`
- `ToolGateway` protocol: `connect`, `aclose`, `read_file`, `list_resumes`,
  `batch_extract`, `write_file`, `discover`.
- `McpClientGateway` — builds a `MultiServerMCPClient` connection map (launches
  `filesystem_mcp_server.py` over stdio, inheriting env; `extra_servers` for multi-MCP),
  discovers tools, invokes by name, parses the `{ok,error}` contract, prefers the
  `resumes://index` resource for discovery.
- `InProcessGateway` — direct `SandboxedFileSystem`, same async surface (tests/offline).
- `get_gateway(mode)` factory: `mcp` | `in_process`.

### 6.2 `llm.py`
- `ShortlistItem` / `ShortlistResult` pydantic schemas (structured output).
- `Reasoner` protocol; `ClaudeReasoner` (ChatAnthropic + `with_structured_output`,
  `@retryable`); `StubReasoner` (deterministic, offline).
- `get_reasoner(settings)` — Claude when provider=anthropic and a key is present; stub
  otherwise (logged, never silent for a real provider error).

### 6.3 `state.py`
- `MatchingState` TypedDict; `errors` uses an additive reducer (`operator.add`).

### 6.4 `nodes.py`
- `MatchingNodes(gateway, pipeline, reasoner)` with async node methods `load_job`,
  `discover`, `ingest`, `retrieve`, `rank`, `report`, `finalize`.
- Each node returns a partial state update; failures recorded via `_error_record`.
- CPU-bound work (embeddings, LLM) runs via `asyncio.to_thread`.
- `route_after(state, ok_next)` — diverts to `finalize` on `failed`/`no_candidates`.
- `_render_report(state)` — markdown report renderer.

### 6.5 `graph.py`
- `build_matching_graph(nodes, checkpointer)` — wires nodes/edges; conditional edges via
  `_branch`; defaults to `MemorySaver` if no checkpointer.

### 6.6 `matching_agent.py`
- `run_matching(job_path, resumes_dir, top_n, report_path, run_id, gateway_mode, …)` —
  assembles dependencies, resets the index, connects the gateway, opens the checkpointer
  (`AsyncSqliteSaver`, fallback `MemorySaver`), invokes the graph with
  `thread_id=run_id`, returns the final state.
- `main(argv)` — argparse CLI (`--job/--resumes-dir/--top-n/--report/--run-id/--gateway/
  --json`); exit code 0 on `completed`.

## 7. Error-handling contract (summary)

| Layer | On failure |
|-------|-----------|
| `SandboxedFileSystem` | raise typed `ProfileMatcherError` (mapped to JSON-RPC code) |
| MCP tool | catch → `{ok:false, error:{code,message,kind}}` (never raises across RPC) |
| `batch_process` item | per-item `{ok:false, error}`; batch continues |
| Gateway | non-`ok` result → raise `ProfileMatcherError` on the agent side |
| Node | catch → append to `state.errors`, set `status`; route to `finalize` |
| `rank` node | LLM failure → graceful fallback to retrieval order (run still completes) |
| Retryable providers | Tenacity backoff, then surface `UpstreamProviderError` |
