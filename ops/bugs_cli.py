"""Reads failures, files draft bug issues and writes the digest's Bugs section (issue O10).
Contract: ops/README.md, "Bug stream (issue O10)"."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from ops import bugs, guard_cli, health_cli
from ops.bugs import Bug, Case, Merged
from ops.health import BAD, IST, load_config
from ops.health_cli import time_of

BOT = "github-actions[bot]"
MARKER = re.compile(r"<!-- bug:([0-9a-f]{16}) -->")
JUST_EXITED = re.compile(r"Process completed with exit code \d+\.?")
RUN_STARTS = time(5, 7)
COMMIT = re.compile(r"^run (\d{4}-\d{2}-\d{2}) data/runs/\1/v\d+/ \(\w+, run (\d+)/\d+\)")


def _days(today: date, days: int) -> Iterator[date]:
    return (today - timedelta(days=n) for n in range(days, 0, -1))


def _first_runs(since: datetime) -> dict[date, str]:
    """The id of each day's first run that committed to the data branch."""
    out: dict[date, str] = {}
    for item in guard_cli.pages(f"commits?sha=data&since={since.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}", limit=3):
        commit = item.get("commit")
        m = COMMIT.match(str(commit.get("message"))) if isinstance(commit, dict) else None
        if m:  # newest first, so the last one written is the day's first
            out[date.fromisoformat(m[1])] = m[2]
    return out


def summary_cases(data: Path, today: date, days: int) -> list[Case]:
    """Failed summaries in the run logs of the `days` IST days before `today`."""
    if not (data / "runs").is_dir():
        raise FileNotFoundError(data / "runs")
    since = datetime.combine(today - timedelta(days=days), time(), IST)
    first_runs = health_cli.read_or_none("the runs behind the editions", lambda: _first_runs(since)) or {}
    home = f"https://github.com/{guard_cli.repo()}"
    out: list[Case] = []
    for day in _days(today, days):
        folder = f"runs/{day.isoformat()}"
        url = f"{home}/tree/data/{folder}"
        if day in first_runs:
            url = f"{home}/actions/runs/{first_runs[day]}"
        for version in health_cli.versions_of(data / folder):
            for row in health_cli.rows_of(version / "log.jsonl"):
                if row.get("stage") == "summarise" and row.get("decision") == "summary_failed":
                    why = str(row.get("reason")).rpartition("failed twice: ")[2]
                    out.append(Case(bugs.signature("summarise", why), datetime.combine(day, RUN_STARTS, IST), url))
    return out


def _job_signature(run: dict[str, object], job: dict[str, object]) -> str:
    steps = job.get("steps")
    failed = [s for s in steps if s.get("conclusion") in BAD] if isinstance(steps, list) else []
    step = " / ".join(str(p) for p in (run.get("name"), job.get("name"), *(s.get("name") for s in failed[:1])))
    notes = [str(n.get("message")) for n in guard_cli.pages(f"check-runs/{job['id']}/annotations", limit=1)
             if n.get("annotation_level") == "failure"]
    telling = [n for n in notes if not JUST_EXITED.fullmatch(n.strip())]
    return bugs.signature(step, (telling or notes or [str(job.get("conclusion"))])[0])


def run_cases(today: date, days: int) -> list[Case]:
    """Failed runs on main."""
    out: list[Case] = []
    # Asked for by conclusion: every run on main in 21 days is more than GitHub lists (1,000).
    failed = [r for bad in BAD for r in health_cli.runs_before(f"actions/runs?branch=main&status={bad}", today, days)]
    for run in failed:
        if run.get("conclusion") not in BAD or run.get("name") == "guard":
            continue
        signatures: list[str] = []
        jobs = health_cli.failed_jobs(f"actions/runs/{run['id']}/jobs")
        for job in jobs:
            tests = health_cli.tests_of(job) if run.get("name") == "ci" else []
            signatures += [bugs.signature(f"ci test {t}", "") for t in tests] or [_job_signature(run, job)]
        if not jobs:  # it never started, for example a broken workflow file
            signatures = [bugs.signature(str(run.get("name")), str(run.get("conclusion")))]
        out += [Case(s, time_of(run["created_at"]), str(run.get("html_url"))) for s in signatures]
    return out


