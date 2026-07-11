# Project Structure

Full package/file hierarchy with the responsibility of each file.

```
mcp-integration/
├── filesystem_mcp_server.py       # Part A deliverable — entry point (wraps mcp_server.server.main)
├── matching_agent.py              # Part B deliverable — entry point (wraps agent.matching_agent.main)
│
├── pyproject.toml                 # Packaging, deps, console scripts, pytest/ruff/mypy config
├── requirements.txt               # Pinned-range deps for requirements-based installs
├── .env.example                   # Configuration template (all PM_* env vars)
├── .gitignore                     # Ignores secrets, venvs, runtime state, caches, IDE files
│
├── README.md                      # Front door: assignment brief + implementation guide; links into docs/
│
├── docs/                          # All project documentation lives here
│   ├── README.md                  # Documentation index / hub (audience + reading order)
│   ├── design/                    # Architecture & design
│   │   ├── ARCHITECTURE.md        # System architecture, data flow, design decisions
│   │   ├── HLD.md                 # High-level design: context, containers, NFRs
│   │   └── LLD.md                 # Low-level design: modules, classes, contracts
│   ├── project/                   # Planning & repository layout
│   │   ├── IMPLEMENTATION_PLAN.md # Phased build plan & verification status
│   │   └── PROJECT_STRUCTURE.md   # This file
│   ├── guides/                    # Evaluation, operations & demo guides
│   │   ├── ABLATION.md            # Extractor/embedding ablation & provider trade-offs (feedback A)
│   │   ├── OBSERVABILITY.md       # Logging, tracing, metrics, retries, error handling (feedback B)
│   │   └── DEMO_SCRIPT.md         # 5–6 minute demo walkthrough
│   └── diagrams/
│       └── workflow.md            # Agent ↔ MCP workflow state machine + sequence (deliverable)
│
├── scripts/
│   ├── seed_data.py               # Idempotently seed sample job + resumes into the sandbox
│   └── ablation.py                # Embedding-provider ablation harness (metrics table)
│
├── data/                          # Sandbox root (external data source)
│   ├── jobs/
│   │   └── backend_engineer.md    # Sample job description
│   ├── resumes/
│   │   ├── alice_backend.md       # Sample resume (strong backend match)
│   │   ├── bob_frontend.md        # Sample resume (frontend — negative control)
│   │   └── carol_platform.json    # Sample resume (JSON resume — exercises JSON extractor)
│   ├── reports/                   # (runtime) generated match reports — gitignored
│   └── vector_store/              # (runtime) on-disk vector index — gitignored
│
├── checkpoints/                   # (runtime) LangGraph SQLite state — gitignored
│
├── src/profile_matcher/           # Installable package (src layout)
│   ├── __init__.py                # Package overview / version
│   ├── config.py                  # Typed configuration (pydantic-settings), cached singleton
│   ├── errors.py                  # Domain error hierarchy ↔ JSON-RPC error codes
│   ├── logging_config.py          # structlog setup (stderr-safe for stdio MCP)
│   ├── observability.py           # Tracing spans, metrics registry, retry policy
│   │
│   ├── mcp_server/                # ── PART A ──
│   │   ├── __init__.py
│   │   ├── filesystem.py          # SandboxedFileSystem — path-containment choke point
│   │   └── server.py              # FastMCP tools + resources + watch/batch + main()
│   │
│   ├── rag/                       # ── RETRIEVAL ──
│   │   ├── __init__.py
│   │   ├── extractors.py          # txt/md/json/pdf extraction + chunking (pluggable PDF backend)
│   │   ├── embeddings.py          # EmbeddingProvider: local/voyage/openai/hash + factory
│   │   ├── vector_store.py        # VectorStore: Chroma (persistent) / disk + factory
│   │   └── pipeline.py            # RagPipeline: index → retrieve → match_candidates
│   │
│   └── agent/                     # ── PART B ──
│       ├── __init__.py
│       ├── gateway.py             # ToolGateway: McpClientGateway | InProcessGateway
│       ├── llm.py                 # Reasoner: ClaudeReasoner | StubReasoner + factory
│       ├── state.py               # MatchingState (LangGraph TypedDict)
│       ├── nodes.py               # Node implementations + report rendering + routing
│       ├── graph.py               # State-machine wiring (build_matching_graph)
│       └── matching_agent.py      # Orchestration (run_matching) + CLI (main)
│
└── tests/                         # Offline-by-default test suite (38 passing)
    ├── __init__.py
    ├── conftest.py                # Sandbox + offline-config fixtures
    ├── test_filesystem.py         # Sandbox path-safety + FS ops
    ├── test_extractors.py         # Extraction + chunking
    ├── test_embeddings_store.py   # Embedder determinism + disk store persistence
    ├── test_mcp_tools.py          # Tool/resource registration + watch/batch
    ├── test_rag_pipeline.py       # Index/retrieve/rank
    ├── test_agent_graph.py        # End-to-end agent (in-process gateway)
    └── test_integration_e2e.py    # End-to-end over the real MCP subprocess (marked integration)
```

## Package boundaries

- **`mcp_server`** knows nothing about the agent, RAG reasoning, or LLMs. It only serves
  files over MCP. (It lazily imports `rag.extractors` for the `extract_text` batch op.)
- **`rag`** knows nothing about MCP or the agent. It is a reusable retrieval library.
- **`agent`** depends on abstractions (`ToolGateway`, `Reasoner`, `RagPipeline`), not on
  concrete filesystem or provider implementations.
- **Root modules** (`config`, `errors`, `logging_config`, `observability`) are shared by
  all three and depend on none of them.

This layering keeps the dependency graph acyclic and each layer independently testable.
