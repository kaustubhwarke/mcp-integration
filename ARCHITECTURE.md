# Architecture

## 1. Purpose & context

The system matches candidate resumes to a job description. It is split into two
independently deployable components joined by the **Model Context Protocol (MCP)**:

- **Part A (MCP Server)** owns the *data plane*: sandboxed access to resume/job files,
  exposed as MCP tools and resources over JSON-RPC 2.0.
- **Part B (Agent)** owns the *control plane*: a LangGraph workflow that consumes the
  server as an MCP client, performs RAG retrieval, and reasons with an LLM.

This separation is the core architectural bet: the agent has **no direct filesystem
access**. It can only act through the MCP contract, which makes the trust boundary
explicit, the tool surface auditable, and either side replaceable.

## 2. Component overview

```
profile_matcher/
├── config.py            Typed configuration (single source of truth)
├── errors.py            Domain errors ↔ JSON-RPC error codes
├── logging_config.py    Structured logging (stderr-safe for stdio MCP)
├── observability.py     Tracing spans, metrics registry, retry policy
├── mcp_server/          PART A
│   ├── filesystem.py    SandboxedFileSystem (path-containment choke point)
│   └── server.py        FastMCP tools + resources + entry point
├── rag/                 RETRIEVAL
│   ├── extractors.py    txt/md/json/pdf → text + chunking (pluggable PDF backend)
│   ├── embeddings.py    local / voyage / openai / hash (pluggable)
│   ├── vector_store.py  Chroma (persistent) / disk (fallback) — both external
│   └── pipeline.py      ingest → embed → store → retrieve → rank candidates
└── agent/               PART B
    ├── gateway.py       ToolGateway: McpClientGateway | InProcessGateway
    ├── llm.py           Reasoner: ClaudeReasoner | StubReasoner (offline)
    ├── state.py         LangGraph state schema
    ├── nodes.py         Node implementations
    ├── graph.py         State-machine wiring
    └── matching_agent.py Orchestration + CLI
```

## 3. Data flow

1. **Ingestion.** The agent asks the MCP server to `batch_process(extract_text)` the job
   and each resume. Extraction (incl. PDF) happens server-side, inside the sandbox.
2. **Indexing.** Extracted text is chunked and embedded, and vectors are written to an
   **external, on-disk** vector store (Chroma persistent, or a JSON-on-disk fallback).
3. **Retrieval.** The job description is embedded and matched against the store; chunk
   hits are aggregated per candidate into a ranked list.
4. **Reasoning.** Claude turns the retrieved evidence into a justified shortlist with
   strengths, gaps, and a recommendation (structured output).
5. **Reporting.** A markdown report is rendered and persisted back through the MCP
   `write_file` tool.

See [docs/diagrams/workflow.md](docs/diagrams/workflow.md) for the state machine and the
over-the-wire sequence.

## 4. Cross-cutting concerns

| Concern | Mechanism |
|---------|-----------|
| Configuration | `config.py` — typed, env-driven, cached singleton |
| Security | `SandboxedFileSystem` resolves + confines every path to the sandbox root; traversal/escape rejected with a dedicated JSON-RPC code |
| Errors | Typed hierarchy mapped to JSON-RPC codes; tools return `{ok,error}` rather than raising across RPC |
| State durability | LangGraph SQLite checkpointer keyed by `run_id` |
| Observability | structlog (stderr), tracing spans, in-process metrics, scoped Tenacity retries |
| Resilience | Per-item error capture in batches; graceful LLM fallback; offline stubs |

## 5. Key design decisions

1. **MCP boundary via dependency inversion.** The agent depends on the abstract
   `ToolGateway`, not on a filesystem. Production uses `McpClientGateway` (real MCP
   client, launches the server as a stdio subprocess). Tests use `InProcessGateway`
   (direct sandbox) for speed. Same async surface → identical behaviour.

2. **Explicit state machine, not an opaque ReAct loop.** The workflow is a small,
   inspectable LangGraph with conditional error routing. This makes behaviour testable
   node-by-node and matches the required workflow diagram 1:1.

3. **Everything pluggable that prior feedback said to validate.** Extractors, embedding
   providers, and vector stores sit behind protocols with factories, so choices are A/B
   testable (`scripts/ablation.py`) and documented ([docs/ABLATION.md](docs/ABLATION.md)).

4. **Offline-first for robustness/testability.** A hash embedder, disk vector store, and
   deterministic stub reasoner let the entire pipeline run with no API keys, model
   downloads, or network — which is exactly what makes CI and the test suite reliable.
   Real providers are opt-in via config, never silently swapped in on error.

5. **External, durable data.** Per the requirement, no in-process data source: vectors
   persist to disk, agent state persists to SQLite. Both survive restarts.

## 6. Deployment topologies

- **Embedded (default demo):** the agent launches the MCP server as a stdio subprocess.
  One command, no ports.
- **Networked:** run the server with `PM_MCP__TRANSPORT=streamable-http`; point any MCP
  client (including this agent, via `extra_servers`) at the HTTP endpoint.
- **Multi-MCP (bonus):** the gateway accepts additional server connections (e.g. a
  web-search or database MCP server) merged into the same client — the agent then reasons
  across multiple MCP resource providers. See `gateway.py::McpClientGateway._connections`.

## 7. Scaling & extension points

- Swap the disk store for Chroma/Qdrant/pgvector by adding a `VectorStore` implementation.
- Swap embeddings by adding an `EmbeddingProvider`; ablation harness quantifies the gain.
- Add MCP tools by decorating new functions in `server.py`; the agent discovers them via
  `tools/list` with no code change to the gateway.
- Add workflow steps by adding a node + edge in `graph.py`.
