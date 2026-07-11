# High-Level Design (HLD)

## 1. Scope

A two-tier system for MCP-mediated resume matching: an MCP **server** (data plane) and a
LangGraph **agent** (control plane). This document covers context, containers, external
interfaces, sequences, and non-functional requirements. Module- and class-level detail is
in [LLD.md](LLD.md).

## 2. Context diagram

```mermaid
flowchart LR
    user([Recruiter / CLI user])
    subgraph System[Profile Matcher]
      agent[Matching Agent - Part B]
      server[MCP FS Server - Part A]
      store[(Vector store - on disk)]
      ckpt[(SQLite checkpoints)]
    end
    fs[(Sandbox filesystem - resumes/jobs)]
    claude[[Anthropic Claude API]]
    embed[[Embedding provider]]

    user -->|job + resumes dir| agent
    agent <-->|MCP / JSON-RPC 2.0| server
    server <--> fs
    agent --> store
    agent --> ckpt
    agent -->|rank| claude
    agent -->|embed| embed
    agent -->|report| user
```

## 3. Containers / responsibilities

| Container | Responsibility | Tech |
|-----------|----------------|------|
| MCP FS Server | Sandboxed file tools + resources over MCP | `mcp` (FastMCP), JSON-RPC 2.0 |
| Matching Agent | Workflow orchestration, retrieval, reasoning | LangGraph, langchain-mcp-adapters |
| RAG pipeline | Extraction, chunking, embedding, retrieval | pypdf/pdfplumber, sentence-transformers, Chroma |
| Vector store | Durable similarity index | ChromaDB (persistent) / disk JSON |
| Checkpointer | Durable agent state | langgraph-checkpoint-sqlite |
| LLM | Ranking & justification | Claude (`claude-opus-4-8`) |

## 4. External interfaces

### 4.1 MCP (agent ↔ server)
- Transport: `stdio` (default), `streamable-http`, or `sse`.
- Methods: standard MCP `initialize`, `tools/list`, `tools/call`, `resources/list`,
  `resources/read`.
- Tool result contract: `{ok: bool, result?, error?}`; JSON-RPC error codes for faults.

### 4.2 LLM
- Anthropic Messages API via `langchain-anthropic`, structured output for the shortlist.
- Degrades to an offline deterministic reasoner when no key is present.

### 4.3 Configuration
- Environment / `.env` with `PM_` prefix; typed and validated at load.

## 5. Key sequences

The end-to-end happy-path sequence and the state machine (with error routing) are in
[docs/diagrams/workflow.md](docs/diagrams/workflow.md). Summary:

`load_job → discover → ingest → retrieve → rank → report`, with any step able to divert to
`finalize` (which always emits a report).

## 6. Non-functional requirements

| NFR | Approach | Verified by |
|-----|----------|-------------|
| **Security** | Path-containment sandbox; secrets only via env; logs to stderr on stdio | `test_filesystem.py` traversal tests |
| **Reliability** | Per-item batch error capture; graceful LLM fallback; retries with backoff | `test_mcp_tools.py`, `test_agent_graph.py` |
| **Durability** | External on-disk vector store; SQLite checkpoints | `test_embeddings_store.py` persist test |
| **Observability** | Structured logs, spans, metrics | [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) |
| **Testability** | Offline stubs, dependency injection | 38 passing tests, no network |
| **Portability** | stdio/HTTP transports; Windows/Linux | Verified on Windows + Python 3.12 |
| **Extensibility** | Protocols + factories for every provider | ablation harness |

## 7. Capacity assumptions

Designed for interactive recruiter-scale corpora (tens–thousands of resumes). The disk
vector store does exact search (fine at this scale); Chroma's ANN index is the path to
larger corpora with no interface change. Embedding is the dominant cost and is batched.

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Embedding/model choice hurts recall | Ablation harness quantifies before committing |
| PDF extraction quality varies | Two interchangeable backends; ablation compares |
| LLM outage / refusal | Graceful fallback to retrieval order; run still completes |
| Path traversal / data exfiltration | Single sandbox choke point, dedicated error code, tested |
| Protocol stream corruption (stdio) | Logs routed to stderr, never stdout |
