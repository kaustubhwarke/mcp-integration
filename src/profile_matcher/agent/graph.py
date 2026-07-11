"""LangGraph state-machine definition for the matching agent.

The graph encodes the workflow as an explicit state machine (rather than an opaque
ReAct loop) so its behaviour is inspectable, testable, and matches the workflow diagram
in ``docs/diagrams/workflow.md`` node-for-node:

    START → load_job → discover → ingest → retrieve → rank → report → END
                 │          │         │         │
                 └──────────┴─────────┴─────────┴────────────→ finalize → END
                       (on failure / no candidates)

Conditional edges short-circuit to ``finalize`` whenever a node marks the run failed or
finds no candidates, guaranteeing a report is always produced.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from ..logging_config import get_logger
from .nodes import MatchingNodes, route_after
from .state import MatchingState

log = get_logger("agent.graph")


def build_matching_graph(nodes: MatchingNodes, checkpointer: Any | None = None) -> Any:
    """Wire nodes and edges into a compiled LangGraph app.

    Args:
        nodes: the :class:`MatchingNodes` bundle (dependencies already injected).
        checkpointer: a LangGraph checkpointer for durable state. If ``None`` an
            in-memory saver is used so the graph still compiles and runs.

    Returns:
        A compiled graph exposing ``ainvoke`` / ``astream``.
    """

    if checkpointer is None:
        from langgraph.checkpoint.memory import MemorySaver

        checkpointer = MemorySaver()

    builder = StateGraph(MatchingState)

    builder.add_node("load_job", nodes.load_job)
    builder.add_node("discover", nodes.discover)
    builder.add_node("ingest", nodes.ingest)
    builder.add_node("retrieve", nodes.retrieve)
    builder.add_node("rank", nodes.rank)
    builder.add_node("report", nodes.report)
    builder.add_node("finalize", nodes.finalize)

    builder.add_edge(START, "load_job")

    # Each step can bail out to `finalize` on failure / no-candidates.
    _branch(builder, "load_job", "discover")
    _branch(builder, "discover", "ingest")
    _branch(builder, "ingest", "retrieve")
    _branch(builder, "retrieve", "rank")

    # rank degrades gracefully (never routes to finalize), then always reports.
    builder.add_edge("rank", "report")
    builder.add_edge("report", END)
    builder.add_edge("finalize", END)

    app = builder.compile(checkpointer=checkpointer)
    log.info("graph.compiled", checkpointer=type(checkpointer).__name__)
    return app


def _branch(builder: StateGraph, node: str, ok_next: str) -> None:
    """Add a conditional edge that goes to ``ok_next`` or diverts to ``finalize``."""

    builder.add_conditional_edges(
        node,
        lambda state, _n=ok_next: route_after(state, _n),
        {ok_next: ok_next, "finalize": "finalize"},
    )
