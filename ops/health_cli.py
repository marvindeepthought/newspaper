"""Reads the facts for the weekly Health section (issue O9) and checks that it was posted.
Contract: ops/README.md, "Weekly Health section (issue O9)"."""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPMessage
from pathlib import Path
from typing import IO

from ops import guard_cli
from ops.health import BAD, IST, Day, Facts, Run, checks, load_config, marker, section

CONFIG = Path("config/health.toml")
SOURCES = Path("config/sources.yaml")
ISSUE_FILE = Path("ops/digest-issue.txt")
BOT = "github-actions[bot]"
PROMOTE_TRIED = ("promoted", "thin_source", "summary_failed")
FEED_NAME = re.compile(r"""^\s*-\s*\{\s*name:\s*(?:"([^"]*)"|'([^']*)'|([^,}]*))""", re.M)
DEPLOY_STEP = "Deploy to production"  # in daily.yml's publish job
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T[\d:.]+Z ?")
FAILED_TEST = (
    re.compile(r"^FAILED (\S+::.+?)(?: - .*)?$"),  # pytest's summary
    re.compile(r"^\s*FAIL\s+(\S+\.test\.tsx? > .+?)\s*$"),  # Vitest
    re.compile(r"^\s*\d+\) \[\w+\] › (.+?)[\s─]*$"),  # Playwright
)


def time_of(value: object) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def rows_of(path: Path) -> Iterator[dict[str, object]]:
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if isinstance(row, dict):
                    yield row


def versions_of(folder: Path) -> list[Path]:
    """`v1`, `v2`, ... inside a day's run folder, in order."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if re.fullmatch(r"v\d+", p.name)), key=lambda p: int(p.name[1:]))


def _stories(data: Path, day: date) -> int | None:
    found = [
        (int(m.group(1)), p)
        for p in (data / "editions").glob(f"{day.isoformat()}.v*.json")
        if (m := re.fullmatch(rf"{day.isoformat()}\.v(\d+)\.json", p.name))
    ]
    if not found:
        return None
    return len(json.loads(max(found)[1].read_text(encoding="utf-8"))["stories"])


def _day_usd(data: Path, day: date) -> float:
    folders = versions_of(data / "runs" / day.isoformat())
    return sum(float(str(row.get("usd", 0))) for v in folders for row in rows_of(v / "cost.jsonl"))


def day_from_disk(data: Path, day: date) -> Day:
    """The Day's fields that the data branch holds; event, started and live_at stay None."""
    count: Counter[str] = Counter()
    seen: set[str] = set()
    new: set[str] = set()
    for folder in versions_of(data / "runs" / day.isoformat()):
        for row in rows_of(folder / "log.jsonl"):
            stage, decision, reason = row.get("stage"), row.get("decision"), str(row.get("reason"))
            if stage == "fetch" and ": " in reason:
                feed = reason.split(": ", 1)[0]
                seen.add(feed)
                if decision == "in_window":
                    new.add(feed)
            elif stage == "select" and row.get("kept") is True:
                count["selected"] += 1
            elif stage == "promote" and reason in PROMOTE_TRIED:
                count["selected"] += 1  # its drop, if any, has its own row below
            elif (stage, decision) in (("thin_check", "thin_source"), ("summarise", "summary_failed")):
                count[str(decision)] += 1
    return Day(
        day=day,
        stories=_stories(data, day),
        selected=count["selected"],
        thin=count["thin_source"],
        summary_failed=count["summary_failed"],
        usd=_day_usd(data, day),
        feeds_seen=frozenset(seen),
        feeds_new=frozenset(new),
    )


def month_usd(data: Path, today: date) -> float:
    """Every run's model cost from the 1st of today's month to yesterday."""
    return sum(_day_usd(data, today.replace(day=n)) for n in range(1, today.day))


class _DropToken(urllib.request.HTTPRedirectHandler):
    """GitHub sends job logs from another host, which refuses a request that carries our token."""

    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> urllib.request.Request | None:
        out = super().redirect_request(req, fp, code, msg, headers, newurl)
        if out is not None:
            out.remove_header("Authorization")
        return out


def job_log(job_id: int) -> str:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{guard_cli.repo()}/actions/jobs/{job_id}/logs",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"},
    )
    with urllib.request.build_opener(_DropToken).open(req, timeout=30) as r:
        return str(r.read().decode("utf-8", errors="replace"))


