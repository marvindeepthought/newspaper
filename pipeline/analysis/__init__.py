"""Usage analysis (issue P10; TDD section 5; PRD sections 8.3 and 8.4).

Reads one or more app export files (JSON Lines, one event per line), counts each
event once by `event_id`, and computes the stats screen's numbers with the same
definitions as `app/src/stats.ts`, plus the 21-day verdict. Contract only: see
README.md. Behaviour arrives in P10's build step.
"""
from __future__ import annotations

from pipeline.analysis.usage import (
    DAYS,
    GAP_CAP_MS,
    AnalysisError,
    Dot,
    DotState,
    EventRecord,
    Report,
    Stats,
    Verdict,
    build_report,
    compute_stats,
    count_interventions,
    drop_off_points,
    load_events,
    verdict,
)

__all__ = [
    "DAYS",
    "GAP_CAP_MS",
    "AnalysisError",
    "Dot",
    "DotState",
    "EventRecord",
    "Report",
    "Stats",
    "Verdict",
    "build_report",
    "compute_stats",
    "count_interventions",
    "drop_off_points",
    "load_events",
    "verdict",
]
