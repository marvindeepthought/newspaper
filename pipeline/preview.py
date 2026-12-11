"""App-PR previews: the preview branch name and the sample editions (issue O4; TDD section 3 "App
previews", section 6 `preview.yml`, section 9 "Hosting token misused"; pipeline/README.md "Deploy
workflows (issue O4)").

Step-0 contract (docs/agent-loop.md): every function here only raises `NotImplementedError` until
step 3. The tests in `pipeline/tests/test_preview.py` are written from this docstring and the README
section, never from the implementation.

How it works:

- **Preview branch name** (`preview_branch`). `preview.yml` deploys with
  `--branch "$(python -m pipeline.preview branch --pr <number>)"`, where `<number>` is
  `github.event.pull_request.number`. The name is `PREVIEW_BRANCH_PREFIX` + the number
  (`pr-37`). It is built only from the PR number, never from the head ref or title, which the PR
  author picks (a fork's branch can be named `main`). Every result matches `PREVIEW_BRANCH` and so
  can never equal `pipeline.deploy.PRODUCTION_BRANCH` (`main`), whatever the input; it is lower
  case, ASCII, and short enough (at most `MAX_BRANCH_CHARS`) that Cloudflare uses it unchanged as the
  alias in `https://pr-<n>.<subdomain>.pages.dev` (the subdomain can differ from the project name,
  e.g. `newspaper` -> `newspaper-6e7`). A second guard is `pipeline.deploy`'s own: `main`
  without `--production` is a usage error (exit 2), and `preview.yml` never passes `--production`.
- **Sample editions** (`sample_edition`, `write_sample_editions`). Synthetic, schema-valid editions
  for previews only: never fetched article text, never a real edition from the `data` branch, never
  a recorded model reply. Every headline starts with `SAMPLE_HEADLINE_PREFIX`, every link is on
  `SAMPLE_HOST` (`example.com`, reserved by IANA for examples), so a preview can't be mistaken for
  real news. The app shows only the edition for today's IST date, from 7:00 AM (PRD section 5.3), so
  one file for one date would show "Delayed" the next day: the workflow writes `SAMPLE_DAYS` files,
  one per IST date starting at the deploy's IST date, so a preview stays usable for a week. Before
  7:00 AM IST every preview shows "Next edition at 7 AM", as production does; that is the app's rule,
  not a preview fault (pipeline/README.md, "Deploy workflows", limits).
- **No network, no secrets, no clock.** Every function takes its time as an argument; nothing here
  reads the environment, the clock or the network, so the tests need no fakes.

CLI (stdout carries only the result, so the workflow can capture it):

    python -m pipeline.preview branch --pr <number>
        prints the preview branch name; exit 0, or 2 for a number that isn't a whole number >= 1
    python -m pipeline.preview sample-editions --now <ts> --out <dir> [--days <n>]
        writes <date>.v1.json for each of the n IST dates from --now's (default SAMPLE_DAYS);
        --out must not exist or be empty; prints the folder; exit 0, or 2 on bad arguments (a --now
        without a UTC offset, --days below 1, or an --out that exists and isn't an empty folder);
        nothing is written on exit 2
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PREVIEW_BRANCH_PREFIX = "pr-"
PREVIEW_BRANCH = re.compile(r"^pr-[1-9][0-9]*$")
MAX_BRANCH_CHARS = 28  # [guess] Cloudflare Pages' branch-alias length, checked in O1b; `pr-` + 25 digits
SAMPLE_DAYS = 7
SAMPLE_STORIES = 6  # above the PRD's floor of 5, so the deck isn't "thin"
SAMPLE_HEADLINE_PREFIX = "Sample:"
SAMPLE_HOST = "example.com"

EXIT_OK = 0
EXIT_USAGE = 2


IST = timezone(timedelta(hours=5, minutes=30))  # the app's and the edition's date zone (PRD 5.3)

# The sample stories, highest score first. Plainly invented: no real event, person or outlet.
_FILLER = (
    "This is placeholder text written for app previews only. It describes no real event, quotes no "
    "real person and links to no real outlet, so the deck can be tried on a phone before a merge. "
    "The real edition replaces it each morning."
)
_STORIES: tuple[tuple[str, str, str | None, str, int, bool, str], ...] = (
    (
        "Sample: City council approves a new riverside cycling path",
        "The council of an invented city voted to build a riverside cycling path linking two parks.",
        "A sample why line, shown under the summary on a full card.",
        "India", 9, False, "riverside-path",
    ),
    (
        "Sample: Two made-up nations agree on a shared weather network",
        "Two fictional countries signed an agreement to share readings from their weather stations.",
        "A sample why line for a world story, long enough to wrap once.",
        "World", 8, True, "weather-network",
    ),
    (
        "Sample: Imaginary tea company reports a quieter quarter",
        "An imaginary tea company said its sales were flat this quarter after a wet harvest season.",
        "A sample why line for a business story.",
        "Business", 7, False, "tea-quarter",
    ),
    (
        "Sample: Open-source phone keyboard adds three more languages",
        "A pretend open-source keyboard project added support for three more languages this week.",
        "A sample why line for a technology story.",
        "Tech", 7, False, "keyboard-languages",
    ),
    (
        "Sample: Students track a comet from a school rooftop",
        "Students at a fictional school photographed a faint comet over several clear nights.",
        None,  # the thin card: no why line
        "Science", 6, False, "rooftop-comet",
    ),
    (
        "Sample: Village cricket side wins its first league title",
        "A made-up village cricket team won its local league for the first time in its history.",
        "A sample why line for a sports story.",
        "Sports", 6, False, "village-cricket",
    ),
)


def _story_id(slug: str) -> str:
    return hashlib.sha256(f"sample:{slug}".encode()).hexdigest()[:16]


def _check_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} must be a datetime with a UTC offset, got {value!r}")


def preview_branch(pr_number: int) -> str:
    """The Pages branch for pull request `pr_number`: `pr-<pr_number>` (`37` -> `pr-37`).

    Raises `ValueError` if `pr_number` is not an `int` (a `bool` is refused too), is below 1, or
    would make a name longer than `MAX_BRANCH_CHARS`. Every name returned matches `PREVIEW_BRANCH`,
    so it is never `pipeline.deploy.PRODUCTION_BRANCH`.
    """
    if isinstance(pr_number, bool) or not isinstance(pr_number, int):
        raise ValueError(f"PR number must be an int, got {pr_number!r}")
    if pr_number < 1:
        raise ValueError(f"PR number must be 1 or more, got {pr_number}")
    name = f"{PREVIEW_BRANCH_PREFIX}{pr_number}"
    if len(name) > MAX_BRANCH_CHARS:
        raise ValueError(f"preview branch {name[:12]}... is longer than {MAX_BRANCH_CHARS} characters")
    if not PREVIEW_BRANCH.fullmatch(name):  # unreachable for an int >= 1; the second guard
        raise ValueError(f"not a preview branch name: {name!r}")
    return name


def sample_edition(edition_date: date, published_at: datetime) -> dict[str, Any]:
    """One synthetic edition for `edition_date`, version 1, as a JSON-ready dict.

    It passes `pipeline.edition.validate_edition` and `pipeline.deploy.check_edition` once written
    as `<edition_date>.v1.json`: `schema_version` 1, `edition_date` the ISO date, `edition_version`
    1, `published_at` the ISO form of `published_at` (which must carry a UTC offset; `ValueError`
    otherwise), and `SAMPLE_STORIES` stories ordered by score, highest first, covering at least
    three topics. Each story has a unique lower-case hex `id`, a headline starting with
    `SAMPLE_HEADLINE_PREFIX`, a 50 to 70 word summary, a `why` line (null on one story, so the
    thin-card layout shows too), `is_update` false except on one story, and one source on
    `https://SAMPLE_HOST/...`. The same arguments always give an equal dict; only the dates differ
    between days.
    """
    if isinstance(edition_date, datetime) or not isinstance(edition_date, date):
        raise ValueError(f"edition_date must be a date, got {edition_date!r}")
    _check_aware(published_at, "published_at")
    stories = [
        {
            "id": _story_id(slug),
            "headline": headline,
            "summary": f"{lead} {_FILLER}",
            "why": why,
            "topic": topic,
            "score": score,
            "is_update": is_update,
            "sources": [{"name": "Example Sample Desk", "url": f"https://{SAMPLE_HOST}/sample/{slug}"}],
        }
        for headline, lead, why, topic, score, is_update, slug in _STORIES[:SAMPLE_STORIES]
    ]
    return {
        "schema_version": 1,
        "edition_date": edition_date.isoformat(),
        "edition_version": 1,
        "published_at": published_at.isoformat(),
        "stories": stories,
    }


def write_sample_editions(out: Path, now: datetime, days: int = SAMPLE_DAYS) -> list[Path]:
    """Write `days` sample editions to `out` and return their paths, sorted by date.

    The dates are the IST date of `now` (which must carry a UTC offset) and the `days - 1` dates
    after it; each file is `<date>.v1.json` holding `sample_edition(day, now)` as UTF-8 JSON, so
    `out` is a valid `--editions` folder for `python -m pipeline.deploy`. `out` is created if it
    doesn't exist. Raises `ValueError` if `days` is below 1 or `now` has no offset, and
    `FileExistsError` if `out` exists and is not an empty folder; nothing is written then.
    """
    _check_aware(now, "now")
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError(f"days must be a whole number of 1 or more, got {days!r}")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FileExistsError(f"{out} exists and is not an empty folder")
    first = now.astimezone(IST).date()
    editions = [sample_edition(first + timedelta(days=i), now) for i in range(days)]
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for edition in editions:
        path = out / f"{edition['edition_date']}.v1.json"
        path.write_text(json.dumps(edition, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        paths.append(path)
    return paths


_WHOLE_NUMBER = re.compile(r"^[0-9]+$")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.preview",
                                description="App-PR preview helpers: the branch name and sample editions.")
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("branch", help="print the preview branch name for a PR number")
    b.add_argument("--pr", required=True, help="the pull request number")
    s = sub.add_parser("sample-editions", help="write sample editions for a preview")
    s.add_argument("--now", required=True, help="ISO time with a UTC offset")
    s.add_argument("--out", required=True, help="folder to write; must not exist or be empty")
    s.add_argument("--days", default=str(SAMPLE_DAYS), help=f"how many IST dates (default {SAMPLE_DAYS})")
    return p


def _usage(message: str) -> int:
    print(f"preview: usage: {message}", file=sys.stderr)
    return EXIT_USAGE


def main(argv: list[str]) -> int:
    """Run the CLI in the module docstring; returns its exit code."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    if args.command == "branch":
        if not (args.pr.isascii() and _WHOLE_NUMBER.fullmatch(args.pr)):
            return _usage(f"--pr must be a whole number of 1 or more, got {args.pr!r}")
        try:
            name = preview_branch(int(args.pr))
        except ValueError as e:
            return _usage(str(e))
        print(name)
        return EXIT_OK
    try:
        now = datetime.fromisoformat(args.now)
    except ValueError:
        return _usage(f"--now is not an ISO time: {args.now!r}")
    if not (args.days.isascii() and _WHOLE_NUMBER.fullmatch(args.days)):
        return _usage(f"--days must be a whole number of 1 or more, got {args.days!r}")
    out = Path(args.out)
    try:
        write_sample_editions(out, now, int(args.days))
    except (ValueError, FileExistsError) as e:
        return _usage(str(e))
    print(out)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
