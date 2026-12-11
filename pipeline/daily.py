"""Helpers for `.github/workflows/daily.yml` (issue O2; TDD sections 6, 10 and 11; pipeline/README.md,
"Daily workflow (`daily.yml`), issue O2"). Stub until O2's step 3: every entry point raises
NotImplementedError. This docstring is the unit contract `pipeline/tests/test_daily.py` is written from.

CLI: `python -m pipeline.daily <command> ...`

`plan --now <ts> --data <dir> --site <base-url> [--rerun]`
    Decides what the `publish` job does. Prints `key=value` lines on stdout (`action`, `date`,
    `out`, `reason`), nothing else, for the workflow to append to `$GITHUB_OUTPUT`; exit 0.
    - `date`: the IST date of `--now` (an ISO time with an offset; none is a usage error, exit 2).
    - Without `--rerun`: `action=skip` when today's edition is live, meaning
      `pipeline.watchdog.edition_live(pipeline.watchdog.edition_url(site, date), date)` is true (the
      6:07 rule; also applies to the 5:07 run and a dispatched `run`). Otherwise `action=run`, with
      `out` the newest existing `<data>/runs/<date>/v<n>/` (n as `pipeline.run.version_of` accepts),
      or `<data>/runs/<date>/v1/` when none exists (resume, TDD section 6).
    - With `--rerun`: never skips; `out` is the newest existing `v<n>/` folder. No folder for the
      date is a usage error (exit 2, `nothing to rerun for <date>`).
    - `--site` takes `https://` or `file://` only (as the watchdog). A failed live check is "not
      live", never an error.

`dry-run-fixtures --out <dir>`
    Writes a synthetic, self-consistent day for the dry-run job, offline by contract: `now.txt`
    (DRY_RUN_NOW), `sources.yaml` (one made-up feed on `news.example.test`), `feeds/<source-id>.xml`,
    `replies/` (cluster, score and summarise files in the README "Recorded replies" format),
    `pages/<story id>.html` and `editions/<yesterday>.v1.json`. Made-up words only, never fetched
    text. `python -m pipeline run` on them with `--replies` and `--pages` publishes at least 5 stories
    and exits 0. `<dir>` must not exist or be empty (else exit 2).

`dry-run-data --out <dir>`
    Creates `<dir>/origin.git` (a bare repo with an orphan `data` branch whose root commit is empty)
    and `<dir>/data/`, a clone on branch `data` with `origin` pointing at it and yesterday's edition
    from `<dir>/editions/` committed and pushed, so `pipeline.datawriter` can run against it as it
    does against the real branch. Never touches any other remote.
"""
from __future__ import annotations

import sys

DRY_RUN_NOW = "2026-12-11T05:07:00+05:30"


def main(argv: list[str]) -> int:
    """Entry point for `python -m pipeline.daily` (contract above)."""
    raise NotImplementedError("pipeline.daily is O2's step 3")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
