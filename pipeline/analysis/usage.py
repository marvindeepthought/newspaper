"""Usage analysis (issue P10): load app exports, compute the stats and the verdict.

Definitions follow PRD 8.3/8.4 and must agree with `computeStats` in
`app/src/stats.ts` on `app/tests/fixtures/stats/` (the shared fixture).
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

DAYS = 21
"""Length of the run, counted from the first edition date (not a rolling window)."""

GAP_CAP_MS = 2 * 60_000
"""A gap between consecutive events of one edition date counts at most 2 minutes."""

IST = timezone(timedelta(hours=5, minutes=30))
"""Asia/Kolkata has no daylight saving, so a fixed offset matches the app's istDate."""

REQUIRED_KEYS = ("event_id", "name", "ts")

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


def _read_export(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AnalysisError(f"{path}:{number}: not JSON ({exc.msg})") from exc
        if not isinstance(row, dict):
            raise AnalysisError(f"{path}:{number}: not a JSON object")
        missing = [key for key in REQUIRED_KEYS if key not in row]
        if missing:
            raise AnalysisError(f"{path}:{number}: missing {', '.join(missing)}")
        ts = row["ts"]
        if not isinstance(row["event_id"], str) or not isinstance(ts, int) or isinstance(ts, bool):
            raise AnalysisError(f"{path}:{number}: event_id must be a string and ts an integer")
        rows.append(row)
    return rows


def _load(paths: Sequence[Path]) -> tuple[list[EventRecord], int]:
    by_id: dict[str, dict[str, Any]] = {}
    duplicates = 0
    for path in paths:
        for row in _read_export(path):
            seen = by_id.get(row["event_id"])
            if seen is None:
                by_id[row["event_id"]] = row
            elif seen == row:
                duplicates += 1
            else:
                raise AnalysisError(f"{path}: event_id {row['event_id']} seen with two different rows")
    events = sorted(by_id.values(), key=lambda e: (e["ts"], e["event_id"]))
    return cast(list[EventRecord], events), duplicates


def load_events(paths: Sequence[Path]) -> list[EventRecord]:
    """Read every export file in order and return each event once, keyed by
    `event_id` (a repeat that is identical is dropped; one that differs raises
    AnalysisError). Blank lines are skipped. Sorted by `ts`, then `event_id`."""
    return _load(paths)[0]


def _by_edition(events: Iterable[EventRecord]) -> dict[str, list[EventRecord]]:
    """Events with an edition date, grouped by it, each list in (ts, event_id) order."""
    grouped: dict[str, list[EventRecord]] = {}
    for e in sorted(events, key=lambda e: (e["ts"], e["event_id"])):
        if e.get("edition_date"):
            grouped.setdefault(cast(str, e["edition_date"]), []).append(e)
    return grouped


def _first_card(events: list[EventRecord]) -> int | None:
    return next((i for i, e in enumerate(events) if e["name"] == "card_shown"), None)


def _minutes(events: list[EventRecord], start: int) -> float | None:
    """Capped minutes from the first card_shown (index `start`) to the next
    end_card_shown, or None when the morning wasn't finished."""
    end = next((i for i in range(start + 1, len(events)) if events[i]["name"] == "end_card_shown"), None)
    if end is None:
        return None
    ms = sum(min(events[i]["ts"] - events[i - 1]["ts"], GAP_CAP_MS) for i in range(start + 1, end + 1))
    return ms / 60_000


def _minutes_per_edition(events: Iterable[EventRecord]) -> tuple[set[str], dict[str, float]]:
    """(opened edition dates, finished edition date -> unrounded minutes)."""
    opened: set[str] = set()
    finished: dict[str, float] = {}
    for edition, rows in _by_edition(events).items():
        start = _first_card(rows)
        if start is None:
            continue
        opened.add(edition)
        minutes = _minutes(rows, start)
        if minutes is not None:
            finished[edition] = minutes
    return opened, finished


def _ist_date(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, tz=IST).date().isoformat()


def _median(values: list[float]) -> float:
    v = sorted(values)
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2


def compute_stats(events: Iterable[EventRecord], today: str) -> Stats:
    """Port of `computeStats(events, today)`: pure, `today` is an IST date
    (YYYY-MM-DD). Mornings are keyed by each event's `edition_date`. Opened: a
    `card_shown` that date. Finished: an `end_card_shown` after it. Minutes: sum
    of gaps between consecutive events of that date, first `card_shown` to
    `end_card_shown`, each capped at GAP_CAP_MS; median of finished mornings,
    rounded to one decimal. Dates of `earliest_event_date` and
    `last_export_date` are the IST date of `ts`."""
    ordered = sorted(events, key=lambda e: (e["ts"], e["event_id"]))
    opened, finished = _minutes_per_edition(ordered)
    first = min(opened) if opened else None
    dots: list[Dot] = []
    if first is not None:
        start = date.fromisoformat(first)
        for i in range(DAYS):
            day = (start + timedelta(days=i)).isoformat()
            state: DotState = "upcoming" if day > today else "finished" if day in finished else "missed"
            if state == "missed" and day in opened:
                state = "opened"
            dots.append(Dot(date=day, state=state))
    exports = [e for e in ordered if e["name"] == "export"]
    minutes = list(finished.values())
    return Stats(
        first_edition_date=first,
        opened_mornings=len(opened),
        finished_editions=len(finished),
        # Math.round in the app rounds halves up; Python's round() would not.
        median_minutes=math.floor(_median(minutes) * 10 + 0.5) / 10 if minutes else None,
        dots=dots,
        earliest_event_date=_ist_date(ordered[0]["ts"]) if ordered else None,
        last_export_date=_ist_date(exports[-1]["ts"]) if exports else None,
    )


def drop_off_points(events: Iterable[EventRecord]) -> dict[str, int]:
    """PRD 8.3: for each opened but unfinished edition date, the `position` of
    its last `card_shown` (by `ts`)."""
    points: dict[str, int] = {}
    for edition, rows in sorted(_by_edition(events).items()):
        start = _first_card(rows)
        if start is None or _minutes(rows, start) is not None:
            continue
        last = [e for e in rows if e["name"] == "card_shown"][-1]
        points[edition] = int(last["fields"]["position"])
    return points


def verdict(stats: Stats) -> Verdict:
    """PRD 8.4. stop: fewer than 10 opened mornings. keep: at least 15 opened,
    finished on at least 70% of those, and a median of 10 minutes or less.
    tune: anything else (including no finished morning with 10 or more opened)."""
    opened = stats["opened_mornings"]
    if opened < 10:
        return "stop"
    median = stats["median_minutes"]
    if opened >= 15 and stats["finished_editions"] >= 0.7 * opened and median is not None and median <= 10:
        return "keep"
    return "tune"


_COUNTED = re.compile(r"(?<!not )counted:\s*\d+")


def count_interventions(path: Path, since: date | None = None, until: date | None = None) -> int:
    """PRD 8.4 agent capability: table rows in interventions.md (repo root)
    whose Stage cell is marked counted (`counted: N`), not `not counted`.
    `since`/`until` bound the Date cell, inclusive (Gate A to install)."""
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        try:
            day = date.fromisoformat(cells[0])
        except ValueError:
            continue  # header or separator row
        if since is not None and day < since or until is not None and day > until:
            continue
        if _COUNTED.search(cells[-1]):
            count += 1
    return count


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
    events, duplicates = _load(paths)
    stats = compute_stats(events, today)
    return Report(
        files=[str(p) for p in paths],
        events=len(events),
        duplicates_dropped=duplicates,
        today=today,
        stats=stats,
        minutes_per_edition=dict(sorted(_minutes_per_edition(events)[1].items())),
        drop_off=drop_off_points(events),
        run_complete=bool(stats["dots"]) and today >= stats["dots"][-1]["date"],
        verdict=verdict(stats),
        prediction_met=stats["finished_editions"] >= 18,
        interventions=None if interventions is None else count_interventions(interventions, since, until),
    )


def ist_today() -> str:
    """Today's IST date, for the CLI's default `--today`."""
    return datetime.now(tz=IST).date().isoformat()
