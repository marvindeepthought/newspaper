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
  alias in `https://pr-<n>.<project>.pages.dev`. A second guard is `pipeline.deploy`'s own: `main`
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
        --out must not exist or be empty; prints the folder; exit 0, or 2 on bad arguments
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime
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


def preview_branch(pr_number: int) -> str:
    """The Pages branch for pull request `pr_number`: `pr-<pr_number>` (`37` -> `pr-37`).

    Raises `ValueError` if `pr_number` is not an `int` (a `bool` is refused too), is below 1, or
    would make a name longer than `MAX_BRANCH_CHARS`. Every name returned matches `PREVIEW_BRANCH`,
    so it is never `pipeline.deploy.PRODUCTION_BRANCH`.
    """
    raise NotImplementedError("O4: preview_branch")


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
    raise NotImplementedError("O4: sample_edition")


def write_sample_editions(out: Path, now: datetime, days: int = SAMPLE_DAYS) -> list[Path]:
    """Write `days` sample editions to `out` and return their paths, sorted by date.

    The dates are the IST date of `now` (which must carry a UTC offset) and the `days - 1` dates
    after it; each file is `<date>.v1.json` holding `sample_edition(day, now)` as UTF-8 JSON, so
    `out` is a valid `--editions` folder for `python -m pipeline.deploy`. `out` is created if it
    doesn't exist. Raises `ValueError` if `days` is below 1 or `now` has no offset, and
    `FileExistsError` if `out` exists and is not an empty folder; nothing is written then.
    """
    raise NotImplementedError("O4: write_sample_editions")


def main(argv: list[str]) -> int:
    """Run the CLI in the module docstring; returns its exit code."""
    raise NotImplementedError("O4: main")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
