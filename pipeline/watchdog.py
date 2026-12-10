"""The watchdog: did today's run start, and is today's edition live? (issue P9; criterion 35's run-missing part)

Contract stub (agent loop step 0): every public function raises NotImplementedError until P9 is
built. Sources: PRD section 9 ("Run missing"); TDD section 11 (6:11 and 7:11 IST, the 6:11 PRD
amendment locked 8 Dec in docs/decisions.md); pipeline/README.md "Watchdog".

Entry point. `python -m ops.watchdog --now <ts> --data <dir> --site <base-url>`, as README fixes it
and O3's `watchdog.yml` will run it at 06:11 and 07:11 IST on hosted runners. The logic lives here,
in `pipeline/`; `ops/watchdog.py` is a protected path (docs/gates.md G4) and is only a shim that
calls `main` (`raise SystemExit(main(sys.argv[1:]))`). That shim needs the owner's
`approved-by-owner` label; until it lands, `python -m pipeline.watchdog` runs the same CLI.

Inputs.
- `--now <ts>`: the check's clock, ISO time with an offset (no offset is a usage error, exit 2 from
  argparse). Today is the IST date of `<ts>` (`pipeline.fetch.IST`).
- `--data <dir>`: a checkout of the `data` branch. A run has started when any folder
  `<data>/runs/<today>/v<n>/` exists (n >= 1, named as `pipeline.run.version_of` accepts). Its
  contents (`summary.txt` or not) don't matter. A missing `runs/` or date folder means no run.
- `--site <base-url>`: where editions are served (`https://<project>.pages.dev` in production; a
  `file://` folder URL in tests, since CI has no network). The edition URL is
  `<base-url>/editions/<today>.json` (base URL with any trailing `/` dropped).

Rules (README "Watchdog"; LIVE_FROM is 07:11 IST).
1. No run folder for today → `missing-run <today>`, exit 1, at any check time.
2. From 07:11 IST (`now >= LIVE_FROM` on today's IST date), a run folder exists but the edition is
   not live → `missing-edition <today>`, exit 1. Live means the URL returns a JSON object whose
   `edition_date` is `<today>`; a missing file, a fetch error or timeout, non-JSON, or another date
   is not live. Before 07:11 the site is not read at all.
3. Otherwise → `ok <today>`, exit 0.
Exactly one line goes to stdout either way (`<word> <YYYY-MM-DD>`); nothing else is printed there.
Rule 1 wins over rule 2, so at 07:11 with no run folder the line is `missing-run`.

Network. Only `https://` and `file://` base URLs are accepted (anything else is a usage error,
exit 2). One GET of the edition URL, timeout FETCH_TIMEOUT_S, no retry. It reads; it never writes
a file or calls a paid API.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Literal

RUN_CHECK = time(6, 11)  # the 06:11 IST check: has today's run started?
LIVE_FROM = time(7, 11)  # from 07:11 IST the edition must also be live
FETCH_TIMEOUT_S = 10.0
EXIT_OK = 0
EXIT_ALERT = 1  # missing-run or missing-edition: the workflow fails, so GitHub emails the owner

Status = Literal["ok", "missing-run", "missing-edition"]


@dataclass(frozen=True)
class Verdict:
    """The watchdog's answer for one check."""

    status: Status
    day: date  # today's IST date

    def line(self) -> str:
        """`<status> <YYYY-MM-DD>`, e.g. `missing-run 2026-12-11`."""
        raise NotImplementedError("P9: watchdog")

    def exit_code(self) -> int:
        """EXIT_OK for `ok`, EXIT_ALERT otherwise."""
        raise NotImplementedError("P9: watchdog")


def run_started(data: Path, day: date) -> bool:
    """True when any `<data>/runs/<day>/v<n>/` folder exists (n >= 1); False otherwise, including
    when `runs/` or the date folder is missing."""
    raise NotImplementedError("P9: watchdog")


def edition_url(site: str, day: date) -> str:
    """`<site>/editions/<day>.json`, with one `/` between parts. Raises `ValueError` for a base URL
    whose scheme isn't `https` or `file`."""
    raise NotImplementedError("P9: watchdog")


def edition_live(url: str, day: date) -> bool:
    """True when `url` (https or file) returns a JSON object whose `edition_date` is `day`
    (ISO string). Any fetch error, timeout, non-JSON body or other date is False, never raised."""
    raise NotImplementedError("P9: watchdog")


def check(now: datetime, data: Path, site: str) -> Verdict:
    """Apply the rules (module docstring) for the IST date of `now`. Reads the site only from
    LIVE_FROM and only when the run has started. `now` must be offset-aware."""
    raise NotImplementedError("P9: watchdog")


def parser() -> argparse.ArgumentParser:
    """`--now <ts> --data <dir> --site <base-url>`, all required."""
    raise NotImplementedError("P9: watchdog")


def main(argv: list[str]) -> int:
    """Parse `argv`, run `check`, print `Verdict.line()` to stdout, return `Verdict.exit_code()`."""
    raise NotImplementedError("P9: watchdog")


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