def flaky_cases(today: date, days: int) -> list[Case]:
    return [
        Case(bugs.signature(f"flaky test {name}", ""), time_of(run["created_at"]), str(run.get("html_url")))
        for name, run in health_cli.flaky_tests(today, days)
    ]


def _login(item: dict[str, object]) -> str:
    user = item.get("user")
    return str(user.get("login")) if isinstance(user, dict) else ""


def _to_bug(item: dict[str, object], labelled: bool) -> Bug:
    title = str(item.get("title"))
    marker = MARKER.search(str(item.get("body"))) if labelled and _login(item) == BOT else None
    closed = item.get("closed_at")
    return Bug(
        number=int(str(item["number"])),
        id=bugs.bug_id(title) if labelled else None,
        title=title,
        url=str(item.get("html_url")),
        open=item.get("state") == "open",
        created=time_of(item["created_at"]),
        closed=time_of(closed) if closed else None,
        key=marker[1] if marker else None,
    )


def known_bugs() -> list[Bug]:
    owner = guard_cli.repo().split("/")[0]
    labelled = [i for i in guard_cli.pages("issues?labels=bug&state=all") if "pull_request" not in i]
    seen = {i["number"] for i in labelled}
    reports = [
        i for i in guard_cli.pages(f"issues?creator={owner}&state=all")
        if "pull_request" not in i and i["number"] not in seen
        and _login(i) == owner and str(i.get("title")).startswith("App problem:")
    ]
    return [_to_bug(i, True) for i in labelled] + [_to_bug(i, False) for i in reports]


def merges(today: date, days: int) -> list[Merged]:
    start = datetime.combine(today - timedelta(days=days), time(), IST)
    end = datetime.combine(today, time(), IST)
    prs = guard_cli.pages("pulls?state=closed&base=main&sort=updated&direction=desc", limit=10)
    return [
        Merged(int(str(p["number"])), str(p.get("title")), str(p.get("html_url")), at)
        for p in prs
        if p.get("merged_at") and start <= (at := time_of(p["merged_at"])) < end
    ]


def run(now: datetime, data: Path) -> str:
    """Files the new bugs and returns the section."""
    today = now.astimezone(IST).date()
    config = load_config(health_cli.CONFIG)
    days = int(config["bugs"]["lookback_days"])
    unread: list[str] = []

    def read[T](what: str, found: T | None) -> T | None:
        if found is None:
            unread.append(what)
        return found

    get = health_cli.read_or_none
    cases = [
        *(read("run logs", get("run logs", lambda: summary_cases(data, today, days))) or []),
        *(read("failed runs", get("failed runs", lambda: run_cases(today, days))) or []),
        *(read("flaky tests", get("flaky tests", lambda: flaky_cases(today, days))) or []),
    ]
    # One day more, because a draft names the merges from the day before the first case.
    merged = read("merges", get("merges", lambda: merges(today, days + 1)))
    known = read("known bugs", get("known bugs", known_bugs))
    if known is None:  # every signature would look new
        found = bugs.find(cases, [], merged or [], today, config)
        return bugs.section(bugs.Findings(regressions=found.regressions, open_count=None), [], unread, today)

    number = bugs.next_number(known)
    for new in bugs.find(cases, known, merged or [], today, config).to_file:
        title, body = bugs.draft(number, new.signature, cases, merged)
        try:
            made = guard_cli.api("issues", "POST", {"title": title, "body": body, "labels": ["bug"]})
            assert isinstance(made, dict)
        except Exception as e:
            print(f"bugs: couldn't open {title!r} ({type(e).__name__})")
            continue
        known.append(Bug(int(str(made["number"])), f"B{number}", title, str(made.get("html_url")), True, now,
                         key=bugs.key(new.signature)))
        number += 1

    week = datetime.combine(today - timedelta(days=7), time(), IST)
    counts = Counter(bugs.key(c.signature) for c in cases if c.at >= week)
    filed = [(b, counts[b.key]) for b in known if b.key and b.created.astimezone(IST).date() == today]
    return bugs.section(bugs.find(cases, known, merged or [], today, config), filed, unread, today)
