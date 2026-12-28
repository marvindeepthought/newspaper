"""Reads failures, files draft bug issues and writes the digest's Bugs section (issue O10).
Contract: ops/README.md, "Bug stream (issue O10)"."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from ops.bugs import Bug, Case, Merged


def summary_cases(data: Path, today: date, days: int) -> list[Case]:
    """Failed summaries in the run logs of the `days` IST days before `today`."""
    raise NotImplementedError("O10")


def run_cases(today: date, days: int) -> list[Case]:
    """Failed runs on main."""
    raise NotImplementedError("O10")


def flaky_cases(today: date, days: int) -> list[Case]:
    raise NotImplementedError("O10")


def known_bugs() -> list[Bug]:
    raise NotImplementedError("O10")


def merges(today: date, days: int) -> list[Merged]:
    raise NotImplementedError("O10")


def run(now: datetime, data: Path) -> str:
    """Files the new bugs and returns the section."""
    raise NotImplementedError("O10")
