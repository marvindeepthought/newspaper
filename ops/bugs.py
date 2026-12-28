"""The weekly bug stream (issue O10). Pure: no network, no files.
Contract: ops/README.md, "Bug stream (issue O10)"."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class Case:
    """One time a failure was seen."""

    signature: str
    at: datetime
    url: str


@dataclass(frozen=True)
class Bug:
    """One bug issue, open or closed."""

    number: int
    id: str | None  # "B3", from the title
    title: str
    url: str
    open: bool
    created: datetime
    closed: datetime | None = None
    key: str | None = None  # from the marker, only on issues the job wrote


@dataclass(frozen=True)
class Merged:
    """One pull request merged into main."""

    number: int
    title: str
    url: str
    at: datetime


@dataclass(frozen=True)
class New:
    signature: str
    count: int  # cases in the week


@dataclass(frozen=True)
class Regression:
    signature: str
    before: int
    after: int
    merge: Merged


@dataclass(frozen=True)
class Findings:
    to_file: tuple[New, ...] = ()
    held: tuple[New, ...] = ()
    regressions: tuple[Regression, ...] = ()
    back: tuple[Bug, ...] = ()
    open_count: int = 0
    oldest_days: int | None = None
    decide: tuple[tuple[Bug, int], ...] = ()  # the bug and its age in days


def signature(step: str, message: str) -> str:
    raise NotImplementedError("O10")


def key(signature: str) -> str:
    raise NotImplementedError("O10")


def find(
    cases: Sequence[Case], bugs: Sequence[Bug], merges: Sequence[Merged], today: date, config: Mapping[str, Any]
) -> Findings:
    """`config` is the whole of config/health.toml. "Filed today" is read from the bugs' `created` and `key`."""
    raise NotImplementedError("O10")


def next_number(bugs: Sequence[Bug]) -> int:
    raise NotImplementedError("O10")


def draft(number: int, signature: str, cases: Sequence[Case], merges: Sequence[Merged]) -> tuple[str, str]:
    """(title, body). `cases` may hold other signatures too; only this one's are used."""
    raise NotImplementedError("O10")


def section(findings: Findings, filed: Sequence[tuple[Bug, int]], unread: Sequence[str], today: date) -> str:
    """`filed`: the bugs this job opened today, each with its number of cases in the week."""
    raise NotImplementedError("O10")
