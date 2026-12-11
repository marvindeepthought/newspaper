"""Dev-run spend in the month cap (issue O5; TDD section 3 "Dev", section 6 `dev-run.yml`,
section 7 "Budget enforcement" step 2; docs/decisions.md "the meter reserves worst-case cost and
stops a run at $1 and the month at $15").

Built in O5 step 3 against the test author's tests (pipeline/tests/test_devcost.py,
test_devcost_http.py, test_meter_month_dev.py). The workflow side is pipeline/README.md,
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
   `<D>` = the UTC date `LOOKBACK` (31 days) before the first day of `now`'s UTC month. GitHub lists
   runs by creation date, but a run created last month can be re-run this month (a re-run is allowed
   up to 30 days after the run \[guess: GitHub's documented re-run window, not checked here; see
   docs/known-limits.md]), and its new `dev-cost-<attempt>` artifact holds this month's rows; the 31st
   day covers a re-run started late on the last allowed day that settles calls after midnight. Rows
   outside the month are still dropped by their own `at` (`month_usd`). Every status and conclusion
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
artifacts need `retention-days` of at least 62 (the 31-day lookback plus a 31-day month) so every
artifact of a listed run is still readable, since an expired one fails the fetch; dev-run.yml keeps
them 90 days.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import NoReturn, Protocol

from pydantic import ValidationError

from pipeline.meter import CostRow, MeterError

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
DEV_WORKFLOW_FILE = "dev-run.yml"
COST_ARTIFACT_PREFIX = "dev-cost"  # the workflow uploads `dev-cost-<run_attempt>`
COST_FILE = "cost.jsonl"
LOOKBACK = timedelta(days=31)  # a run created up to 30 days before the month can be re-run in it, plus a day
PER_PAGE = 100
MAX_PAGES = 10  # per listing; past it the fetch fails closed
MAX_ARTIFACT_BYTES = 5_000_000  # a cost artifact is a few KB; a larger one is refused
HTTP_TIMEOUT_S = 30.0
_REDIRECTS = (301, 302, 303, 307, 308)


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib follows no redirect itself: a 3xx comes back as an HTTPError, and `get_bytes` decides."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class UrllibGitHub:
    """Production `GitHubHTTP` on the standard library (`urllib.request`, as ops/guard_cli.py does;
    no new dependency). Sends the headers in the module docstring, times out after HTTP_TIMEOUT_S.
    The token goes in with `Request.add_unredirected_header`, so urllib never forwards it on a
    redirect. The token is never logged or put in an error message."""

    def __init__(self, token: str, api_base: str = API_BASE) -> None:
        """An empty token → DevCostError. Opens no socket."""
        if not token:
            raise DevCostError("GITHUB_TOKEN is missing or empty")
        self._token = token
        self.api_base = api_base.rstrip("/")
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _request(self, url: str, auth: bool) -> urllib.request.Request:
        req = urllib.request.Request(url, method="GET")
        if auth:
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("X-GitHub-Api-Version", API_VERSION)
            req.add_unredirected_header("Authorization", f"Bearer {self._token}")
        return req

    def _open(self, req: urllib.request.Request, what: str) -> tuple[int, str | None, bytes]:
        """(status, Location, body) for one request; redirects come back as their status. Errors
        name only `what` (a path, never the token or a signed URL's query)."""
        try:
            with self._opener.open(req, timeout=HTTP_TIMEOUT_S) as resp:
                return resp.status, None, _read_capped(resp, what)
        except urllib.error.HTTPError as e:
            location = e.headers.get("Location") if e.headers is not None else None
            e.close()
            return e.code, location, b""
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise DevCostError(f"GET {what}: {type(e).__name__}") from None

    def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
        url = self.api_base + path
        if params:
            url += "?" + urllib.parse.urlencode(dict(params))
        status, _, body = self._open(self._request(url, auth=True), path)
        if not 200 <= status < 300:
            raise DevCostError(f"GET {path}: HTTP {status}")
        try:
            data = json.loads(body)
        except ValueError:
            raise DevCostError(f"GET {path}: the body is not JSON") from None
        if not isinstance(data, dict):
            raise DevCostError(f"GET {path}: the body is not a JSON object")
        return data

    def get_bytes(self, path: str) -> bytes:
        status, location, body = self._open(self._request(self.api_base + path, auth=True), path)
        if status in _REDIRECTS:
            if not location or urllib.parse.urlsplit(location).scheme != "https":
                raise DevCostError(f"GET {path}: redirect to a non-https location refused")
            host = urllib.parse.urlsplit(location).netloc
            status, _, body = self._open(self._request(location, auth=False), f"{path} (storage {host})")
            if status in _REDIRECTS:
                raise DevCostError(f"GET {path}: a second redirect (from storage {host}) refused")
            if not 200 <= status < 300:
                raise DevCostError(f"GET {path}: storage {host} answered HTTP {status}")
            return body
        if not 200 <= status < 300:
            raise DevCostError(f"GET {path}: HTTP {status}")
        return body


def _read_capped(resp: object, what: str) -> bytes:
    data: bytes = resp.read(MAX_ARTIFACT_BYTES + 1)  # type: ignore[attr-defined]
    if len(data) > MAX_ARTIFACT_BYTES:
        raise DevCostError(f"GET {what}: body over {MAX_ARTIFACT_BYTES} bytes")
    return data


@dataclass(frozen=True)
class DevArtifact:
    run_id: int
    artifact_id: int
    name: str  # starts with COST_ARTIFACT_PREFIX
    expired: bool
    size_in_bytes: int


def month_start(now: datetime) -> datetime:
    """Midnight UTC on the first day of `now`'s UTC month (aware). A naive `now` → ValueError."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError(f"naive time: {now.isoformat()}")
    utc = now.astimezone(UTC)
    return datetime(utc.year, utc.month, 1, tzinfo=UTC)


def runs_since(now: datetime) -> date:
    """The `created>=` date for call 1: `(month_start(now) - LOOKBACK).date()`."""
    return (month_start(now) - LOOKBACK).date()


def _pages(http: GitHubHTTP, path: str, key: str, extra: Mapping[str, str]) -> list[Mapping[str, object]]:
    """Every item under `key` from pages 1.. until a page has fewer than PER_PAGE; past MAX_PAGES
    pages → DevCostError."""
    items: list[Mapping[str, object]] = []
    for page in range(1, MAX_PAGES + 1):
        body = http.get_json(path, {**extra, "per_page": str(PER_PAGE), "page": str(page)})
        chunk = body.get(key)
        if not isinstance(chunk, list) or not all(isinstance(i, Mapping) for i in chunk):
            raise DevCostError(f"GET {path} page {page}: no {key} list")
        items.extend(chunk)
        if len(chunk) < PER_PAGE:
            return items
    raise DevCostError(f"GET {path}: more than {MAX_PAGES} pages of {PER_PAGE}")


def _int(item: Mapping[str, object], key: str, where: str) -> int:
    value = item.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise DevCostError(f"{where}: {key} is not an integer")
    return value


def list_dev_runs(http: GitHubHTTP, repo: str, now: datetime) -> list[int]:
    """Call 1 of the module docstring: the ids of every dev-run.yml run created on or after
    `runs_since(now)`, any status, de-duplicated, ascending. Paging past MAX_PAGES → DevCostError."""
    path = f"/repos/{repo}/actions/workflows/{DEV_WORKFLOW_FILE}/runs"
    runs = _pages(http, path, "workflow_runs", {"created": f">={runs_since(now).isoformat()}"})
    return sorted({_int(r, "id", path) for r in runs})


def list_cost_artifacts(http: GitHubHTTP, repo: str, run_id: int) -> list[DevArtifact]:
    """Call 2: the run's artifacts whose name starts with COST_ARTIFACT_PREFIX, de-duplicated by id,
    ascending by id. Expired ones are returned (with `expired=True`) so the caller can refuse them."""
    path = f"/repos/{repo}/actions/runs/{run_id}/artifacts"
    found: dict[int, DevArtifact] = {}
    for item in _pages(http, path, "artifacts", {}):
        name = item.get("name")
        if not isinstance(name, str) or not name.startswith(COST_ARTIFACT_PREFIX):
            continue
        artifact_id = _int(item, "id", path)
        if artifact_id in found:
            continue
        found[artifact_id] = DevArtifact(
            run_id=run_id,
            artifact_id=artifact_id,
            name=name,
            expired=item.get("expired") is not False,  # anything but an explicit false is expired
            size_in_bytes=_int(item, "size_in_bytes", path),
        )
    return [found[i] for i in sorted(found)]


def read_cost_artifact(http: GitHubHTTP, repo: str, artifact: DevArtifact) -> dict[str, bytes]:
    """Calls 3 and 4 for one artifact: `{member path: bytes}` for every `cost.jsonl` in its zip,
    each already checked row by row (`parse_rows`). Expired, oversized (by `size_in_bytes` or by the
    bytes received), not a zip, no `cost.jsonl`, a member path that is absolute or contains `..`,
    or a bad row → DevCostError."""
    where = f"artifact {artifact.artifact_id} ({artifact.name}) of run {artifact.run_id}"
    if artifact.expired:
        raise DevCostError(f"{where} has expired; its spend can't be counted")
    if artifact.size_in_bytes > MAX_ARTIFACT_BYTES:
        raise DevCostError(f"{where} is {artifact.size_in_bytes} bytes, over {MAX_ARTIFACT_BYTES}")
    data = http.get_bytes(f"/repos/{repo}/actions/artifacts/{artifact.artifact_id}/zip")
    if len(data) > MAX_ARTIFACT_BYTES:
        raise DevCostError(f"{where}: {len(data)} bytes received, over {MAX_ARTIFACT_BYTES}")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            out: dict[str, bytes] = {}
            for info in z.infolist():
                if info.is_dir() or PurePosixPath(info.filename).name != COST_FILE:
                    continue
                name = info.filename
                parts = PurePosixPath(name).parts
                if name.startswith(("/", "\\")) or ".." in parts or "\\" in name or ":" in name:
                    raise DevCostError(f"{where}: unsafe member path {name!r}")
                if info.file_size > MAX_ARTIFACT_BYTES:
                    raise DevCostError(f"{where}: member {name} over {MAX_ARTIFACT_BYTES} bytes")
                body = z.read(info)
                parse_rows(body, f"{where}: {name}")
                out[name] = body
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, ValueError) as e:
        raise DevCostError(f"{where}: not a readable zip ({type(e).__name__})") from None
    if not out:
        raise DevCostError(f"{where}: no {COST_FILE} in the zip")
    return out


def parse_rows(data: bytes, where: str) -> list[CostRow]:
    """Every non-blank line of a cost.jsonl as a CostRow, strictly, like the meter's `_read_rows`.
    A line that doesn't parse, or a bad `usd`, → DevCostError naming `where` and the line number."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise DevCostError(f"{where}: not UTF-8") from None
    rows: list[CostRow] = []
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(CostRow.model_validate_json(line, strict=True))
        except ValidationError as e:
            raise DevCostError(f"{where}: line {n}: unreadable cost row: {e.error_count()} error(s)") from None
    return rows


def fetch_dev_costs(http: GitHubHTTP, repo: str, now: datetime, out: Path) -> list[Path]:
    """The whole fetch: for each run from `list_dev_runs`, each artifact from `list_cost_artifacts`,
    write `read_cost_artifact`'s files under `<out>/<run_id>-<artifact_id>/`, byte for byte. Returns
    the written paths, sorted. `out` existing and not empty → DevCostError. Any DevCostError leaves
    no partial result the meter could read as complete: `out` is written only after every artifact
    has been read and checked."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise DevCostError(f"{out} exists and is not an empty folder")
    files: dict[Path, bytes] = {}
    for run_id in list_dev_runs(http, repo, now):
        for artifact in list_cost_artifacts(http, repo, run_id):
            folder = out / f"{run_id}-{artifact.artifact_id}"
            for member, body in read_cost_artifact(http, repo, artifact).items():
                files[folder.joinpath(*PurePosixPath(member).parts)] = body
    for path, body in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return sorted(files)


def month_usd(roots: Sequence[Path], now: datetime) -> float:
    """Sum of `usd` over the rows, with `at` in `now`'s UTC calendar month, of every `cost.jsonl`
    under each root (`rglob`), each resolved file counted once however many roots reach it. A
    missing root counts 0. Bad row → MeterError. `Meter.month_spent` with `extra_cost_roots` is
    `month_usd([<out>/../../, *extra_cost_roots], clock())`."""
    start = month_start(now)
    seen: set[Path] = set()
    total = 0.0
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob(COST_FILE)):
            resolved = path.resolve()
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            for row in parse_rows(resolved.read_bytes(), str(path)):
                at = row.at.astimezone(UTC)
                if (at.year, at.month) == (start.year, start.month):
                    total += row.usd
    return total


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise DevCostError(f"usage: {message}")


def parser() -> argparse.ArgumentParser:
    """`python -m pipeline.devcost fetch --now <ts> --out <dir>`. `--now`: ISO time with offset,
    as `python -m pipeline run --now`; it picks the month. `--out`: the folder to write."""
    p = _Parser(prog="python -m pipeline.devcost", description="fetch dev-run cost artifacts (O5)")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    fetch = sub.add_parser("fetch", help="download earlier dev runs' cost.jsonl files")
    fetch.add_argument("--now", required=True, help="ISO time with offset; picks the UTC month")
    fetch.add_argument("--out", required=True, help="folder to write (must not exist or be empty)")
    return p


def main(argv: list[str], http: GitHubHTTP | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Run the CLI. Reads `GITHUB_REPOSITORY` and, when `http` is None, `GITHUB_TOKEN` from `environ`
    (default `os.environ`). Exit 0 and one stdout line `dev-costs <n files> $<month dev usd, 4 dp>`;
    exit 1 with one stderr line `error: <type>: <message>` on any error (missing variable,
    DevCostError, usage error). Never prints the token."""
    env = os.environ if environ is None else environ
    token = env.get("GITHUB_TOKEN", "")
    try:
        args = parser().parse_args(argv)
        now = datetime.fromisoformat(args.now)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError(f"--now needs an offset, e.g. 2026-12-11T05:07:00+05:30: {args.now!r}")
        repo = env.get("GITHUB_REPOSITORY", "")
        if not repo:
            raise DevCostError("GITHUB_REPOSITORY is missing or empty")
        client = UrllibGitHub(token) if http is None else http
        out = Path(args.out)
        written = fetch_dev_costs(client, repo, now, out)
        usd = month_usd([out], now)
    except (MeterError, ValueError, OSError) as e:
        message = " ".join(str(e).split())
        if token:
            message = message.replace(token, "***")
        print(f"error: {type(e).__name__}: {message}", file=sys.stderr)
        return 1
    print(f"dev-costs {len(written)} ${usd:.4f}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
