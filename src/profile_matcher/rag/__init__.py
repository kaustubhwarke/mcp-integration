"""Retrieval-Augmented Generation layer for candidate/job matching.

Four small, swappable pieces so extractor and embedding choices can be A/B'd and their
trade-offs documented (see ``docs/ABLATION.md``):

* :mod:`.extractors` — turn resume files (txt/md/json/pdf) into normalised text + chunks.
* :mod:`.embeddings` — pluggable embedding providers (local, voyage, openai, hash).
* :mod:`.vector_store` — external, on-disk vector index (Chroma, or a disk fallback).
* :mod:`.pipeline` — orchestrates ingest → embed → store → retrieve.
"""

from __future__ import annotations

from .extractors import Document, chunk_text, extract_document
from .pipeline import RagPipeline, RetrievedChunk

__all__ = [
    "Document",
    "chunk_text",
    "extract_document",
    "RagPipeline",
    "RetrievedChunk",
]
