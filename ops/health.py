"""The weekly Health section (issue O9). Pure: no network, no files but the config.
Contract: ops/README.md, "Weekly Health section (issue O9)"."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

Status = Literal["ok", "recovered", "action", "unknown"]
Config = dict[str, Any]


@dataclass(frozen=True)
class Day:
    """One IST day, from the data branch and the daily run that first published it."""

    day: date
    stories: int | None = None  # in the day's latest edition; None: no edition
    event: str | None = None  # that run's trigger: "workflow_dispatch" or "schedule"
    started: datetime | None = None  # when that run was created
    live_at: datetime | None = None  # when it finished, deploy included
    selected: int = 0  # stories selected, promoted reserves that were tried included
    thin: int = 0  # of those, dropped for a thin source
    summary_failed: int = 0  # of those, dropped because the summary failed
    usd: float = 0.0
    feeds_seen: frozenset[str] = frozenset()  # feeds with any row in the run log
    feeds_new: frozenset[str] = frozenset()  # feeds with a row inside the news window


@dataclass(frozen=True)
class Run:
    """One finished workflow run on main."""

    workflow: str
    created: datetime
    conclusion: str
    url: str


@dataclass(frozen=True)
class Facts:
    """What the checks look at. None: it couldn't be read. `days` holds the 7 days before `today`, oldest first."""

    today: date
    days: tuple[Day, ...] | None = None
    month_usd: float | None = None  # model cost from the 1st of today's month to yesterday
    feeds: tuple[str, ...] | None = None  # configured feed ids
    runs: tuple[Run, ...] | None = None
    morning_starts: tuple[datetime, ...] | None = None  # creation times of every dispatched `morning` run
    digest_starts: tuple[datetime, ...] | None = None  # the same for `digest`
    workflows: Mapping[str, str] | None = None  # workflow name to GitHub's state
    flaky: Mapping[str, int] | None = None  # test name to how often it failed, then passed on one commit


@dataclass(frozen=True)
class Result:
    id: str
    title: str
    status: Status
    text: str
    action: str = ""


def load_config(path: Path) -> Config:
    raise NotImplementedError("O9")


def checks(facts: Facts, config: Config) -> list[Result]:
    raise NotImplementedError("O9")


def section(results: list[Result], today: date) -> str:
    raise NotImplementedError("O9")
