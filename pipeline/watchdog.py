"""The watchdog: did today's run start, and is today's edition live? (issue P9; criterion 35's run-missing part)

Sources: PRD section 9 ("Run missing"); TDD section 11 (6:11 and 7:11 IST, the 6:11 PRD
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
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from urllib.request import url2pathname

from pipeline.fetch import IST, USER_AGENT, httpx_getter

RUN_CHECK = time(6, 11)  # the 06:11 IST check: has today's run started?
LIVE_FROM = time(7, 11)  # from 07:11 IST the edition must also be live
FETCH_TIMEOUT_S = 10.0
EXIT_OK = 0
EXIT_ALERT = 1  # missing-run or missing-edition: the workflow fails, so GitHub emails the owner

Status = Literal["ok", "missing-run", "missing-edition"]

_RUN_FOLDER = re.compile(r"v[1-9][0-9]*")  # as pipeline.run.version_of accepts: v1, v12; not v0, v01
_SCHEMES = ("https", "file")


@dataclass(frozen=True)
class Verdict:
    """The watchdog's answer for one check."""

    status: Status
    day: date  # today's IST date

    def line(self) -> str:
        """`<status> <YYYY-MM-DD>`, e.g. `missing-run 2026-12-11`."""
        return f"{self.status} {self.day.isoformat()}"

    def exit_code(self) -> int:
        """EXIT_OK for `ok`, EXIT_ALERT otherwise."""
        return EXIT_OK if self.status == "ok" else EXIT_ALERT


def run_started(data: Path, day: date) -> bool:
    """True when any `<data>/runs/<day>/v<n>/` folder exists (n >= 1); False otherwise, including
    when `runs/` or the date folder is missing."""
    folder = data / "runs" / day.isoformat()
    if not folder.is_dir():
        return False
    return any(p.is_dir() and _RUN_FOLDER.fullmatch(p.name) for p in folder.iterdir())


def edition_url(site: str, day: date) -> str:
    """`<site>/editions/<day>.json`, with one `/` between parts. Raises `ValueError` for a base URL
    whose scheme isn't `https` or `file`."""
    scheme = urlsplit(site).scheme
    if scheme not in _SCHEMES:
        raise ValueError(f"--site must be an https:// or file:// URL: {site!r}")
    return f"{site.rstrip('/')}/editions/{day.isoformat()}.json"


def edition_live(url: str, day: date) -> bool:
    """True when `url` (https or file) returns a JSON object whose `edition_date` is `day`
    (ISO string). Any fetch error, timeout, non-JSON body or other date is False, never raised."""
    try:
        body = _read(url)
        loaded = json.loads(body)
    except Exception:  # any fetch error, timeout, refused socket or undecodable body is "not live"
        return False
    return isinstance(loaded, dict) and loaded.get("edition_date") == day.isoformat()


def check(now: datetime, data: Path, site: str) -> Verdict:
    """Apply the rules (module docstring) for the IST date of `now`. Reads the site only from
    LIVE_FROM and only when the run has started. `now` must be offset-aware."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be offset-aware")
    local = now.astimezone(IST)
    day = local.date()
    if not run_started(data, day):
        return Verdict(status="missing-run", day=day)
    if local.time() >= LIVE_FROM and not edition_live(edition_url(site, day), day):
        return Verdict(status="missing-edition", day=day)
    return Verdict(status="ok", day=day)


def parser() -> argparse.ArgumentParser:
    """`--now <ts> --data <dir> --site <base-url>`, all required."""
    p = argparse.ArgumentParser(prog="python -m ops.watchdog",
                                description="Did today's run start, and is today's edition live?")
    p.add_argument("--now", required=True, type=_aware_time, help="the check's clock, ISO time with an offset")
    p.add_argument("--data", required=True, type=Path, help="a checkout of the data branch")
    p.add_argument("--site", required=True, type=_site, help="https:// or file:// base URL of the site")
    return p


def main(argv: list[str]) -> int:
    """Parse `argv`, run `check`, print `Verdict.line()` to stdout, return `Verdict.exit_code()`."""
    args = parser().parse_args(argv)
    verdict = check(args.now, args.data, args.site)
    print(verdict.line())
    return verdict.exit_code()


def _read(url: str) -> bytes:
    """The body at `url`: one GET for https (through httpx2, as `pipeline.fetch.httpx_getter`; any
    non-2xx raises), the file itself for file://. Raises on any failure."""
    parts = urlsplit(url)
    if parts.scheme == "file":
        return Path(url2pathname(parts.path)).read_bytes()
    if parts.scheme != "https":
        raise ValueError(f"not an https or file URL: {url!r}")
    import httpx2

    with httpx2.Client(follow_redirects=True) as client:
        response = httpx_getter(client)(url, {"User-Agent": USER_AGENT, "Accept": "application/json"},
                                        FETCH_TIMEOUT_S)
    if not 200 <= response.status < 300:
        raise OSError(f"HTTP {response.status}")
    return response.content


def _aware_time(text: str) -> datetime:
    try:
        value = datetime.fromisoformat(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"not an ISO time: {text!r}") from e
    if value.tzinfo is None or value.utcoffset() is None:
        raise argparse.ArgumentTypeError(f"needs an offset, e.g. +05:30: {text!r}")
    return value


def _site(text: str) -> str:
    try:
        edition_url(text, date(2000, 1, 1))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    return text


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
