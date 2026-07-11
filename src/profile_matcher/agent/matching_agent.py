"""matching_agent — Part B orchestration + CLI entry point.

Assembles the dependency graph (MCP client gateway → RAG pipeline → reasoner), wires
them into the LangGraph state machine with a durable SQLite checkpointer, and runs a
match. This is the module behind the repo-root ``matching_agent.py`` deliverable.

Run:
    python matching_agent.py --job jobs/backend_engineer.md --resumes-dir resumes --top-n 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from ..config import Settings, get_settings
from ..logging_config import configure_logging, get_logger
from ..observability import METRICS
from ..rag.pipeline import RagPipeline
from .gateway import ToolGateway, get_gateway
from .graph import build_matching_graph
from .llm import get_reasoner
from .nodes import MatchingNodes

log = get_logger("agent.matching_agent")


@asynccontextmanager
async def _checkpointer(settings: Settings) -> AsyncIterator[Any]:
    """Yield a durable checkpointer, falling back to in-memory if sqlite is unavailable."""

    if settings.checkpoint.backend == "sqlite":
        try:
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver  # type: ignore

            settings.checkpoint.path.parent.mkdir(parents=True, exist_ok=True)
            async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoint.path)) as saver:
                log.info("checkpointer.sqlite", path=str(settings.checkpoint.path))
                yield saver
                return
        except Exception as exc:  # noqa: BLE001
            log.warning("checkpointer.sqlite_unavailable", error=str(exc), fallback="memory")

    from langgraph.checkpoint.memory import MemorySaver

    yield MemorySaver()


async def run_matching(
    *,
    job_path: str,
    resumes_dir: str = "resumes",
    top_n: int = 5,
    report_path: str | None = None,
    run_id: str | None = None,
    gateway_mode: str = "mcp",
    settings: Settings | None = None,
    gateway: ToolGateway | None = None,
    pipeline: RagPipeline | None = None,
) -> dict[str, Any]:
    """Execute one end-to-end matching run and return the final state.

    Dependencies can be injected (used by tests); otherwise they are built from config.
    The RAG store is reset per run so a run reflects exactly the resumes it ingested.
    """

    settings = settings or get_settings()
    run_id = run_id or f"run-{Path(job_path).stem}"
    report_path = report_path or f"reports/{run_id}.md"

    gateway = gateway or get_gateway(gateway_mode, settings=settings)
    pipeline = pipeline or RagPipeline(settings=settings)
    reasoner = get_reasoner(settings.llm)

    # Fresh index per run keeps results attributable to this run's corpus.
    try:
        pipeline.reset()
    except Exception as exc:  # noqa: BLE001
        log.warning("pipeline.reset_failed", error=str(exc))

    nodes = MatchingNodes(gateway=gateway, pipeline=pipeline, reasoner=reasoner)

    await gateway.connect()
    try:
        async with _checkpointer(settings) as saver:
            app = build_matching_graph(nodes, checkpointer=saver)
            initial: dict[str, Any] = {
                "run_id": run_id,
                "job_path": job_path,
                "resumes_dir": resumes_dir,
                "top_n": top_n,
                "report_path": report_path,
                "errors": [],
                "stats": {},
            }
            config = {"configurable": {"thread_id": run_id}}
            with METRICS.timer("agent.run"):
                final = await app.ainvoke(initial, config=config)
            log.info(
                "agent.run.done",
                run_id=run_id,
                status=final.get("status"),
                shortlisted=len(final.get("shortlist", [])),
                errors=len(final.get("errors", [])),
            )
            return final
    finally:
        await gateway.aclose()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run the MCP-backed RAG resume-matching agent.")
    p.add_argument("--job", required=True, help="sandbox-relative path to the job description")
    p.add_argument("--resumes-dir", default="resumes", help="sandbox-relative resumes directory")
    p.add_argument("--top-n", type=int, default=5, help="number of candidates to shortlist")
    p.add_argument("--report", default=None, help="sandbox-relative output report path")
    p.add_argument("--run-id", default=None, help="explicit run id (also the checkpoint thread id)")
    p.add_argument(
        "--gateway",
        default="mcp",
        choices=["mcp", "in_process"],
        help="'mcp' launches the Part A server as a subprocess client; 'in_process' for offline dev",
    )
    p.add_argument("--json", action="store_true", help="print the final state as JSON instead of the report")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""

    args = _parse_args(argv if argv is not None else sys.argv[1:])
    # Reports contain Unicode (em-dashes); force UTF-8 stdout so printing is safe on
    # legacy Windows consoles (cp1252) instead of raising UnicodeEncodeError.
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
    settings = get_settings()
    configure_logging(level=settings.obs.log_level, fmt=settings.obs.log_format, stream=sys.stderr)

    final = asyncio.run(
        run_matching(
            job_path=args.job,
            resumes_dir=args.resumes_dir,
            top_n=args.top_n,
            report_path=args.report,
            run_id=args.run_id,
            gateway_mode=args.gateway,
            settings=settings,
        )
    )

    if args.json:
        print(json.dumps({k: v for k, v in final.items() if k != "report"}, indent=2, default=str))
    else:
        print(final.get("report", "(no report produced)"))

    return 0 if final.get("status") == "completed" else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
