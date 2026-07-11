"""Pluggable embedding providers.

Retrieval quality hinges on the embedding model. Rather than hard-wire one choice, the
system exposes a small :class:`EmbeddingProvider` protocol with four implementations so
they can be swapped and benchmarked head-to-head (``docs/ABLATION.md`` and
``scripts/ablation.py``):

* ``local``  — sentence-transformers, on-device, no API key, strong default.
* ``voyage`` — Voyage AI, Anthropic's recommended hosted embeddings.
* ``openai`` — OpenAI ``text-embedding-3`` family.
* ``hash``   — deterministic feature-hashing embedder with **no external deps**, so the
               whole pipeline (and CI) runs fully offline. Lower quality; documented.

All providers L2-normalise their output so cosine similarity == dot product downstream.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol, runtime_checkable

from ..config import EmbeddingSettings, get_settings
from ..errors import UpstreamProviderError
from ..logging_config import get_logger
from ..observability import METRICS, retryable

log = get_logger("rag.embeddings")

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Contract every embedding backend implements."""

    name: str
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _l2_normalise(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return vec
    return [x / norm for x in vec]


class HashEmbedder:
    """Deterministic feature-hashing embedder — zero external dependencies.

    Not competitive with learned embeddings, but it is fast, reproducible, and lets the
    end-to-end system run without downloading models or holding API keys. This is the
    default in tests and the offline fallback path.
    """

    name = "hash"

    def __init__(self, dimensions: int = 256) -> None:
        self.dimensions = dimensions

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = _TOKEN_RE.findall(text.lower())
        for tok in tokens:
            h = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dimensions
            sign = 1.0 if (h >> 8) & 1 else -1.0
            vec[idx] += sign
        return _l2_normalise(vec)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class LocalEmbedder:
    """sentence-transformers embedder (runs on-device)."""

    name = "local"

    def __init__(self, model: str, batch_size: int = 32) -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise UpstreamProviderError(
                "sentence-transformers not installed; use provider='hash' offline or install it",
            ) from exc
        self._model = SentenceTransformer(model)
        self.batch_size = batch_size
        self.dimensions = int(self._model.get_sentence_embedding_dimension())
        log.info("embedder.local.loaded", model=model, dims=self.dimensions)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with METRICS.timer("embed.documents", provider=self.name):
            arr = self._model.encode(
                texts, batch_size=self.batch_size, normalize_embeddings=True, show_progress_bar=False
            )
        return [list(map(float, row)) for row in arr]

    def embed_query(self, text: str) -> list[float]:
        arr = self._model.encode([text], normalize_embeddings=True, show_progress_bar=False)
        return list(map(float, arr[0]))


class VoyageEmbedder:
    """Voyage AI hosted embeddings (Anthropic's recommended embedding partner)."""

    name = "voyage"

    def __init__(self, model: str = "voyage-3", batch_size: int = 32) -> None:
        try:
            import voyageai  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise UpstreamProviderError("voyageai not installed") from exc
        self._client = voyageai.Client()
        self.model = model
        self.batch_size = batch_size
        self.dimensions = 1024  # voyage-3 default

    @retryable()
    def _encode(self, texts: list[str], input_type: str) -> list[list[float]]:
        try:
            resp = self._client.embed(texts, model=self.model, input_type=input_type)
            return [_l2_normalise(v) for v in resp.embeddings]
        except Exception as exc:  # noqa: BLE001
            raise UpstreamProviderError(f"voyage embed failed: {exc}") from exc

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._encode(texts[i : i + self.batch_size], "document"))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._encode([text], "query")[0]


class OpenAIEmbedder:
    """OpenAI text-embedding-3 embeddings."""

    name = "openai"

    def __init__(self, model: str = "text-embedding-3-small", batch_size: int = 64) -> None:
        try:
            from openai import OpenAI  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise UpstreamProviderError("openai not installed") from exc
        self._client = OpenAI()
        self.model = model
        self.batch_size = batch_size
        self.dimensions = 1536 if "small" in model else 3072

    @retryable()
    def _encode(self, texts: list[str]) -> list[list[float]]:
        try:
            resp = self._client.embeddings.create(model=self.model, input=texts)
            return [_l2_normalise(d.embedding) for d in resp.data]
        except Exception as exc:  # noqa: BLE001
            raise UpstreamProviderError(f"openai embed failed: {exc}") from exc

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._encode(texts[i : i + self.batch_size]))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._encode([text])[0]


def get_embedder(settings: EmbeddingSettings | None = None) -> EmbeddingProvider:
    """Factory: build the configured embedding provider.

    Falls back to :class:`HashEmbedder` (with a loud warning) only for the ``hash``
    provider or when explicitly requested — never silently, so a misconfigured cloud
    provider surfaces as an error rather than degraded-but-passing behaviour.
    """

    settings = settings or get_settings().embedding
    provider = settings.provider
    dims = settings.dimensions or 256

    if provider == "hash":
        return HashEmbedder(dimensions=dims)
    if provider == "local":
        # sentence-transformers is an optional extra (pip install ".[local]"). If it is
        # not present, degrade to the offline hash embedder with a loud, actionable
        # warning rather than crashing — this keeps the light base install usable.
        try:
            return LocalEmbedder(settings.model, batch_size=settings.batch_size)
        except UpstreamProviderError:
            log.warning(
                "embedder.local.unavailable",
                fallback="hash",
                hint="install local embeddings with: pip install -e '.[local]'",
            )
            return HashEmbedder(dimensions=dims)
    if provider == "voyage":
        return VoyageEmbedder(settings.model if "voyage" in settings.model else "voyage-3", batch_size=settings.batch_size)
    if provider == "openai":
        model = settings.model if "embedding" in settings.model else "text-embedding-3-small"
        return OpenAIEmbedder(model, batch_size=settings.batch_size)
    raise UpstreamProviderError(f"unknown embedding provider: {provider}")
