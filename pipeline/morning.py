"""The 06:57 IST morning check (issue O8). Contract: pipeline/README.md, "Morning check (issue O8)".

Is today's edition live, and does the data branch still hold every past day? Unlike the watchdog,
it judges the edition at any clock time, because the Worker starts it just before 07:00 IST.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from pipeline.fetch import IST
from pipeline.watchdog import _aware_time, _site, edition_live, edition_url, run_started

FIRST_EDITION = date(2026, 12, 19)
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def read_gaps(path: Path) -> frozenset[date]:
    """The accepted missing dates. Raises `ValueError` on any line that isn't a date or a comment."""
    gaps: set[date] = set()
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        if not _ISO_DAY.fullmatch(text):
            raise ValueError(f"{path}:{number}: not a YYYY-MM-DD date: {text!r}")
        gaps.add(date.fromisoformat(text))
    return frozenset(gaps)


def has_edition(data: Path, day: date) -> bool:
    """Whether `editions/<day>.v<n>.json` exists for some n >= 1."""
    name = re.compile(rf"{day.isoformat()}\.v[1-9]\d*\.json")
    folder = data / "editions"
    return folder.is_dir() and any(name.fullmatch(p.name) and p.is_file() for p in folder.iterdir())


def lost_days(data: Path, today: date, gaps: frozenset[date]) -> list[date]:
    """Dates from FIRST_EDITION to yesterday with no edition file or no run folder, less `gaps`."""
    days = (FIRST_EDITION + timedelta(days=i) for i in range((today - FIRST_EDITION).days))
    return [d for d in days if d not in gaps and not (has_edition(data, d) and run_started(data, d))]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.morning",
                                description="Is today's edition live, and is every past day still stored?")
    p.add_argument("--now", required=True, type=_aware_time, help="the check's clock, ISO time with an offset")
    p.add_argument("--data", required=True, type=Path, help="a checkout of the data branch")
    p.add_argument("--site", required=True, type=_site, help="https:// or file:// base URL of the site")
    p.add_argument("--gaps", required=True, type=Path, help="file of accepted missing dates")
    return p


def main(argv: list[str]) -> int:
    """Print the one result line; 0 when all is well, 1 on a problem, 2 on a usage error."""
    p = parser()
    args = p.parse_args(argv)
    try:
        gaps = read_gaps(args.gaps)
    except (OSError, ValueError) as e:
        p.error(str(e))
    today = args.now.astimezone(IST).date()
    problems: list[str] = []
    if not edition_live(edition_url(args.site, today), today):
        problems.append(f"edition-not-live {today}")
    lost = lost_days(args.data, today, gaps)
    if lost:
        problems.append("data-lost " + ", ".join(d.isoformat() for d in lost))
    print("; ".join(problems) if problems else f"ok {today}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
