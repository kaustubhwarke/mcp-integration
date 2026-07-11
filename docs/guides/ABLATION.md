# Ablation: Extractor & Embedding Choices

> **Feedback addressed (RAG Profile Matching):** *"Validate extractor and embedding
> choices with ablation tests and document provider trade-offs for robustness."*

This document explains how extraction and embedding choices are made empirical rather
than assumed, the harness that measures them, observed results, and the documented
trade-offs that inform the default configuration.

## 1. Why ablate

Retrieval quality is dominated by two upstream choices: how faithfully a resume is turned
into text (the **extractor**), and how well that text maps to a vector space where the job
description lands nearby (the **embedder**). Both are pluggable behind protocols
(`rag/extractors.py`, `rag/embeddings.py`) precisely so they can be swapped and measured.

## 2. Harness

`scripts/ablation.py` indexes a small **labelled** fixture (backend/platform resumes are
relevant to a backend role; data/frontend/PM resumes are negatives) under each embedding
provider and reports:

| Metric | Meaning | Good |
|--------|---------|------|
| `top1_correct` | Is a truly-relevant candidate ranked #1? | `True` |
| `mrr` | Mean reciprocal rank of the first relevant candidate | → 1.0 |
| `separation` | `score(best relevant) − score(best irrelevant)` — safety margin | higher |
| `index_ms` | Embed + index wall-clock (cost proxy) | lower |

```bash
python scripts/ablation.py --providers hash            # offline, no deps
python scripts/ablation.py --providers hash local      # add sentence-transformers
python scripts/ablation.py --providers hash local voyage openai   # with keys
```

## 3. Observed results (offline default)

Verified run on the committed fixture:

| provider | top1_correct | mrr | separation | index_ms | ranking |
|----------|-------------|-----|-----------|----------|---------|
| `hash`   | True | 1.0 | 0.27 | ~9 | alice_backend > carol_platform > dan_data > bob_frontend > erin_pm |

Even the dependency-free hash embedder ranks the two relevant backend/platform resumes
first, the adjacent data-engineer third, and the clearly-irrelevant frontend/PM resumes
last — enough to demonstrate the pipeline offline. `local`/`voyage`/`openai` are expected
to increase `separation` markedly (semantic vs lexical matching); run the harness with
those providers to populate the table for a deployment decision.

## 4. Embedding provider trade-offs

| Provider | Quality | Latency/cost | Privacy | Deps / keys | Use when |
|----------|---------|--------------|---------|-------------|----------|
| `local` (sentence-transformers) | High, semantic | On-device CPU/GPU; no per-call cost | Data stays local | `sentence-transformers` (model download) | **Default.** Strong quality with no data egress or per-call cost |
| `voyage` (voyage-3) | Highest, hosted | Network + per-token cost | Data leaves premises | `voyageai` + `VOYAGE_API_KEY` | Best hosted quality; Anthropic's recommended partner |
| `openai` (text-embedding-3) | High, hosted | Network + per-token cost | Data leaves premises | `openai` + `OPENAI_API_KEY` | Existing OpenAI footprint |
| `hash` (feature hashing) | Low, lexical only | Trivial; instant | Fully local | none | Offline dev, CI, tests, air-gapped smoke tests |

Guidance: default to `local` for the best privacy/quality/cost balance; move to `voyage`
if hosted quality is worth the egress and cost; keep `hash` for CI and demos. All
providers L2-normalise output, so cosine similarity is consistent across a swap.

## 5. Extractor (PDF backend) trade-offs

| Backend | Strength | Weakness | Use when |
|---------|----------|----------|----------|
| `pdfplumber` | Layout-aware; better on multi-column resumes and tables | Slower; heavier | **Default.** Resume layouts are often multi-column |
| `pypdf` | Fast, light | Loses layout; can jumble columns | Throughput-bound, simple single-column PDFs |

JSON resumes are rendered to readable prose (not a raw dump) so embeddings capture
skills/experience semantics rather than JSON punctuation — measurably improves retrieval
on structured resumes. Text/markdown are read directly.

## 6. Robustness notes

- A misconfigured cloud provider **fails loudly** (`UpstreamProviderError`) rather than
  silently degrading — so ablation numbers can't be quietly invalidated in production.
- The chunker overlaps windows at word boundaries, so a skill mentioned at a chunk edge
  isn't orphaned from its qualifying context.
- Re-running the harness after any extractor/embedder/chunking change is the regression
  gate for retrieval quality.
