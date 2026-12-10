"""Dev-run spend in the month cap (issue O5; TDD section 3 "Dev", section 6 `dev-run.yml`,
section 7 "Budget enforcement" step 2; docs/decisions.md "the meter reserves worst-case cost and
stops a run at $1 and the month at $15").

STEP 0 CONTRACT: every body raises NotImplementedError("O5: <name>"). The builder fills them in
step 3, against the test author's red tests (step 1). The workflow side is pipeline/README.md,
"Dev runs (dev-run.yml)".

What this module is for
-----------------------
TDD section 7 step 2: the month check counts "every `cost.jsonl` on the `data` branch plus the dev
artifacts, against $15, by UTC calendar month". H5's meter counts only the runs folder above its
run (`<out>/../../`). Dev runs (`dev-run.yml`, the test key) never write to the `data` branch: their
`cost.jsonl` leaves the job only as an Actions artifact. This module brings those files back, through
the GitHub REST API, into a local folder the meter then reads as one more cost root.

It runs as a job step before the pipeline (or an eval) starts, in `dev-run.yml` and, once O2 wires
it, in `daily.yml`:

    python -m pipeline.devcost fetch --now <ts> --out dev-costs/

reading `GITHUB_TOKEN` (needs `actions: read`) and `GITHUB_REPOSITORY` (`owner/name`) from the
environment, and then the run is started with `--month-costs dev-costs/` (pipeline/README.md).

The GitHub API calls (base `https://api.github.com`, `API_BASE`; headers
`Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`,
`Authorization: Bearer <token>`)
------------------------------------------------------------------------------------------------
1. Runs of the dev workflow that may hold rows in the month:
   `GET /repos/{repo}/actions/workflows/dev-run.yml/runs?created=>=<D>&per_page=100&page=<n>`,
   `<D>` = the UTC date `LOOKBACK` before the first day of `now`'s UTC month (a run started on the
   last evening of the previous month can settle calls after midnight). Every status and conclusion
   counts (success, failure, cancelled, timed out, in progress): a failed run may still have spent.
   Pages from 1 until a page has fewer than 100 runs; more than `MAX_PAGES` pages → DevCostError
   (fail closed rather than under-count). Runs are de-duplicated by `id`.
2. Each run's artifacts:
   `GET /repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100&page=<n>`, same paging rule.
   Only artifacts whose `name` starts with `COST_ARTIFACT_PREFIX` (`dev-cost`; the workflow names
   them `dev-cost-<run_attempt>`, so every attempt of a re-run is counted) are read; others
   (recordings, run folders) are ignored. A run with no cost artifact is fine (it failed before
   any call, or is the run doing the fetching, which uploads only at its end). Artifacts are
   de-duplicated by `id`.
3. Each cost artifact's zip: `GET /repos/{repo}/actions/artifacts/{artifact_id}/zip`. GitHub answers
   302 with a short-lived signed `Location` on its artifact storage. The client follows that one
   redirect itself, WITHOUT the Authorization header (the token must never reach the storage host),
   and only to an https URL. An artifact with `expired: true`, a non-2xx answer, a zip that isn't a
   zip, holds no `cost.jsonl`, or is over `MAX_ARTIFACT_BYTES` → DevCostError.
4. Every member of the zip named `cost.jsonl` (at any depth) is parsed with the meter's own strict
   row rules (`pipeline.meter.CostRow`, `model_validate_json(..., strict=True)`): one bad row →
   DevCostError (a MeterError), never a skipped row. Its exact bytes are written to
   `<out>/<run_id>-<artifact_id>/<member path>`; `<out>` must not exist or be empty.

No other endpoint, no write call. Tests inject a fake `GitHubHTTP` and never touch the network.

How the total combines with the data branch's prod costs
--------------------------------------------------------
The meter (pipeline/meter.py) gains `Meter(..., extra_cost_roots=(...))`. Its month total is then
the sum of `usd` over the rows, whose `at` is in `clock()`'s UTC calendar month, of every
`cost.jsonl` found by `rglob` under:

* `<out>/../../`, the run's own runs folder, as in H5 (in `daily.yml` that is `data/runs/`, the
  `data` branch's prod costs; in `dev-run.yml` it is the dev job's scratch `dev/runs/`, holding only
  this run), and
* each extra root, in order: `dev-costs/` (this module's output) in both jobs, and `data/runs/`
  (a read-only checkout of the `data` branch) in `dev-run.yml`.

A file reached from two roots (same resolved path) is counted once. The run cap is unchanged (this
run's own `cost.jsonl`). So in both jobs: month = prod rows (data branch) + dev rows (artifacts of
earlier dev runs) + this run's rows, against MONTH_CAP_USD ($15). The two never overlap: prod rows
live only on the `data` branch and dev rows only in artifacts, since dev-run never pushes.

Known gaps (docs/known-limits.md, in the step-3 PR): a dev run still in progress when another job
fetches has not uploaded its artifact yet, so its spend is missed until it ends (`dev-run.yml` uses one
concurrency group, so dev runs never overlap each other; the Console's $5 dev limit is the backstop);
artifacts need `retention-days` of at least 35 so a whole month is still readable.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

from pipeline.meter import CostRow, MeterError

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
DEV_WORKFLOW_FILE = "dev-run.yml"
COST_ARTIFACT_PREFIX = "dev-cost"  # the workflow uploads `dev-cost-<run_attempt>`
COST_FILE = "cost.jsonl"
LOOKBACK = timedelta(days=1)  # runs created this long before the month started are read too
PER_PAGE = 100
MAX_PAGES = 10  # per listing; past it the fetch fails closed
MAX_ARTIFACT_BYTES = 5_000_000  # a cost artifact is a few KB; a larger one is refused
HTTP_TIMEOUT_S = 30.0


class DevCostError(MeterError):
    """Dev spend can't be counted (API error, expired artifact, bad zip, bad row, too many pages).
    A MeterError, so the run fails closed: exit 1 from the fetch step, and the job stops before any
    model call."""


class GitHubHTTP(Protocol):
    """The only way this module reaches GitHub. Production: `UrllibGitHub`. Tests: a fake that maps
    paths to canned JSON and zip bytes, so no test opens a socket."""

    def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
        """GET `API_BASE + path` with `params` as the query; the decoded JSON object. Non-2xx or a
        body that isn't a JSON object → DevCostError."""
        ...

    def get_bytes(self, path: str) -> bytes:
        """GET `API_BASE + path`, following at most one redirect, to https only, without the
        Authorization header; the body bytes. Non-2xx, a second redirect or a body over
        MAX_ARTIFACT_BYTES → DevCostError."""
        ...


