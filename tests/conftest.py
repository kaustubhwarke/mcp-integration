"""Shared pytest fixtures.

Every test runs against a fresh temporary sandbox and a fully offline configuration
(hash embedder + disk vector store + stub reasoner + in-memory checkpointer), so the
suite needs no API keys, no model downloads, and no network. Integration tests that
exercise the real MCP subprocess are marked ``integration``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure src/ layout is importable without an editable install.
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from profile_matcher.config import get_settings, reset_settings  # noqa: E402

SAMPLE_JOB = """# Senior Backend Engineer

We need a backend engineer strong in Python, Go, PostgreSQL, Kafka, and AWS to build
distributed, event-driven payment services with observability and idempotency.
"""

SAMPLE_ALICE = """# Alice — Senior Backend Engineer
7 years of Python and Go building distributed payment and ledger systems on AWS EKS,
Kafka reconciliation pipelines, PostgreSQL schema design, gRPC APIs, Terraform,
idempotency, and observability.
"""

SAMPLE_BOB = """# Bob — Frontend Engineer
6 years of React, TypeScript, CSS, Redux, GraphQL, accessibility and design systems.
"""

SAMPLE_CAROL = {
    "name": "Carol",
    "title": "Platform Engineer",
    "skills": ["Python", "Go", "Kafka", "PostgreSQL", "AWS", "Terraform", "observability"],
    "experience": [{"company": "StreamScale", "highlights": ["Kafka pipelines", "PostgreSQL analytics", "AWS EKS"]}],
}


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a temporary sandbox with sample job + resumes and offline config."""

    import json

    root = tmp_path / "data"
    (root / "jobs").mkdir(parents=True)
    (root / "resumes").mkdir(parents=True)
    (root / "jobs" / "job.md").write_text(SAMPLE_JOB, encoding="utf-8")
    (root / "resumes" / "alice.md").write_text(SAMPLE_ALICE, encoding="utf-8")
    (root / "resumes" / "bob.md").write_text(SAMPLE_BOB, encoding="utf-8")
    (root / "resumes" / "carol.json").write_text(json.dumps(SAMPLE_CAROL), encoding="utf-8")

    monkeypatch.setenv("PM_MCP__SANDBOX_ROOT", str(root))
    monkeypatch.setenv("PM_EMBEDDING__PROVIDER", "hash")
    monkeypatch.setenv("PM_VECTOR_STORE__PROVIDER", "disk")
    monkeypatch.setenv("PM_VECTOR_STORE__PERSIST_DIR", str(tmp_path / "vs"))
    monkeypatch.setenv("PM_LLM__FORCE_STUB", "true")
    monkeypatch.setenv("PM_CHECKPOINT__BACKEND", "memory")
    monkeypatch.setenv("PM_OBS__LOG_LEVEL", "WARNING")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    reset_settings()
    yield root
    reset_settings()


@pytest.fixture()
def settings(sandbox: Path):
    return get_settings()
