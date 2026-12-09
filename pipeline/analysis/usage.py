"""Typed contract for the usage analysis (issue P10). Every function is a stub.

Definitions follow PRD 8.3/8.4 and must agree with `computeStats` in
`app/src/stats.ts` on `app/tests/fixtures/stats/` (the shared fixture).
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal, TypedDict

DAYS = 21
"""Length of the run, counted from the first edition date (not a rolling window)."""

GAP_CAP_MS = 2 * 60_000
"""A gap between consecutive events of one edition date counts at most 2 minutes."""

DotState = Literal["finished", "opened", "missed", "upcoming"]
Verdict = Literal["keep", "tune", "stop"]


class AnalysisError(Exception):
    """An export can't be trusted: a line that isn't a JSON object, a row missing
    `event_id`, `name` or `ts`, or one `event_id` seen with two different rows."""


class EventRecord(TypedDict):
    """One export line (app/tests/README.md, Events; `EventRecord` in app/src/events.ts)."""

    event_id: str
    install_id: str
    app_version: str
    edition_date: str | None
    device_time: str
    time_zone: str
    online: bool
    standalone: bool
    theme: str
    name: str
    ts: int
    fields: dict[str, Any]


class Dot(TypedDict):
    date: str
    state: DotState


class Stats(TypedDict):
    """Same keys and meaning as `Stats` in app/src/stats.ts, so a result compares
    equal to `expected.json`'s `stats` object."""

    first_edition_date: str | None
    opened_mornings: int
    finished_editions: int
    median_minutes: float | None
    dots: list[Dot]
    earliest_event_date: str | None
    last_export_date: str | None


class Report(TypedDict):
    """What the CLI prints as JSON."""

    files: list[str]
    events: int
    duplicates_dropped: int
    today: str
    stats: Stats
    minutes_per_edition: dict[str, float]
    drop_off: dict[str, int]
    run_complete: bool
    verdict: Verdict
    prediction_met: bool
    interventions: int | None


def load_events(paths: Sequence[Path]) -> list[EventRecord]:
    """Read every export file in order and return each event once, keyed by
    `event_id` (a repeat that is identical is dropped; one that differs raises
    AnalysisError). Blank lines are skipped. Sorted by `ts`, then `event_id`."""
    raise NotImplementedError("P10 build step")


def compute_stats(events: Iterable[EventRecord], today: str) -> Stats:
    """Port of `computeStats(events, today)`: pure, `today` is an IST date
    (YYYY-MM-DD). Mornings are keyed by each event's `edition_date`. Opened: a
    `card_shown` that date. Finished: an `end_card_shown` after it. Minutes: sum
    of gaps between consecutive events of that date, first `card_shown` to
    `end_card_shown`, each capped at GAP_CAP_MS; median of finished mornings,
    rounded to one decimal. Dates of `earliest_event_date` and
    `last_export_date` are the IST date of `ts`."""
    raise NotImplementedError("P10 build step")


def drop_off_points(events: Iterable[EventRecord]) -> dict[str, int]:
    """PRD 8.3: for each opened but unfinished edition date, the `position` of
    its last `card_shown` (by `ts`)."""
    raise NotImplementedError("P10 build step")


def verdict(stats: Stats) -> Verdict:
    """PRD 8.4. stop: fewer than 10 opened mornings. keep: at least 15 opened,
    finished on at least 70% of those, and a median of 10 minutes or less.
    tune: anything else (including no finished morning with 10 or more opened)."""
    raise NotImplementedError("P10 build step")


def count_interventions(path: Path, since: date | None = None, until: date | None = None) -> int:
    """PRD 8.4 agent capability: table rows in interventions.md (repo root)
    whose Stage cell is marked counted (`counted: N`), not `not counted`.
    `since`/`until` bound the Date cell, inclusive (Gate A to install)."""
    raise NotImplementedError("P10 build step")


def build_report(
    paths: Sequence[Path],
    today: str,
    interventions: Path | None = None,
    since: date | None = None,
    until: date | None = None,
) -> Report:
    """Everything above in one object. `run_complete` is true once `today` is
    on or after the 21st dot; `prediction_met` is finished_editions >= 18.
    `interventions` is None when no file is given."""
    raise NotImplementedError("P10 build step")
