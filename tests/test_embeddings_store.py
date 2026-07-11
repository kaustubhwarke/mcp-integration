"""Tests for embedding providers and the on-disk vector store."""

from __future__ import annotations

import math
from pathlib import Path

from profile_matcher.rag.embeddings import HashEmbedder, get_embedder
from profile_matcher.rag.vector_store import DiskVectorStore


def test_hash_embedder_deterministic_and_normalised() -> None:
    emb = HashEmbedder(dimensions=64)
    a = emb.embed_query("python kafka aws")
    b = emb.embed_query("python kafka aws")
    assert a == b  # deterministic
    assert len(a) == 64
    norm = math.sqrt(sum(x * x for x in a))
    assert abs(norm - 1.0) < 1e-6  # L2-normalised


def test_hash_embedder_discriminates() -> None:
    emb = HashEmbedder(dimensions=256)
    backend = emb.embed_query("python postgresql kafka distributed systems")
    frontend = emb.embed_query("react typescript css design systems")
    query = emb.embed_query("backend python kafka postgresql")
    dot_backend = sum(x * y for x, y in zip(query, backend))
    dot_frontend = sum(x * y for x, y in zip(query, frontend))
    assert dot_backend > dot_frontend


def test_factory_returns_hash(settings) -> None:  # noqa: ANN001
    emb = get_embedder(settings.embedding)
    assert emb.name == "hash"


def test_disk_store_roundtrip_and_persist(tmp_path: Path) -> None:
    store = DiskVectorStore(tmp_path, "c")
    store.add(
        ids=["a::0", "b::0"],
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
        documents=["alpha", "beta"],
        metadatas=[{"source": "a"}, {"source": "b"}],
    )
    assert store.count() == 2
    hits = store.query([1.0, 0.0], k=1)
    assert hits[0]["id"] == "a::0"
    assert hits[0]["score"] > 0.99

    # Persistence: a fresh instance sees the same data from disk.
    reopened = DiskVectorStore(tmp_path, "c")
    assert reopened.count() == 2


def test_disk_store_reset(tmp_path: Path) -> None:
    store = DiskVectorStore(tmp_path, "c")
    store.add(ids=["x::0"], embeddings=[[1.0]], documents=["d"], metadatas=[{}])
    store.reset()
    assert store.count() == 0
