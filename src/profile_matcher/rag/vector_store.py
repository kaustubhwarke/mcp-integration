"""External, on-disk vector store.

The assignment requires an external data source rather than in-process memory, so both
backends here persist to disk and survive process restarts:

* :class:`ChromaVectorStore` — ChromaDB ``PersistentClient`` (default, production).
* :class:`DiskVectorStore` — a dependency-free JSON-on-disk index with exact cosine
  search. Used when Chroma isn't installed and in offline CI. Still durable/external
  (writes to disk), just not ANN-indexed — fine for the corpus sizes here.

Both implement the same :class:`VectorStore` protocol so the pipeline is agnostic.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ..config import VectorStoreSettings, get_settings
from ..errors import UpstreamProviderError
from ..logging_config import get_logger

log = get_logger("rag.vector_store")


@runtime_checkable
class VectorStore(Protocol):
    """Minimal vector-store contract used by the RAG pipeline."""

    def add(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None: ...

    def query(self, embedding: list[float], k: int) -> list[dict[str, Any]]: ...

    def count(self) -> int: ...

    def reset(self) -> None: ...


class ChromaVectorStore:
    """ChromaDB-backed persistent store."""

    def __init__(self, persist_dir: Path, collection: str, distance: str = "cosine") -> None:
        try:
            import chromadb  # type: ignore
            from chromadb.config import Settings as ChromaConfig  # type: ignore
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise UpstreamProviderError("chromadb not installed") from exc

        persist_dir = Path(persist_dir).expanduser().resolve()
        persist_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=str(persist_dir), settings=ChromaConfig(anonymized_telemetry=False)
        )
        self._collection = self._client.get_or_create_collection(
            name=collection, metadata={"hnsw:space": distance}
        )
        self._name = collection
        log.info("vector_store.chroma.ready", dir=str(persist_dir), collection=collection)

    def add(self, ids, embeddings, documents, metadatas) -> None:  # type: ignore[no-untyped-def]
        # upsert so re-ingesting the same document id refreshes rather than duplicates.
        self._collection.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)

    def query(self, embedding: list[float], k: int) -> list[dict[str, Any]]:
        res = self._collection.query(query_embeddings=[embedding], n_results=k)
        out: list[dict[str, Any]] = []
        ids = (res.get("ids") or [[]])[0]
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for i, _id in enumerate(ids):
            distance = dists[i] if i < len(dists) else 0.0
            out.append(
                {
                    "id": _id,
                    "document": docs[i] if i < len(docs) else "",
                    "metadata": metas[i] if i < len(metas) else {},
                    "score": 1.0 - float(distance),  # cosine distance -> similarity
                }
            )
        return out

    def count(self) -> int:
        return int(self._collection.count())

    def reset(self) -> None:
        self._client.delete_collection(self._name)
        self._collection = self._client.get_or_create_collection(name=self._name, metadata={"hnsw:space": "cosine"})


class DiskVectorStore:
    """Dependency-free JSON-on-disk vector store with exact cosine search.

    Loads the index into memory for querying but always persists writes to disk, so it
    is durable across restarts (the "external, not ephemeral" requirement) without
    requiring a native ANN library. Suitable for the demo/test corpus scale.
    """

    def __init__(self, persist_dir: Path, collection: str) -> None:
        self.path = Path(persist_dir).expanduser().resolve() / f"{collection}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                self._index = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                log.warning("vector_store.disk.corrupt_reset", path=str(self.path))
                self._index = {}
        log.info("vector_store.disk.ready", path=str(self.path), items=len(self._index))

    def _flush(self) -> None:
        self.path.write_text(json.dumps(self._index), encoding="utf-8")

    def add(self, ids, embeddings, documents, metadatas) -> None:  # type: ignore[no-untyped-def]
        for _id, emb, doc, meta in zip(ids, embeddings, documents, metadatas):
            self._index[_id] = {"embedding": emb, "document": doc, "metadata": meta}
        self._flush()

    def query(self, embedding: list[float], k: int) -> list[dict[str, Any]]:
        scored = [
            {
                "id": _id,
                "document": entry["document"],
                "metadata": entry["metadata"],
                "score": _cosine(embedding, entry["embedding"]),
            }
            for _id, entry in self._index.items()
        ]
        scored.sort(key=lambda r: r["score"], reverse=True)
        return scored[:k]

    def count(self) -> int:
        return len(self._index)

    def reset(self) -> None:
        self._index = {}
        self._flush()


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def get_vector_store(settings: VectorStoreSettings | None = None) -> VectorStore:
    """Factory: build the configured vector store.

    Defaults to Chroma; if Chroma is unavailable (offline CI) it degrades to the disk
    store with a warning. Both are on-disk/external, so the durability contract holds
    either way.
    """

    settings = settings or get_settings().vector_store
    if settings.provider == "chroma":
        try:
            return ChromaVectorStore(settings.persist_dir, settings.collection, settings.distance)
        except UpstreamProviderError:
            log.warning("vector_store.chroma.unavailable", fallback="disk")
            return DiskVectorStore(settings.persist_dir, settings.collection)
    if settings.provider == "disk":
        return DiskVectorStore(settings.persist_dir, settings.collection)
    raise UpstreamProviderError(f"unknown vector store provider: {settings.provider}")
