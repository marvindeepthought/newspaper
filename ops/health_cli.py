"""Reads the facts for the weekly Health section (issue O9) and checks that it was posted.
Contract: ops/README.md, "Weekly Health section (issue O9)"."""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

from ops.health import Day, Facts

CONFIG = Path("config/health.toml")
SOURCES = Path("config/sources.yaml")


def day_from_disk(data: Path, day: date) -> Day:
    """The Day's fields that the data branch holds; event, started and live_at stay None."""
    raise NotImplementedError("O9")


def month_usd(data: Path, today: date) -> float:
    """Every run's model cost from the 1st of today's month to yesterday."""
    raise NotImplementedError("O9")


def failed_tests(log: str) -> list[str]:
    """Names of the failed tests in one CI job log (pytest, Vitest and Playwright), each once, in order."""
    raise NotImplementedError("O9")


def gather(now: datetime, data: Path) -> Facts:
    """Every fact, each read on its own: one that fails is None."""
    raise NotImplementedError("O9")


def report(now: datetime, data: Path) -> str:
    """The section for `now`'s IST date; never raises."""
    raise NotImplementedError("O9")


def posted(now: datetime) -> int:
    """Prints whether yesterday's report was posted; the exit code."""
    raise NotImplementedError("O9")


def main(argv: list[str]) -> int:
    raise NotImplementedError("O9")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
