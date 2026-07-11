"""Structured logging via structlog.

Every component logs through :func:`get_logger`, producing machine-parseable JSON in
production and human-readable console output in development. Consistent structured
logs are the backbone of the observability improvements called for in prior feedback:
LLM/tool failures and retries are logged with stable keys (``event``, ``tool``,
``attempt``, ``error_kind``, ``request_id``) so they can be aggregated and alerted on.

IMPORTANT (Part A): when the MCP server runs over the ``stdio`` transport, stdout is
the JSON-RPC channel. Logs therefore go to **stderr** to avoid corrupting the protocol
stream — a classic MCP footgun.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

_CONFIGURED = False


def configure_logging(
    *,
    level: str = "INFO",
    fmt: str = "console",
    stream: Any = None,
) -> None:
    """Idempotently configure structlog + stdlib logging.

    Args:
        level: DEBUG | INFO | WARNING | ERROR.
        fmt: ``json`` for production, ``console`` for local development.
        stream: output stream; defaults to ``sys.stderr`` (protocol-safe for stdio MCP).
    """

    global _CONFIGURED
    if _CONFIGURED:
        return

    stream = stream or sys.stderr
    log_level = getattr(logging, level.upper(), logging.INFO)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    renderer: Any
    if fmt == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=stream.isatty() if hasattr(stream, "isatty") else False)

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.PrintLoggerFactory(file=stream),
        cache_logger_on_first_use=True,
    )

    # Route stdlib logging (used by dependencies) through the same stream/level.
    logging.basicConfig(stream=stream, level=log_level, format="%(message)s")
    _CONFIGURED = True


def get_logger(name: str | None = None, **initial_values: Any) -> structlog.stdlib.BoundLogger:
    """Return a bound structlog logger, pre-populated with ``initial_values``."""

    if not _CONFIGURED:
        # Safe default so importing a module in isolation never crashes on logging.
        configure_logging()
    logger = structlog.get_logger(name) if name else structlog.get_logger()
    return logger.bind(**initial_values) if initial_values else logger


def reset_logging_for_tests() -> None:
    """Reset the one-time guard so tests can reconfigure."""

    global _CONFIGURED
    _CONFIGURED = False
