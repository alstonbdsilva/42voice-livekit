"""Where each turn's response time goes, aggregated over one agent's calls.

Pure function over the latency breakdown events saved in ``workflow_runs.logs``
(see ``build_latency_breakdown_event``). The route owns auth and the query.
"""

import math
from typing import Any, Iterable

from api.services.pipecat.realtime_feedback_events import LATENCY_BREAKDOWN_EVENT


def _stat(values: list[float]) -> dict[str, Any]:
    """Nearest-rank p50/p95 in milliseconds."""
    ordered = sorted(values)

    def percentile(p: float) -> int:
        return round(ordered[math.ceil(p * len(ordered)) - 1] * 1000)

    return {
        "count": len(ordered),
        "p50_ms": percentile(0.5) if ordered else None,
        "p95_ms": percentile(0.95) if ordered else None,
    }


def _summarize(turns: list[dict[str, Any]]) -> dict[str, Any]:
    stages: dict[str, list[float]] = {}
    for turn in turns:
        # A stage can occur twice in one turn (two LLM requests around a tool
        # call); the caller waited for the sum.
        per_turn: dict[str, float] = {}
        for stage in turn["stages"]:
            per_turn[stage["key"]] = per_turn.get(stage["key"], 0) + stage["seconds"]
        for key, seconds in per_turn.items():
            stages.setdefault(key, []).append(seconds)

    rows = [{"key": key, **_stat(values)} for key, values in stages.items()]
    return {
        "total": _stat([t["total_seconds"] for t in turns]),
        "turn_end": _stat(
            [t["turn_end_seconds"] for t in turns if t["turn_end_seconds"] is not None]
        ),
        "stages": sorted(rows, key=lambda r: -r["p50_ms"]),
    }


def build_latency_summary(runs: Iterable[list[dict] | None]) -> dict[str, Any]:
    """Summarize the feedback events of several runs, one list per run.

    Turns that called a tool need a second LLM request, so they are reported
    apart from normal turns.
    """
    normal: list[dict[str, Any]] = []
    with_tools: list[dict[str, Any]] = []
    calls = 0
    for events in runs:
        turns = [
            e["payload"] for e in events or [] if e.get("type") == LATENCY_BREAKDOWN_EVENT
        ]
        calls += bool(turns)
        for turn in turns:
            (with_tools if turn["used_tools"] else normal).append(turn)
    return {
        "calls": calls,
        "turns": _summarize(normal),
        "tool_turns": _summarize(with_tools),
    }