class UrllibGitHub:
    """Production `GitHubHTTP` on the standard library (`urllib.request`, as ops/guard_cli.py does;
    no new dependency). Sends the headers in the module docstring, times out after HTTP_TIMEOUT_S.
    The token goes in with `Request.add_unredirected_header`, so urllib never forwards it on a
    redirect. The token is never logged or put in an error message."""

    def __init__(self, token: str, api_base: str = API_BASE) -> None:
        """An empty token → DevCostError. Opens no socket."""
        raise NotImplementedError("O5: UrllibGitHub.__init__")

    def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
        raise NotImplementedError("O5: UrllibGitHub.get_json")

    def get_bytes(self, path: str) -> bytes:
        raise NotImplementedError("O5: UrllibGitHub.get_bytes")


@dataclass(frozen=True)
class DevArtifact:
    run_id: int
    artifact_id: int
    name: str  # starts with COST_ARTIFACT_PREFIX
    expired: bool
    size_in_bytes: int


def month_start(now: datetime) -> datetime:
    """Midnight UTC on the first day of `now`'s UTC month (aware). A naive `now` → ValueError."""
    raise NotImplementedError("O5: month_start")


def runs_since(now: datetime) -> date:
    """The `created>=` date for call 1: `(month_start(now) - LOOKBACK).date()`."""
    raise NotImplementedError("O5: runs_since")


def list_dev_runs(http: GitHubHTTP, repo: str, now: datetime) -> list[int]:
    """Call 1 of the module docstring: the ids of every dev-run.yml run created on or after
    `runs_since(now)`, any status, de-duplicated, ascending. Paging past MAX_PAGES → DevCostError."""
    raise NotImplementedError("O5: list_dev_runs")


def list_cost_artifacts(http: GitHubHTTP, repo: str, run_id: int) -> list[DevArtifact]:
    """Call 2: the run's artifacts whose name starts with COST_ARTIFACT_PREFIX, de-duplicated by id,
    ascending by id. Expired ones are returned (with `expired=True`) so the caller can refuse them."""
    raise NotImplementedError("O5: list_cost_artifacts")


def read_cost_artifact(http: GitHubHTTP, repo: str, artifact: DevArtifact) -> dict[str, bytes]:
    """Calls 3 and 4 for one artifact: `{member path: bytes}` for every `cost.jsonl` in its zip,
    each already checked row by row (`parse_rows`). Expired, oversized (by `size_in_bytes` or by the
    bytes received), not a zip, no `cost.jsonl`, a member path that is absolute or contains `..`,
    or a bad row → DevCostError."""
    raise NotImplementedError("O5: read_cost_artifact")


def parse_rows(data: bytes, where: str) -> list[CostRow]:
    """Every non-blank line of a cost.jsonl as a CostRow, strictly, like the meter's `_read_rows`.
    A line that doesn't parse, or a bad `usd`, → DevCostError naming `where` and the line number."""
    raise NotImplementedError("O5: parse_rows")


def fetch_dev_costs(http: GitHubHTTP, repo: str, now: datetime, out: Path) -> list[Path]:
    """The whole fetch: for each run from `list_dev_runs`, each artifact from `list_cost_artifacts`,
    write `read_cost_artifact`'s files under `<out>/<run_id>-<artifact_id>/`, byte for byte. Returns
    the written paths, sorted. `out` existing and not empty → DevCostError. Any DevCostError leaves
    no partial result the meter could read as complete: `out` is written only after every artifact
    has been read and checked."""
    raise NotImplementedError("O5: fetch_dev_costs")


def month_usd(roots: Sequence[Path], now: datetime) -> float:
    """Sum of `usd` over the rows, with `at` in `now`'s UTC calendar month, of every `cost.jsonl`
    under each root (`rglob`), each resolved file counted once however many roots reach it. A
    missing root counts 0. Bad row → MeterError. `Meter.month_spent` with `extra_cost_roots` is
    `month_usd([<out>/../../, *extra_cost_roots], clock())`."""
    raise NotImplementedError("O5: month_usd")


def parser() -> argparse.ArgumentParser:
    """`python -m pipeline.devcost fetch --now <ts> --out <dir>`. `--now`: ISO time with offset,
    as `python -m pipeline run --now`; it picks the month. `--out`: the folder to write."""
    raise NotImplementedError("O5: parser")


def main(argv: list[str], http: GitHubHTTP | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Run the CLI. Reads `GITHUB_REPOSITORY` and, when `http` is None, `GITHUB_TOKEN` from `environ`
    (default `os.environ`). Exit 0 and one stdout line `dev-costs <n files> $<month dev usd, 4 dp>`;
    exit 1 with one stderr line `error: <type>: <message>` on any error (missing variable,
    DevCostError, usage error). Never prints the token."""
    raise NotImplementedError("O5: main")


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.exit(main(sys.argv[1:]))
