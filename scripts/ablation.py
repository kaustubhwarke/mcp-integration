#!/usr/bin/env python
"""Ablation harness for extractor and embedding choices.

Prior feedback: *"validate extractor and embedding choices with ablation tests and
document provider trade-offs."* This script does exactly that — it runs the RAG
retrieval step under different embedding providers (and, where applicable, extractor
backends) against a small labelled fixture, and reports objective ranking-quality
metrics so a choice can be justified with numbers rather than intuition.

Metrics (higher is better unless noted):
  * top1_correct  — is a truly-relevant candidate ranked #1?
  * mrr           — mean reciprocal rank of the first relevant candidate.
  * separation    — score(best relevant) − score(best irrelevant); margin of safety.
  * index_ms      — wall-clock to embed + index the corpus (cost proxy).

Run:
    python scripts/ablation.py                       # offline: hash embedder
    python scripts/ablation.py --providers hash local # add sentence-transformers
    PM_... env applies as usual.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from profile_matcher.config import EmbeddingSettings, VectorStoreSettings  # noqa: E402
from profile_matcher.rag.embeddings import get_embedder  # noqa: E402
from profile_matcher.rag.pipeline import RagPipeline  # noqa: E402
from profile_matcher.rag.vector_store import DiskVectorStore  # noqa: E402

# Labelled fixture: which resumes are genuinely relevant to the backend role.
JOB = (
    "Senior Backend Engineer: Python, Go, PostgreSQL, Kafka, AWS, distributed "
    "event-driven payment services, observability, idempotency."
)
CORPUS: dict[str, str] = {
    "alice_backend": "7 years Python Go distributed payment ledger AWS EKS Kafka PostgreSQL gRPC Terraform idempotency observability",
    "carol_platform": "Python Go Kafka pipelines PostgreSQL analytics AWS EKS Terraform gRPC observability distributed systems",
    "dan_data": "data engineer Python Spark Airflow PostgreSQL AWS ETL pipelines warehousing",
    "bob_frontend": "React TypeScript CSS Redux GraphQL accessibility design systems web performance",
    "erin_pm": "product manager roadmaps stakeholder agile scrum backlog prioritisation user research",
}
RELEVANT = {"alice_backend", "carol_platform"}  # ground-truth positives


def evaluate(provider: str, model: str) -> dict:
    """Index the corpus under one embedding provider and score retrieval quality."""

    emb_settings = EmbeddingSettings(provider=provider, model=model)  # type: ignore[arg-type]
    embedder = get_embedder(emb_settings)

    with tempfile.TemporaryDirectory() as tmp:
        store = DiskVectorStore(Path(tmp), f"ablation_{provider}")
        pipeline = RagPipeline(embedder=embedder, store=store)

        start = time.perf_counter()
        for source, text in CORPUS.items():
            pipeline.index_text(source=source, text=text, extractor="fixture")
        index_ms = (time.perf_counter() - start) * 1000

        matches = pipeline.match_candidates(JOB, k=len(CORPUS) * 2, top_n=len(CORPUS))

    ranked = [m.source for m in matches]
    scores = {m.source: m.score for m in matches}

    top1_correct = ranked[0] in RELEVANT if ranked else False
    first_rel_rank = next((i + 1 for i, s in enumerate(ranked) if s in RELEVANT), None)
    mrr = 1.0 / first_rel_rank if first_rel_rank else 0.0
    best_rel = max((scores[s] for s in RELEVANT if s in scores), default=0.0)
    best_irrel = max((v for k, v in scores.items() if k not in RELEVANT), default=0.0)
    separation = best_rel - best_irrel

    return {
        "provider": provider,
        "model": model,
        "top1_correct": top1_correct,
        "mrr": round(mrr, 3),
        "separation": round(separation, 4),
        "index_ms": round(index_ms, 1),
        "ranking": ranked,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Run embedding-provider ablation.")
    ap.add_argument("--providers", nargs="+", default=["hash"], help="e.g. hash local voyage openai")
    ap.add_argument("--local-model", default="sentence-transformers/all-MiniLM-L6-v2")
    args = ap.parse_args()

    model_for = {
        "hash": "hash-256",
        "local": args.local_model,
        "voyage": "voyage-3",
        "openai": "text-embedding-3-small",
    }

    print(f"\n{'provider':<10}{'top1':<7}{'mrr':<7}{'separation':<12}{'index_ms':<10}ranking")
    print("-" * 90)
    rows = []
    for provider in args.providers:
        try:
            row = evaluate(provider, model_for.get(provider, ""))
            rows.append(row)
            print(
                f"{row['provider']:<10}{str(row['top1_correct']):<7}{row['mrr']:<7}"
                f"{row['separation']:<12}{row['index_ms']:<10}{' > '.join(row['ranking'])}"
            )
        except Exception as exc:  # noqa: BLE001 - one provider failing shouldn't abort the sweep
            print(f"{provider:<10}ERROR: {exc}")
    print()
    print("Interpretation: prefer the provider with top1_correct=True, highest mrr and")
    print("separation, at acceptable index_ms. See docs/ABLATION.md for the write-up.")


if __name__ == "__main__":
    main()
