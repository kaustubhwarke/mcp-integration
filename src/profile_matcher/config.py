"""Centralised, typed configuration (pydantic-settings).

All configuration flows through :class:`Settings`. Values are resolved from, in order
of precedence: explicit constructor args → environment variables (prefix ``PM_`` with
``__`` nested delimiter) → ``.env`` file → field defaults.

Keeping every tunable in one typed place is deliberate: it makes the system's
operational surface auditable, gives tests a single seam to override, and prevents the
"magic string scattered across modules" failure mode.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# --------------------------------------------------------------------------- #
# Component settings
# --------------------------------------------------------------------------- #


class LLMSettings(BaseSettings):
    """Large-language-model provider configuration (Part B agent reasoning)."""

    provider: Literal["anthropic", "stub"] = "anthropic"
    # Default to the current most capable Opus model. See docs for model choice.
    model: str = "claude-opus-4-8"
    max_tokens: int = 4096
    temperature: float = 0.0
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    # When True, force the deterministic offline stub even if a key is present
    # (used by CI). Auto-engaged when no API key is available.
    force_stub: bool = False


class EmbeddingSettings(BaseSettings):
    """Embedding provider configuration for the RAG retriever.

    The provider is pluggable so that extractor/embedding choices can be validated
    with ablation tests and their trade-offs documented (see docs/ABLATION.md).
    """

    provider: Literal["local", "voyage", "openai", "hash"] = "local"
    model: str = "sentence-transformers/all-MiniLM-L6-v2"
    # Batch size for embedding many chunks at once.
    batch_size: int = 32
    # Explicit dimensionality (0 = infer from the model at load time).
    dimensions: int = 0


class VectorStoreSettings(BaseSettings):
    """External, on-disk vector store. Never in-process/in-memory for durability."""

    provider: Literal["chroma", "disk"] = "chroma"
    persist_dir: Path = Path("./data/vector_store")
    collection: str = "resumes"
    # Cosine is the correct metric for normalised sentence embeddings.
    distance: Literal["cosine", "l2", "ip"] = "cosine"


class ExtractorSettings(BaseSettings):
    """Document-extraction configuration (resume text extraction)."""

    pdf_backend: Literal["pdfplumber", "pypdf"] = "pdfplumber"
    # Chunking controls for the RAG splitter.
    chunk_size: int = 800
    chunk_overlap: int = 120


class MCPSettings(BaseSettings):
    """Part A MCP server configuration."""

    # Filesystem sandbox root: every tool path is resolved and confined here.
    sandbox_root: Path = Path("./data")
    transport: Literal["stdio", "streamable-http", "sse"] = "stdio"
    host: str = "127.0.0.1"
    port: int = 8848
    server_name: str = "profile-matcher-fs"
    # Guardrail: reject batch_process calls larger than this.
    max_batch_size: int = 200
    # Default timeout for watch_directory when the caller omits one.
    watch_default_timeout_s: float = 30.0
    # Max bytes returned by read_file (protects the agent context window).
    max_read_bytes: int = 5_000_000


class CheckpointSettings(BaseSettings):
    """Agent state persistence (LangGraph checkpointer)."""

    backend: Literal["sqlite", "memory"] = "sqlite"
    path: Path = Path("./checkpoints/agent.sqlite")


class ObservabilitySettings(BaseSettings):
    """Logging, tracing and metrics configuration."""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "console"
    enable_tracing: bool = False
    otlp_endpoint: str = ""
    service_name: str = "profile-matcher"


# --------------------------------------------------------------------------- #
# Root settings
# --------------------------------------------------------------------------- #


class Settings(BaseSettings):
    """Root configuration aggregating all component settings.

    Nested settings are populated from ``PM_<SECTION>__<FIELD>`` env vars, e.g.
    ``PM_LLM__MODEL=claude-opus-4-8`` or ``PM_MCP__SANDBOX_ROOT=/srv/resumes``.
    """

    model_config = SettingsConfigDict(
        env_prefix="PM_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm: LLMSettings = Field(default_factory=LLMSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    vector_store: VectorStoreSettings = Field(default_factory=VectorStoreSettings)
    extractor: ExtractorSettings = Field(default_factory=ExtractorSettings)
    mcp: MCPSettings = Field(default_factory=MCPSettings)
    checkpoint: CheckpointSettings = Field(default_factory=CheckpointSettings)
    obs: ObservabilitySettings = Field(default_factory=ObservabilitySettings)

    @field_validator("mcp")
    @classmethod
    def _resolve_sandbox(cls, v: MCPSettings) -> MCPSettings:
        # Resolve the sandbox root to an absolute path once, up front, so every
        # subsequent path-containment check compares apples to apples.
        v.sandbox_root = v.sandbox_root.expanduser().resolve()
        return v


def _load_dotenv_into_environ() -> None:
    """Load ``.env`` into ``os.environ`` (idempotent, does not override real env vars).

    pydantic-settings reads ``.env`` for ``PM_``-prefixed fields, but *bare* variables
    such as ``ANTHROPIC_API_KEY`` (read by ``os.getenv`` here and by the Anthropic SDK)
    only become visible once ``.env`` is exported to the process environment. Real
    environment variables always win (``override=False``).
    """

    try:
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True), override=False)
    except Exception:  # noqa: BLE001 - dotenv is best-effort; never fatal
        pass


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide singleton settings instance.

    Cached so repeated calls are free and every component observes identical config.
    Tests clear the cache via :func:`reset_settings`.
    """

    _load_dotenv_into_environ()
    return Settings()


def reset_settings() -> None:
    """Clear the cached settings (test seam)."""

    get_settings.cache_clear()
