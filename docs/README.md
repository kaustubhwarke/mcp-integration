# Documentation

This folder is the complete documentation set for **mcp-integration** (Profile Matcher
over Model Context Protocol). The repository root [`../README.md`](../README.md) is the
front door — it carries the **assignment brief** and a **quickstart/usage guide**. This
hub indexes everything else and suggests a reading order per audience.

> New here? Read [`../README.md`](../README.md) first (what it is + how to run it), then
> come back and pick a track below.

---

## Reading order by audience

**Evaluator / reviewer (grading the assignment)**
1. [`../README.md`](../README.md) → *Assignment mapping* (requirement → where it's met)
2. [ARCHITECTURE.md](design/ARCHITECTURE.md) — the two-part design and key decisions
3. [diagrams/workflow.md](diagrams/workflow.md) — the agent ↔ MCP state machine (deliverable)
4. [DEMO_SCRIPT.md](guides/DEMO_SCRIPT.md) — how the demo video maps to the system
5. [ABLATION.md](guides/ABLATION.md) + [OBSERVABILITY.md](guides/OBSERVABILITY.md) — how prior feedback was addressed

**Developer (extending or maintaining the code)**
1. [ARCHITECTURE.md](design/ARCHITECTURE.md) — components, data flow, boundaries
2. [PROJECT_STRUCTURE.md](project/PROJECT_STRUCTURE.md) — where every file lives
3. [LLD.md](design/LLD.md) — module/class/contract detail
4. [OBSERVABILITY.md](guides/OBSERVABILITY.md) — logging, tracing, metrics, retries, error handling
5. [IMPLEMENTATION_PLAN.md](project/IMPLEMENTATION_PLAN.md) — how it was built, phase by phase

**Architect (evaluating the design)**
1. [HLD.md](design/HLD.md) — context, containers, interfaces, non-functional requirements
2. [ARCHITECTURE.md](design/ARCHITECTURE.md) — decisions, deployment topologies, scaling
3. [ABLATION.md](guides/ABLATION.md) — evidence behind the retrieval/embedding choices

---

## Document index

| Document | What it covers | Primary audience |
|----------|----------------|------------------|
| [ARCHITECTURE.md](design/ARCHITECTURE.md) | System architecture, component overview, data flow, key design decisions, deployment topologies, extension points | Everyone |
| [HLD.md](design/HLD.md) | High-level design — context & container diagrams, external interfaces, non-functional requirements, risks | Architects, reviewers |
| [LLD.md](design/LLD.md) | Low-level design — per-module classes, methods, and the error-handling contract | Developers |
| [IMPLEMENTATION_PLAN.md](project/IMPLEMENTATION_PLAN.md) | Phased build plan, exit criteria per phase, verification performed, future work | Reviewers, developers |
| [PROJECT_STRUCTURE.md](project/PROJECT_STRUCTURE.md) | Full package/file hierarchy with the responsibility of each file, and package boundaries | Developers |
| [ABLATION.md](guides/ABLATION.md) | Extractor & embedding ablation methodology, observed metrics, and provider trade-offs (RAG feedback) | Reviewers, ML/dev |
| [OBSERVABILITY.md](guides/OBSERVABILITY.md) | State persistence, structured error handling, logging/tracing/metrics, retry policy (agentic feedback) | Developers, ops |
| [DEMO_SCRIPT.md](guides/DEMO_SCRIPT.md) | Tested, copy-pasteable 5–6 minute demo-video walkthrough (PowerShell) | Presenter |
| [diagrams/workflow.md](diagrams/workflow.md) | Agent ↔ MCP workflow **state machine** + over-the-wire sequence (Mermaid) — the required workflow diagram | Everyone |

---

## How the assignment deliverables map to these docs

| Deliverable (from the brief) | Where it's documented |
|------------------------------|-----------------------|
| JSON-RPC 2.0 MCP server with resource discovery | [ARCHITECTURE.md](design/ARCHITECTURE.md), [LLD.md](design/LLD.md) §Part A; surface table in [`../README.md`](../README.md) |
| `watch_directory()` / `batch_process()` | [LLD.md](design/LLD.md) §4.2; [ARCHITECTURE.md](design/ARCHITECTURE.md) |
| Agent ↔ MCP state machine / workflow diagram | [diagrams/workflow.md](diagrams/workflow.md) |
| Test scenarios | [IMPLEMENTATION_PLAN.md](project/IMPLEMENTATION_PLAN.md) §Phase 5; `../tests/` |
| Design docs (Architecture/HLD/LLD/Plan/Structure) | this folder |
| Demo video (5–6 min) | [DEMO_SCRIPT.md](guides/DEMO_SCRIPT.md) |
| RAG feedback (validate extractor/embedding choices) | [ABLATION.md](guides/ABLATION.md) |
| Agentic feedback (persistence, errors, observability) | [OBSERVABILITY.md](guides/OBSERVABILITY.md) |

---

## Conventions used across these docs

- **Diagrams** are [Mermaid](https://mermaid.js.org/) or ASCII so they render on GitHub
  and in most Markdown viewers without tooling.
- **Links** between documents are relative within this folder; links back to the project
  root use `../` (e.g. [`../README.md`](../README.md)).
- **Command snippets** are run from the **repository root** and use PowerShell syntax
  (the environment this was built and verified on) unless noted; paths in commands are
  therefore repo-root-relative, not relative to this folder.
- Code references use `path:symbol` (e.g. `mcp_server/server.py::watch_directory`) and
  point at files under `../src/profile_matcher/`.
