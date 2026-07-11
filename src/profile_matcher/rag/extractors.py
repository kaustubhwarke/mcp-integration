"""Document extraction and chunking.

Resumes arrive as text, markdown, JSON, or PDF. The extractor normalises each to plain
text and records *which* extractor produced it, so ablation studies can attribute
retrieval quality to the extraction backend (a direct response to the feedback that
extractor choices should be validated and documented).

PDF extraction has two interchangeable backends — ``pdfplumber`` (layout-aware, better
on multi-column resumes) and ``pypdf`` (faster, lighter). Selected via
``PM_EXTRACTOR__PDF_BACKEND``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..errors import NotFoundError, UnsupportedError
from ..logging_config import get_logger

log = get_logger("rag.extractors")

TEXT_SUFFIXES = {".txt", ".md", ".markdown"}
JSON_SUFFIXES = {".json"}
PDF_SUFFIXES = {".pdf"}


@dataclass
class Document:
    """A normalised document ready for chunking and embedding."""

    source_path: str
    text: str
    extractor: str
    pages: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not self.text or not self.text.strip()


def extract_document(path: Path, *, pdf_backend: str | None = None) -> Document:
    """Extract normalised text from ``path`` (absolute), dispatching by suffix.

    Raises:
        NotFoundError: if the file does not exist.
        UnsupportedError: if the suffix is not a supported document type.
    """

    path = Path(path)
    if not path.exists() or not path.is_file():
        raise NotFoundError("document not found", data={"path": str(path)})

    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return _extract_text(path)
    if suffix in JSON_SUFFIXES:
        return _extract_json(path)
    if suffix in PDF_SUFFIXES:
        backend = pdf_backend or get_settings().extractor.pdf_backend
        return _extract_pdf(path, backend=backend)
    raise UnsupportedError(
        "unsupported document type",
        data={"path": str(path), "suffix": suffix},
    )


def _extract_text(path: Path) -> Document:
    text = path.read_text(encoding="utf-8", errors="replace")
    return Document(source_path=str(path), text=text, extractor="text", pages=1)


def _extract_json(path: Path) -> Document:
    """Flatten a structured resume JSON into descriptive text.

    JSON resumes (e.g. the JSON Resume schema) embed structure that would be lost if we
    dumped the raw string. We render key sections into readable prose so embeddings
    capture semantics (skills, experience) rather than JSON punctuation.
    """

    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Not valid JSON — fall back to treating it as text rather than failing.
        return Document(source_path=str(path), text=raw, extractor="json-as-text", pages=1)

    text = _render_json_resume(data)
    return Document(source_path=str(path), text=text, extractor="json", pages=1, metadata={"structured": True})


def _render_json_resume(data: Any, _depth: int = 0) -> str:
    """Recursively render a JSON structure to indented, human-readable text."""

    lines: list[str] = []
    indent = "  " * _depth
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                lines.append(f"{indent}{key}:")
                lines.append(_render_json_resume(value, _depth + 1))
            else:
                lines.append(f"{indent}{key}: {value}")
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, (dict, list)):
                lines.append(_render_json_resume(item, _depth + 1))
            else:
                lines.append(f"{indent}- {item}")
    else:
        lines.append(f"{indent}{data}")
    return "\n".join(l for l in lines if l.strip())


def _extract_pdf(path: Path, *, backend: str) -> Document:
    """Extract text from a PDF using the selected backend."""

    if backend == "pdfplumber":
        try:
            import pdfplumber  # type: ignore

            parts: list[str] = []
            with pdfplumber.open(str(path)) as pdf:
                for page in pdf.pages:
                    parts.append(page.extract_text() or "")
            return Document(
                source_path=str(path),
                text="\n\n".join(parts).strip(),
                extractor="pdfplumber",
                pages=len(parts),
            )
        except ImportError:
            log.warning("pdfplumber.missing", fallback="pypdf")
            backend = "pypdf"

    if backend == "pypdf":
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(str(path))
            parts = [(page.extract_text() or "") for page in reader.pages]
            return Document(
                source_path=str(path),
                text="\n\n".join(parts).strip(),
                extractor="pypdf",
                pages=len(parts),
            )
        except ImportError as exc:
            raise UnsupportedError(
                "no PDF backend available; install pdfplumber or pypdf",
                data={"path": str(path)},
            ) from exc

    raise UnsupportedError("unknown pdf backend", data={"backend": backend})


def chunk_text(text: str, *, chunk_size: int | None = None, overlap: int | None = None) -> list[str]:
    """Split ``text`` into overlapping character windows for embedding.

    Overlap preserves context across boundaries so a skill mentioned at the end of one
    chunk is not orphaned from the sentence that qualifies it. Splits are nudged to the
    nearest whitespace to avoid cutting words in half.
    """

    settings = get_settings().extractor
    size = chunk_size or settings.chunk_size
    ov = overlap if overlap is not None else settings.chunk_overlap
    if size <= 0:
        raise ValueError("chunk_size must be positive")
    if ov >= size:
        raise ValueError("overlap must be smaller than chunk_size")

    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        # Nudge the cut to the last whitespace within the window (word boundary).
        if end < n:
            ws = text.rfind(" ", start + size - ov, end)
            if ws != -1 and ws > start:
                end = ws
        chunks.append(text[start:end].strip())
        if end >= n:
            break
        start = max(end - ov, start + 1)
    return [c for c in chunks if c]
