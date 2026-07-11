"""RAG pipeline: ingest → chunk → embed → store → retrieve.

The pipeline is the single object the agent talks to for retrieval. It composes an
extractor, a chunker, an embedding provider, and a vector store — each independently
swappable — and exposes two operations the agent needs:

* :meth:`index_document` / :meth:`index_paths` — build the searchable index.
* :meth:`retrieve` and :meth:`match_candidates` — chunk-level and candidate-level search.

Candidate-level matching aggregates chunk scores per source document so a resume that
matches a job description across several sections ranks above one with a single strong
chunk — closer to how a recruiter reads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings, get_settings
from ..logging_config import get_logger
from ..observability import METRICS, span
from .embeddings import EmbeddingProvider, get_embedder
from .extractors import Document, chunk_text, extract_document
from .vector_store import VectorStore, get_vector_store

log = get_logger("rag.pipeline")


@dataclass
class RetrievedChunk:
    """One retrieved chunk with provenance and score."""

    id: str
    source: str
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CandidateMatch:
    """A candidate document ranked by aggregated chunk evidence."""

    source: str
    score: float
    matched_chunks: int
    top_snippet: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "score": round(self.score, 4),
            "matched_chunks": self.matched_chunks,
            "top_snippet": self.top_snippet,
            "metadata": self.metadata,
        }


class RagPipeline:
    """Composable RAG pipeline over a pluggable embedder and vector store."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        embedder: EmbeddingProvider | None = None,
        store: VectorStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.embedder = embedder or get_embedder(self.settings.embedding)
        self.store = store or get_vector_store(self.settings.vector_store)
        log.info(
            "rag.pipeline.init",
            embedder=self.embedder.name,
            embed_dims=getattr(self.embedder, "dimensions", None),
            store=type(self.store).__name__,
        )

    # ------------------------------------------------------------------ #
    # Indexing
    # ------------------------------------------------------------------ #
    def index_document(self, abs_path: str | Path, *, extra_metadata: dict[str, Any] | None = None) -> int:
        """Extract, chunk, embed and store a single document. Returns #chunks indexed."""

        abs_path = Path(abs_path)
        doc: Document = extract_document(abs_path, pdf_backend=self.settings.extractor.pdf_backend)
        return self.index_text(
            source=abs_path.name,
            text=doc.text,
            extractor=doc.extractor,
            extra_metadata={"path": str(abs_path), "pages": doc.pages, **(extra_metadata or {})},
        )

    def index_text(
        self,
        *,
        source: str,
        text: str,
        extractor: str = "external",
        extra_metadata: dict[str, Any] | None = None,
    ) -> int:
        """Chunk, embed and store already-extracted text.

        This is the seam the agent uses: it receives extracted text over MCP and indexes
        it here without the RAG layer reaching back to the filesystem, keeping the
        agent's "no direct FS access" contract intact.
        """

        with span("rag.index_text", source=source):
            if not text or not text.strip():
                log.warning("rag.index.empty", source=source, extractor=extractor)
                return 0
            chunks = chunk_text(text)
            if not chunks:
                return 0
            ids = [f"{source}::{i}" for i in range(len(chunks))]
            embeddings = self.embedder.embed_documents(chunks)
            metadatas = [
                {"source": source, "chunk_index": i, "extractor": extractor, **(extra_metadata or {})}
                for i in range(len(chunks))
            ]
            self.store.add(ids=ids, embeddings=embeddings, documents=chunks, metadatas=metadatas)
            METRICS.incr("rag.chunks_indexed", value=len(chunks))
            log.info("rag.index.done", source=source, chunks=len(chunks), extractor=extractor)
            return len(chunks)

    def index_paths(self, paths: list[str | Path]) -> dict[str, Any]:
        """Index many documents, capturing per-document failures without aborting."""

        indexed = 0
        results: list[dict[str, Any]] = []
        for p in paths:
            try:
                n = self.index_document(p)
                indexed += n
                results.append({"path": str(p), "ok": True, "chunks": n})
            except Exception as exc:  # noqa: BLE001 - one bad doc must not sink the batch
                log.warning("rag.index.failed", path=str(p), error=str(exc))
                results.append({"path": str(p), "ok": False, "error": str(exc)})
        return {"indexed_chunks": indexed, "documents": results, "store_count": self.store.count()}

    # ------------------------------------------------------------------ #
    # Retrieval
    # ------------------------------------------------------------------ #
    def retrieve(self, query: str, *, k: int = 8) -> list[RetrievedChunk]:
        """Return the top-``k`` chunks most similar to ``query``."""

        with span("rag.retrieve", k=k):
            q_emb = self.embedder.embed_query(query)
            rows = self.store.query(q_emb, k=k)
        return [
            RetrievedChunk(
                id=r["id"],
                source=(r.get("metadata") or {}).get("source", r["id"].split("::")[0]),
                text=r["document"],
                score=float(r["score"]),
                metadata=r.get("metadata") or {},
            )
            for r in rows
        ]

    def match_candidates(self, query: str, *, k: int = 20, top_n: int = 5) -> list[CandidateMatch]:
        """Rank candidate documents against ``query`` by aggregating chunk evidence.

        Scoring: a candidate's score is the mean of its top-3 chunk similarities, with a
        small bonus for breadth (number of matching chunks). This rewards resumes that
        align with the job on multiple dimensions over a single lucky keyword hit.
        """

        chunks = self.retrieve(query, k=k)
        by_source: dict[str, list[RetrievedChunk]] = {}
        for c in chunks:
            by_source.setdefault(c.source, []).append(c)

        matches: list[CandidateMatch] = []
        for source, group in by_source.items():
            group.sort(key=lambda c: c.score, reverse=True)
            top = group[:3]
            base = sum(c.score for c in top) / len(top)
            breadth_bonus = min(len(group), 5) * 0.01
            matches.append(
                CandidateMatch(
                    source=source,
                    score=base + breadth_bonus,
                    matched_chunks=len(group),
                    top_snippet=group[0].text[:280],
                    metadata=group[0].metadata,
                )
            )
        matches.sort(key=lambda m: m.score, reverse=True)
        return matches[:top_n]

    def count(self) -> int:
        return self.store.count()

    def reset(self) -> None:
        self.store.reset()