def failed_tests(log: str) -> list[str]:
    """Names of the failed tests in one CI job log (pytest, Vitest and Playwright), each once, in order."""
    names: dict[str, None] = {}
    for raw in log.splitlines():
        line = STAMP.sub("", ANSI.sub("", raw))
        for pattern in FAILED_TEST:
            if m := pattern.match(line):
                names[m.group(1).strip()] = None
    return list(names)


def _feeds() -> tuple[str, ...]:
    names = [next(g for g in m.groups() if g is not None) for m in FEED_NAME.finditer(SOURCES.read_text("utf-8"))]
    if not names:
        raise ValueError(f"no feeds found in {SOURCES}")
    return tuple(re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-") for n in names)


def _live_jobs(run: dict[str, object]) -> dict[str, dict[str, object]]:
    """The run's `build` and `publish` jobs that ran, by name; none in a dry run or while DAILY_LIVE is off."""
    jobs = guard_cli.pages(f"actions/runs/{run['id']}/jobs", key="jobs", limit=1)
    return {str(j["name"]): j for j in jobs
            if j.get("name") in ("build", "publish") and j.get("conclusion") != "skipped"}


def _deployed_at(job: dict[str, object]) -> datetime | None:
    steps = job.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if step.get("name") == DEPLOY_STEP and step.get("conclusion") == "success":
            return time_of(step["completed_at"])
    return None


def _with_runs(day: Day, runs: list[dict[str, object]]) -> Day:
    """`day` with its first run's start and its first successful deploy. `runs`: `daily` on main, oldest first."""
    for run in runs:
        created = time_of(run["created_at"])
        if created.astimezone(IST).date() != day.day:
            continue
        try:
            jobs = _live_jobs(run)
        except Exception:  # it may have been the one that deployed
            return day
        if not jobs:
            continue
        if day.started is None:
            day = replace(day, event=str(run.get("event")), started=created)
        if live := _deployed_at(jobs.get("publish", {})):
            return replace(day, live_at=live)
    return day


def _days(data: Path, today: date) -> tuple[Day, ...]:
    if not (data / "runs").is_dir():
        raise FileNotFoundError(data / "runs")
    week = [today - timedelta(days=n) for n in range(7, 0, -1)]
    runs = read_or_none("daily runs", lambda: runs_before("actions/workflows/daily.yml/runs?branch=main", today)) or []
    runs.sort(key=lambda r: str(r["created_at"]))
    return tuple(_with_runs(day_from_disk(data, d), runs) for d in week)


def _ours(run: dict[str, object]) -> bool:
    head = run.get("head_repository")  # null once a fork is deleted
    return isinstance(head, dict) and head.get("full_name") == guard_cli.repo()


def runs_before(path: str, today: date, days: int = 7) -> list[dict[str, object]]:
    """The runs created in the `days` IST days before `today`, never a fork's: its log is a stranger's text,
    and GitHub's `branch=main` also returns pull request runs from a fork's own `main`."""
    start = datetime.combine(today - timedelta(days=days), datetime.min.time(), IST)
    end = datetime.combine(today, datetime.min.time(), IST)
    # GitHub filters by UTC date here; the exact IST edges are cut below.
    sep = "&" if "?" in path else "?"
    span = f"{start.astimezone(UTC):%Y-%m-%d}..{end.astimezone(UTC):%Y-%m-%d}"
    runs = guard_cli.pages(f"{path}{sep}created={span}", key="workflow_runs", limit=10)
    return [r for r in runs if _ours(r) and start <= time_of(r.get("created_at")) < end]


def _main_runs(today: date) -> tuple[Run, ...]:
    return tuple(
        Run(str(r.get("name")), time_of(r["created_at"]), str(r["conclusion"]), str(r.get("html_url")))
        for r in runs_before("actions/runs?branch=main", today)
        if r.get("status") == "completed" and r.get("conclusion")
    )


def _starts(workflow: str) -> tuple[datetime, ...]:
    runs = guard_cli.pages(
        f"actions/workflows/{workflow}/runs?event=workflow_dispatch", key="workflow_runs", limit=10
    )
    return tuple(time_of(r["created_at"]) for r in runs if r.get("event", "workflow_dispatch") == "workflow_dispatch")


def failed_jobs(jobs_path: str) -> list[dict[str, object]]:
    return [j for j in guard_cli.pages(jobs_path, key="jobs", limit=2) if j.get("conclusion") in BAD]


def tests_of(job: dict[str, object]) -> list[str]:
    """The failed tests a `ci` job's log names; none when the log can't be read."""
    try:
        return failed_tests(job_log(int(str(job["id"]))))
    except Exception:
        return []


def flaky_tests(today: date, days: int = 7) -> list[tuple[str, dict[str, object]]]:
    """Each time a test failed and then passed on the same commit: its name and the `ci` run."""
    runs = runs_before("actions/workflows/ci.yml/runs", today, days)
    passed = {(r.get("head_sha"), r.get("event")) for r in runs if r.get("conclusion") == "success"}
    out: list[tuple[str, dict[str, object]]] = []
    for run in runs:
        paths = []
        if run.get("conclusion") == "success":
            last = int(str(run.get("run_attempt") or 1))
            paths = [f"actions/runs/{run['id']}/attempts/{n}/jobs" for n in range(1, last)]
        elif run.get("conclusion") in BAD and (run.get("head_sha"), run.get("event")) in passed:
            paths = [f"actions/runs/{run['id']}/jobs"]
        for path in paths:
            for job in failed_jobs(path):
                out += [(name, run) for name in tests_of(job) or [f"{job.get('name')} (test not named)"]]
    return out


def read_or_none[T](what: str, read: Callable[[], T]) -> T | None:
    try:
        return read()
    except Exception as e:
        print(f"health: couldn't read {what} ({type(e).__name__})", file=sys.stderr)
        return None


def gather(now: datetime, data: Path) -> Facts:
    """Every fact, each read on its own: one that fails is None."""
    today = now.astimezone(IST).date()
    has_data = (data / "runs").is_dir()
    return Facts(
        today=today,
        days=read_or_none("the week's editions", lambda: _days(data, today)),
        month_usd=read_or_none("the month's cost", lambda: month_usd(data, today)) if has_data else None,
        feeds=read_or_none("the feed list", _feeds),
        runs=read_or_none("runs on main", lambda: _main_runs(today)),
        morning_starts=read_or_none("morning runs", lambda: _starts("morning.yml")),
        digest_starts=read_or_none("digest runs", lambda: _starts("digest.yml")),
        workflows=read_or_none(
            "workflow states",
            lambda: {str(w["name"]): str(w["state"])
                     for w in guard_cli.pages("actions/workflows", key="workflows", limit=2)},
        ),
        flaky=read_or_none("flaky tests", lambda: dict(Counter(name for name, _ in flaky_tests(today)))),
    )


def not_built(now: datetime, error: Exception) -> str:
    """What the digest carries when the section can't be built; the marker shows it was posted."""
    today = now.astimezone(IST).date()
    return f"{marker(today)}\nHealth: couldn't be built ({type(error).__name__}). Check the digest run."


def report(now: datetime, data: Path) -> str:
    """The section for `now`'s IST date; never raises."""
    try:
        return section(checks(gather(now, data), load_config(CONFIG)), now.astimezone(IST).date())
    except Exception as e:
        return not_built(now, e)


def posted(now: datetime) -> int:
    """Prints whether yesterday's report was posted; the exit code."""
    today = now.astimezone(IST).date()
    monday = today - timedelta(days=1)
    if today.isoweekday() != 2 or monday < date.fromisoformat(load_config(CONFIG)["report"]["first"]):
        print("nothing due")
        return 0
    since = datetime.combine(monday, datetime.min.time(), IST).astimezone(UTC)
    try:
        number = int(ISSUE_FILE.read_text("utf-8").strip())
        comments = guard_cli.pages(f"issues/{number}/comments?since={since:%Y-%m-%dT%H:%M:%SZ}")
    except Exception:
        print(f"health-report-unknown {monday}")
        return 1
    for c in comments:
        user = c.get("user")
        if isinstance(user, dict) and user.get("login") == BOT and marker(monday) in str(c.get("body")):
            print(f"ok {monday}")
            return 0
    print(f"health-report-missing {monday}")
    return 1


def main(argv: list[str]) -> int:
    if argv != ["posted"]:
        print("usage: python -m ops.health_cli posted", file=sys.stderr)
        return 2
    return posted(datetime.now(UTC))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
