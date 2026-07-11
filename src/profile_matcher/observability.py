"""Observability primitives: tracing spans, in-process metrics, and retry policy.

This module operationalises the "better observability for LLM/tool failures and
retries" feedback:

* :func:`traced` / :func:`span` — OpenTelemetry spans when tracing is enabled, and a
  zero-cost no-op otherwise (so tracing is never a hard dependency at runtime).
* :class:`Metrics` — a tiny thread-safe counter/timer registry the agent uses to
  record tool calls, retries, cache hits, and failures. Deliberately dependency-free
  so it works in every environment; exportable to any real backend later.
* :func:`retryable` — a Tenacity-based decorator with exponential backoff + jitter,
  scoped to *retryable* errors only (network/upstream), logging every attempt.
"""

from __future__ import annotations

import functools
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Callable, Iterator, TypeVar

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from .errors import UpstreamProviderError
from .logging_config import get_logger

F = TypeVar("F", bound=Callable[..., Any])
log = get_logger("observability")

# --------------------------------------------------------------------------- #
# Tracing (optional OpenTelemetry)
# --------------------------------------------------------------------------- #

try:  # pragma: no cover - exercised only when otel installed
    from opentelemetry import trace as _otel_trace

    _tracer = _otel_trace.get_tracer("profile-matcher")
    _OTEL = True
except Exception:  # noqa: BLE001 - otel is optional
    _tracer = None
    _OTEL = False


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[None]:
    """Start a tracing span if OpenTelemetry is available, else a no-op.

    Always logs span start/stop at debug so a trace is reconstructable from logs even
    without an OTLP collector.
    """

    start = time.perf_counter()
    log.debug("span.start", span=name, **attributes)
    if _OTEL and _tracer is not None:
        with _tracer.start_as_current_span(name) as otel_span:  # pragma: no cover
            for key, value in attributes.items():
                otel_span.set_attribute(key, value)
            try:
                yield
            finally:
                log.debug("span.end", span=name, duration_ms=round((time.perf_counter() - start) * 1000, 2))
    else:
        try:
            yield
        finally:
            log.debug("span.end", span=name, duration_ms=round((time.perf_counter() - start) * 1000, 2))


def traced(name: str | None = None) -> Callable[[F], F]:
    """Decorator that wraps a function body in a :func:`span`."""

    def decorator(func: F) -> F:
        span_name = name or f"{func.__module__}.{func.__qualname__}"

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with span(span_name):
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #


class Metrics:
    """Minimal thread-safe metrics registry (counters + timers).

    Not a replacement for Prometheus — it is a dependency-free seam that records the
    signals that matter for this system (tool calls, retries, failures, latencies) and
    can be dumped to logs or scraped in tests. Swap the sink for a real exporter without
    touching call sites.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, float] = defaultdict(float)
        self._timers_ms: dict[str, list[float]] = defaultdict(list)

    def incr(self, name: str, value: float = 1.0, **labels: Any) -> None:
        key = _labelled(name, labels)
        with self._lock:
            self._counters[key] += value

    def observe_ms(self, name: str, ms: float, **labels: Any) -> None:
        key = _labelled(name, labels)
        with self._lock:
            self._timers_ms[key].append(ms)

    @contextmanager
    def timer(self, name: str, **labels: Any) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self.observe_ms(name, (time.perf_counter() - start) * 1000, **labels)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            timers = {
                k: {
                    "count": len(v),
                    "p50_ms": _percentile(v, 50),
                    "p95_ms": _percentile(v, 95),
                    "max_ms": max(v) if v else 0.0,
                }
                for k, v in self._timers_ms.items()
            }
            return {"counters": dict(self._counters), "timers": timers}

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._timers_ms.clear()


def _labelled(name: str, labels: dict[str, Any]) -> str:
    if not labels:
        return name
    tags = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
    return f"{name}{{{tags}}}"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


# Process-wide metrics registry.
METRICS = Metrics()


# --------------------------------------------------------------------------- #
# Retry policy
# --------------------------------------------------------------------------- #


def retryable(
    *,
    attempts: int = 3,
    initial_s: float = 0.5,
    max_s: float = 8.0,
    exc_types: tuple[type[Exception], ...] = (UpstreamProviderError,),
) -> Callable[[F], F]:
    """Return a Tenacity retry decorator scoped to *retryable* exceptions.

    Only network/upstream failures are retried; deterministic client errors (bad
    params, path-not-allowed, not-found) are never retried — retrying them wastes time
    and hides bugs. Each attempt is logged with backoff timing.
    """

    import logging as _stdlib_logging

    def decorator(func: F) -> F:
        wrapped = retry(
            reraise=True,
            stop=stop_after_attempt(attempts),
            wait=wait_exponential_jitter(initial=initial_s, max=max_s),
            retry=retry_if_exception_type(exc_types),
            before_sleep=before_sleep_log(_stdlib_logging.getLogger("profile-matcher.retry"), _stdlib_logging.WARNING),
        )(func)

        @functools.wraps(func)
        def counting(*args: Any, **kwargs: Any) -> Any:
            try:
                return wrapped(*args, **kwargs)
            except exc_types:
                METRICS.incr("retry.exhausted", func=func.__name__)
                raise

        return counting  # type: ignore[return-value]

    return decorator
