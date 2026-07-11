# Agent ↔ MCP Workflow (State Machine)

The matching agent is an explicit LangGraph state machine. Every filesystem interaction
crosses the MCP boundary via the client gateway; the LLM is invoked only at `rank`.

## State machine

```mermaid
stateDiagram-v2
    [*] --> load_job
    load_job --> discover: job text extracted
    load_job --> finalize: extract failed
    discover --> ingest: candidates found
    discover --> finalize: no candidates
    ingest --> retrieve: chunks indexed
    ingest --> finalize: nothing indexable
    retrieve --> rank: candidates ranked
    retrieve --> finalize: no matches
    rank --> report: shortlist ready (or degraded fallback)
    report --> [*]: status=completed
    finalize --> [*]: status=failed | no_candidates
```

## Node responsibilities & MCP interaction

| Node | Does | MCP tool / resource used | LLM |
|------|------|--------------------------|-----|
| `load_job` | Extract the job description text | `batch_process(extract_text)` | — |
| `discover` | Find candidate resume files | `resumes://index` resource → falls back to `search_files` | — |
| `ingest` | Extract + RAG-index each resume | `batch_process(extract_text)` | — |
| `retrieve` | Rank candidates by semantic match | *(RAG, no MCP)* | — |
| `rank` | Produce justified shortlist | *(none)* | **Claude** |
| `report` | Render + persist the report | `write_file` | — |
| `finalize` | Diagnostic report on failure/empty | `write_file` | — |

## Sequence (happy path over the wire)

```mermaid
sequenceDiagram
    participant U as User (CLI)
    participant A as Agent (LangGraph)
    participant G as MCP Client Gateway
    participant S as MCP Server (subprocess)
    participant R as RAG Pipeline
    participant L as Claude

    U->>A: run_matching(job, resumes_dir, top_n)
    A->>G: connect()
    G->>S: initialize / tools/list / resources/list (JSON-RPC)
    A->>G: batch_extract([job])
    G->>S: tools/call batch_process(extract_text)
    S-->>G: {ok, results:[job text]}
    A->>G: list_resumes(dir)
    G->>S: resources/read resumes://index
    S-->>G: [resume paths]
    A->>G: batch_extract(resume paths)
    G->>S: tools/call batch_process(extract_text)
    S-->>G: {ok, results:[texts]}
    A->>R: index_text(...) per resume
    A->>R: match_candidates(job_text, top_n)
    R-->>A: ranked candidates
    A->>L: shortlist(job, candidates)
    L-->>A: ranked shortlist + rationale
    A->>G: write_file(report_path, markdown)
    G->>S: tools/call write_file
    S-->>G: {ok}
    A-->>U: final state + report
```

## Error handling & durability

- Each node catches its own exceptions, appends a structured record to `state.errors`,
  and sets `status="failed"`; conditional edges divert to `finalize`, which **always
  writes a report** (never a silent crash).
- `rank` degrades gracefully: if the LLM fails, it falls back to retrieval order rather
  than failing the run.
- State is checkpointed to SQLite keyed by `run_id`, so a run is resumable/inspectable.
