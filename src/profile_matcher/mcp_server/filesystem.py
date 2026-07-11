"""Sandboxed filesystem operations — the security-critical core of Part A.

Every path an MCP client supplies is *untrusted input*. This module is the single
choke point that resolves and confines paths to a configured sandbox root, so no tool
can read or write outside it (defends against ``..`` traversal, absolute-path escape,
and symlink escape). The MCP tool layer (``server.py``) never touches the filesystem
directly — it always goes through :class:`SandboxedFileSystem`.

The class is deliberately pure/synchronous and free of MCP concerns so it can be unit
tested in isolation and reused by the RAG layer.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..errors import (
    InvalidParamsError,
    NotFoundError,
    PathNotAllowedError,
    PayloadTooLargeError,
)
from ..logging_config import get_logger

log = get_logger("mcp_server.fs")

# Extensions we treat as resume/profile documents for resource discovery.
RESUME_EXTENSIONS = {".txt", ".md", ".pdf", ".json"}

# Top-level sandbox directories that hold generated/runtime artifacts, not source
# documents. Excluded from resume discovery so the index isn't polluted by reports or
# the vector-store dump.
RUNTIME_DIRS = {"reports", "vector_store", "incoming", "processed", "chroma", ".chroma", "checkpoints"}


@dataclass(frozen=True)
class FileMetadata:
    """Serialisable file metadata returned by ``get_file_metadata``."""

    path: str  # sandbox-relative
    name: str
    size_bytes: int
    is_dir: bool
    is_file: bool
    modified_at: str  # ISO-8601 UTC
    suffix: str

    def as_dict(self) -> dict:
        return asdict(self)


class SandboxedFileSystem:
    """Filesystem access confined to ``root``.

    All public methods accept **sandbox-relative** paths (or absolute paths that still
    resolve inside the root) and return sandbox-relative paths, so the absolute
    location of the sandbox never leaks to clients.
    """

    def __init__(self, root: Path, *, max_read_bytes: int = 5_000_000) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_read_bytes = max_read_bytes
        log.info("sandbox.init", root=str(self.root), max_read_bytes=max_read_bytes)

    # ------------------------------------------------------------------ #
    # Path safety
    # ------------------------------------------------------------------ #
    def resolve(self, rel_path: str | os.PathLike[str]) -> Path:
        """Resolve ``rel_path`` against the root and assert it stays inside.

        Raises:
            InvalidParamsError: if the path is empty/None.
            PathNotAllowedError: if the resolved path escapes the sandbox root.
        """

        if rel_path is None or str(rel_path).strip() == "":
            raise InvalidParamsError("path must be a non-empty string")

        candidate = Path(rel_path)
        # Absolute paths are only allowed if they already live under root.
        combined = candidate if candidate.is_absolute() else (self.root / candidate)
        # strict=False: the target may not exist yet (e.g. write_file).
        resolved = combined.resolve(strict=False)

        if resolved != self.root and self.root not in resolved.parents:
            raise PathNotAllowedError(
                "path escapes the sandbox root",
                data={"requested": str(rel_path)},
            )
        return resolved

    def _to_rel(self, abs_path: Path) -> str:
        """Return a POSIX-style sandbox-relative string for an absolute path."""

        rel = abs_path.resolve(strict=False).relative_to(self.root)
        return rel.as_posix() if str(rel) != "." else "."

    # ------------------------------------------------------------------ #
    # Milestone-1 operations
    # ------------------------------------------------------------------ #
    def read_file(self, rel_path: str, *, encoding: str = "utf-8") -> str:
        target = self.resolve(rel_path)
        if not target.exists():
            raise NotFoundError("file not found", data={"path": rel_path})
        if not target.is_file():
            raise InvalidParamsError("path is not a file", data={"path": rel_path})
        size = target.stat().st_size
        if size > self.max_read_bytes:
            raise PayloadTooLargeError(
                "file exceeds max_read_bytes",
                data={"path": rel_path, "size_bytes": size, "limit": self.max_read_bytes},
            )
        return target.read_text(encoding=encoding, errors="replace")

    def read_bytes(self, rel_path: str) -> bytes:
        target = self.resolve(rel_path)
        if not target.is_file():
            raise NotFoundError("file not found", data={"path": rel_path})
        return target.read_bytes()

    def write_file(self, rel_path: str, content: str, *, encoding: str = "utf-8", overwrite: bool = True) -> FileMetadata:
        target = self.resolve(rel_path)
        if target.exists() and not overwrite:
            raise InvalidParamsError("file exists and overwrite=False", data={"path": rel_path})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding=encoding)
        log.info("fs.write", path=self._to_rel(target), bytes=len(content))
        return self.get_file_metadata(self._to_rel(target))

    def list_directory(self, rel_path: str = ".", *, recursive: bool = False) -> list[FileMetadata]:
        target = self.resolve(rel_path)
        if not target.exists():
            raise NotFoundError("directory not found", data={"path": rel_path})
        if not target.is_dir():
            raise InvalidParamsError("path is not a directory", data={"path": rel_path})
        it = target.rglob("*") if recursive else target.iterdir()
        return [self._metadata_for(p) for p in sorted(it)]

    def file_exists(self, rel_path: str) -> bool:
        try:
            return self.resolve(rel_path).exists()
        except PathNotAllowedError:
            # Outside the sandbox is, from the client's perspective, "not there".
            return False

    def get_file_metadata(self, rel_path: str) -> FileMetadata:
        target = self.resolve(rel_path)
        if not target.exists():
            raise NotFoundError("path not found", data={"path": rel_path})
        return self._metadata_for(target)

    def search_files(self, pattern: str = "*", *, rel_path: str = ".", recursive: bool = True) -> list[str]:
        """Glob-style search for files matching ``pattern`` under ``rel_path``.

        Returns sandbox-relative paths. Uses ``fnmatch`` on the *name* so patterns like
        ``*.pdf`` behave intuitively regardless of depth.
        """

        base = self.resolve(rel_path)
        if not base.is_dir():
            raise InvalidParamsError("search root is not a directory", data={"path": rel_path})
        walker = base.rglob("*") if recursive else base.iterdir()
        matches = [self._to_rel(p) for p in sorted(walker) if p.is_file() and fnmatch.fnmatch(p.name, pattern)]
        return matches

    # ------------------------------------------------------------------ #
    # Resource discovery helpers
    # ------------------------------------------------------------------ #
    def list_resume_files(self) -> list[str]:
        """Return sandbox-relative paths of files that look like resumes/profiles.

        Files under runtime/generated directories (reports, vector store, …) are excluded
        so resource discovery reflects source documents only.
        """

        out: list[str] = []
        for p in sorted(self.root.rglob("*")):
            if not (p.is_file() and p.suffix.lower() in RESUME_EXTENSIONS):
                continue
            rel = self._to_rel(p)
            if set(Path(rel).parts) & RUNTIME_DIRS:
                continue
            out.append(rel)
        return out

    def snapshot(self, rel_path: str = ".") -> set[str]:
        """Return the current set of file paths under ``rel_path`` (for watching)."""

        base = self.resolve(rel_path)
        if not base.is_dir():
            return set()
        return {self._to_rel(p) for p in base.rglob("*") if p.is_file()}

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _metadata_for(self, p: Path) -> FileMetadata:
        st = p.stat()
        return FileMetadata(
            path=self._to_rel(p),
            name=p.name,
            size_bytes=st.st_size,
            is_dir=p.is_dir(),
            is_file=p.is_file(),
            modified_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            suffix=p.suffix.lower(),
        )
