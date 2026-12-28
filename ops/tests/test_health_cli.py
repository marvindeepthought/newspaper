"""O9-1 and O9-2: reading the facts, the report, the missing-report check and the digest's Monday (Role: test-author).

Contract: ops/README.md, "Weekly Health section (issue O9)". GitHub is a fake behind `guard_cli.api` and
`guard_cli.pages`; job logs come from a replaced `health_cli.job_log`. The `data` branch is a small made-up folder.
As in daily.yml, every run commits to the data branch, whether it published or not: commits prove nothing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from ops import digest_cli, guard_cli, health_cli
from ops.health import Day, Facts, Result, checks, load_config
from pipeline.sources import load_sources

ROOT = Path(__file__).resolve().parents[2]
BOT = "github-actions[bot]"
TODAY = date(2027, 1, 4)
NOW = datetime(2027, 1, 4, 1, 27, tzinfo=UTC)  # Monday 06:57 IST
WEEK = [TODAY - timedelta(days=n) for n in range(7, 0, -1)]  # 28 Dec to 3 Jan
MARKER = "<!-- health:2027-W01 -->"
DEPLOY = "Deploy to production"  # the step in daily.yml's publish job
Json = dict[str, Any]
# The contract adds `data` to digest_cli.build; Any, so mypy accepts this file before and after the build.
build: Any = digest_cli.build


# ================================================================ a made-up data folder


def write_lines(path: Path, rows: list[Json]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def edition(data: Path, day: date, version: int, stories: int) -> None:
    path = data / "editions" / f"{day}.v{version}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"date": str(day), "version": version, "stories": [{"id": f"s{n}"} for n in range(stories)]}
    path.write_text(json.dumps(body), encoding="utf-8")


def row(stage: str, decision: str, reason: str = "", kept: bool = False) -> Json:
    return {"stage": stage, "id": "x", "topic": None, "score": None, "kept": kept, "decision": decision,
            "reason": reason}


def log(data: Path, day: date, version: int, rows: list[Json]) -> None:
    write_lines(data / "runs" / str(day) / f"v{version}" / "log.jsonl", rows)


def cost(data: Path, day: date, version: int, *usd: float) -> None:
    write_lines(data / "runs" / str(day) / f"v{version}" / "cost.jsonl",
                [{"stage": "score", "model": "m", "usd": u, "at": f"{day}T00:10:00Z"} for u in usd])


def small_day(data: Path, day: date, stories: int = 18) -> None:
    edition(data, day, 1, stories)
    log(data, day, 1, [row("fetch", "in_window", "bbc-world: published x", kept=True),
                       *[row("select", "kept", kept=True)] * 4, row("thin_check", "thin_source", "9 words")])
    cost(data, day, 1, 0.125)


# ================================================================ a fake GitHub


def parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def inside(stamp: str, spec: str) -> bool:
    """GitHub's `created` filter: `a..b`, `>=a`, `<b`, or one day."""
    def low(s: str) -> datetime:
        return parse(s if "T" in s else s + "T00:00:00Z")

    def high(s: str) -> datetime:
        return parse(s if "T" in s else s + "T23:59:59Z")

    t = parse(stamp)
    tests: dict[str, Callable[[str], bool]] = {
        ">=": lambda s: t >= low(s), "<=": lambda s: t <= high(s),
        ">": lambda s: t > high(s), "<": lambda s: t < low(s)}
    if ".." in spec:
        a, b = spec.split("..")
        return (a == "*" or t >= low(a)) and (b == "*" or t <= high(b))
    for op, ok in tests.items():
        if spec.startswith(op):
            return ok(spec[len(op):])
    return low(spec) <= t <= high(spec)


def ci_job(id: int, name: str, conclusion: str, attempt: int = 1) -> Json:
    return {"id": id, "name": name, "conclusion": conclusion, "status": "completed", "run_attempt": attempt}


class GitHub:
    """Serves the paths the contract names, with GitHub's filters and paging. Other paths raise and are noted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runs: list[Json] = []
        self.commits: list[Json] = []  # newest first
        self.jobs: dict[int, list[Json]] = {}  # run id -> jobs of every attempt
        self.logs: dict[int, str] = {}
        self.workflows: list[Json] = []
        self.comments: list[Json] = []
        self.pulls: list[Json] = []
        self.broken: list[str] = []  # path prefixes that fail
        self.unknown: list[str] = []
        self.posted: list[str] = []
        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        real_pages = guard_cli.pages  # it calls guard_cli.api, which is this fake
        monkeypatch.setattr(guard_cli, "api", self.api)
        monkeypatch.setattr(guard_cli, "pages", real_pages)
        monkeypatch.setattr(health_cli, "job_log", self.job_log, raising=False)

    def run(self, id: int, name: str, created: str, conclusion: str | None = "success", **more: Any) -> None:
        self.runs.append({
            "id": id, "name": name, "path": f".github/workflows/{name}.yml", "event": "push", "head_branch": "main",
            "head_sha": f"{id:040x}", "status": "completed" if conclusion else "in_progress",
            "conclusion": conclusion, "run_attempt": 1, "created_at": created, "run_started_at": created,
            "updated_at": created, "html_url": f"https://github.com/o/r/actions/runs/{id}",
            "head_repository": {"full_name": "o/r"}, **more})

    def daily(self, id: int, created: str, deploy: str, ended: str, *, build: str = "success", publish: str = "success",
              **more: Any) -> None:
        """A `daily` run; replaces an earlier one with this id. `deploy`: how the step ended, at `ended`. The run
        itself ends 30 seconds later, as its `publish` job did. `build` and `publish`: how each job ended; daily.yml
        skips both in a dry run and while DAILY_LIVE is off, and `publish` when `build` failed."""
        self.runs = [r for r in self.runs if r["id"] != id]
        after = f"{parse(ended) + timedelta(seconds=30):%Y-%m-%dT%H:%M:%SZ}"
        ran = build if build != "success" else publish
        self.run(id, "daily", created, **{"conclusion": "success" if ran == "skipped" else ran,
                                          "event": "workflow_dispatch", "updated_at": after, **more})
        steps = [("Run the pipeline", "success"), ("Commit the run to the data branch", "success"),
                 (DEPLOY, deploy), ("Summary", "success")]
        self.jobs[id] = [ci_job(id * 10, "build", build), {
            **ci_job(id * 10 + 1, "publish", publish), "steps": [] if publish == "skipped" else [
                {"number": n, "name": name, "status": "completed", "conclusion": how, "started_at": created,
                 "completed_at": ended} for n, (name, how) in enumerate(steps, 1)]}]

    def job_log(self, job_id: Any) -> str:
        return self.logs[int(job_id)]

    def api(self, path: str, method: str = "GET", body: dict[str, object] | None = None) -> object:
        parts = urlsplit(path)
        where, q = parts.path, {k: v[-1] for k, v in parse_qs(parts.query).items()}
        if any(where.startswith(b) for b in self.broken):
            raise OSError(f"HTTP 502 for {where}")
        if method == "POST":
            assert body is not None and where == f"issues/{digest_cli.issue_number()}/comments", path
            self.posted.append(str(body["body"]))
            return {}

        def page(items: list[Json], key: str | None = None) -> object:
            size, n = int(q.get("per_page", "30")), int(q.get("page", "1"))
            cut = items[(n - 1) * size : n * size]
            return {"total_count": len(items), key: cut} if key else cut

        if m := re.fullmatch(r"actions/(?:workflows/([\w-]+)\.yml/)?runs", where):
            hits = [r for r in self.runs if m[1] in (None, r["name"]) and self.matches(r, q)]
            hits.sort(key=lambda r: str(r["created_at"]), reverse=True)
            return page(hits[:1000], "workflow_runs")  # GitHub lists no more than 1,000
        if m := re.fullmatch(r"actions/runs/(\d+)(?:/attempts/(\d+))?", where):
            return next(r for r in self.runs if r["id"] == int(m[1]))
        if m := re.fullmatch(r"actions/runs/(\d+)(?:/attempts/(\d+))?/jobs", where):
            jobs = self.jobs.get(int(m[1]), [])
            if m[2]:
                jobs = [j for j in jobs if j["run_attempt"] == int(m[2])]
            elif q.get("filter", "latest") == "latest" and jobs:
                jobs = [j for j in jobs if j["run_attempt"] == max(x["run_attempt"] for x in jobs)]
            return page(jobs, "jobs")
        if where == "actions/workflows":
            return page(self.workflows, "workflows")
        if where == "commits":
            assert q.get("sha") in ("data", "refs/heads/data"), path
            hits = [c for c in self.commits
                    if any(f.startswith(q.get("path", "").rstrip("/")) for f in c["files"])
                    and ("since" not in q or parse(c["commit"]["committer"]["date"]) >= parse(q["since"]))
                    and ("until" not in q or parse(c["commit"]["committer"]["date"]) <= parse(q["until"]))]
            return page(hits)
        if where == f"issues/{digest_cli.issue_number()}/comments":
            return page([c for c in self.comments if "since" not in q or parse(c["updated_at"]) >= parse(q["since"])])
        if where == "pulls":
            return page([p for p in self.pulls if q.get("state") == "closed"])
        self.unknown.append(path)
        raise AssertionError(f"the fake GitHub doesn't know {path}")

    @staticmethod
    def matches(r: Json, q: dict[str, str]) -> bool:
        return (
            q.get("branch") in (None, r["head_branch"])
            and q.get("event") in (None, r["event"])
            and q.get("head_sha") in (None, r["head_sha"])
            and q.get("status") in (None, r["status"], r["conclusion"])
            and ("created" not in q or inside(r["created_at"], q["created"]))
        )


def commit_all(data: Path, gh: GitHub, commits: list[tuple[str, str, str]]) -> None:
    """`commits` as (message, date, path), oldest first: into the folder's own history and the fake API."""
    base = ["git", "-C", str(data), "-c", "user.name=t", "-c", "user.email=t@example.test",
            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(["git", "init", "-q", "-b", "data", str(data)], check=True, capture_output=True)
    for n, (message, when, path) in enumerate(commits):
        subprocess.run([*base, "commit", "-q", "--allow-empty", "-m", message], check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
        gh.commits.insert(0, {"sha": f"{n + 1:040x}", "files": [path], "commit": {
            "message": message, "committer": {"date": when}, "author": {"date": when}}})


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    return GitHub(monkeypatch)


@pytest.fixture
def data(tmp_path: Path, gh: GitHub) -> Path:
    """A good week: one edition a day, each published by a dispatched daily run."""
    folder = tmp_path / "data"
    folder.mkdir()
    commits = []
    for n, day in enumerate(WEEK):
        small_day(folder, day)
        utc = day - timedelta(days=1)  # 05:07 IST is 23:37 UTC the day before
        gh.daily(100 + n, f"{utc}T23:37:05Z", "success", f"{day}T00:09:00Z")
        gh.run(200 + n, "morning", f"{day}T01:27:04Z", event="workflow_dispatch")
        gh.run(300 + n, "digest", f"{day}T01:27:06Z", event="workflow_dispatch")
        commits.append((f"run {day} data/runs/{day}/v1/ (workflow_dispatch, run {100 + n}/1)", f"{day}T00:05:00Z",
                        f"runs/{day}/v1/log.jsonl"))
    commit_all(folder, gh, commits)
    gh.workflows = [{"id": 1, "name": "ci", "path": ".github/workflows/ci.yml", "state": "active"},
                    {"id": 2, "name": "watchdog", "path": ".github/workflows/watchdog.yml",
                     "state": "disabled_inactivity"}]
    return folder


def gather(gh: GitHub, data: Path, now: datetime = NOW) -> Facts:
    got = health_cli.gather(now, data)
    assert not gh.unknown, f"paths outside this fake: {gh.unknown}"
    return got


def day_of(f: Facts, day: date) -> Day:
    assert f.days is not None
    return next(d for d in f.days if d.day == day)


# ================================================================ the data folder


def test_o9_1_day_from_disk_counts_the_latest_edition_and_every_versions_log(tmp_path: Path) -> None:
    day = date(2027, 1, 3)
    for version, stories in ((1, 4), (2, 9), (10, 16)):
        edition(tmp_path, day, version, stories)
    edition(tmp_path, date(2027, 1, 2), 11, 3)
    log(tmp_path, day, 1, [
        row("fetch", "in_window", "bbc-world: published 2027-01-02T20:00:00+00:00", kept=True),
        row("fetch", "out_of_window", "ars-technica: no readable publish date"),
        row("score", "dropped", "low"),
        *[row("select", "kept", kept=True)] * 5,
        *[row("select", "cap")] * 3,
        *[row("thin_check", "thin_source", "12 words of source text, under 40 (RSS text only)")] * 2,
        row("summarise", "summary_failed", "bad reply"),
        row("promote", "promoted", "promoted", kept=True),
        *[row("promote", "reserve_unused", "thin_source")] * 2,
        row("promote", "reserve_unused", "summary_failed"),
        row("promote", "reserve_unused", "topic_cap"),
        row("promote", "reserve_unused", "not_needed"),
    ])
    log(tmp_path, day, 2, [row("select", "kept", kept=True), row("thin_check", "thin_source", "3 words"),
                           row("fetch", "in_window", "livemint-news: published x", kept=True)])
    cost(tmp_path, day, 1, 0.25, 0.125)
    cost(tmp_path, day, 2, 0.5)
    got = health_cli.day_from_disk(tmp_path, day)
    assert got == Day(
        day=day, stories=16, selected=5 + 4 + 1, thin=2 + 1, summary_failed=1, usd=0.875,
        feeds_seen=frozenset({"bbc-world", "ars-technica", "livemint-news"}),
        feeds_new=frozenset({"bbc-world", "livemint-news"}))


@pytest.mark.parametrize(
    ("stage", "decision", "thin", "failed"),
    [("thin_check", "thin_source", 1, 0), ("summarise", "summary_failed", 0, 1)],
)
def test_o9_1_a_backup_story_that_was_dropped_counts_once(
    tmp_path: Path, stage: str, decision: str, thin: int, failed: int
) -> None:
    day = date(2027, 1, 3)
    log(tmp_path, day, 1, [row(stage, decision, "why"), row("promote", "reserve_unused", decision)])
    got = health_cli.day_from_disk(tmp_path, day)
    assert (got.selected, got.thin, got.summary_failed) == (1, thin, failed)


def test_o9_1_day_from_disk_without_an_edition_or_a_run(tmp_path: Path) -> None:
    day = date(2027, 1, 3)
    cost(tmp_path, day, 1, 0.25)
    assert health_cli.day_from_disk(tmp_path, day) == Day(day=day, usd=0.25)
    assert health_cli.day_from_disk(tmp_path, date(2027, 1, 2)) == Day(day=date(2027, 1, 2))


def test_o9_1_month_usd_runs_from_the_1st_to_yesterday(tmp_path: Path) -> None:
    cost(tmp_path, date(2026, 12, 31), 1, 16.0)
    cost(tmp_path, date(2027, 1, 1), 1, 1.0, 0.5)
    cost(tmp_path, date(2027, 1, 1), 2, 0.25)
    cost(tmp_path, date(2027, 1, 3), 1, 2.0)
    cost(tmp_path, date(2027, 1, 4), 1, 8.0)
    (tmp_path / "runs" / "feed-health.json").write_text("{}", encoding="utf-8")
    assert health_cli.month_usd(tmp_path, TODAY) == 3.75
    assert health_cli.month_usd(tmp_path, date(2027, 1, 2)) == 1.75
    assert health_cli.month_usd(tmp_path, date(2027, 1, 1)) == 0.0, "nothing yet on the 1st"


# ================================================================ failed_tests

PYTEST_LOG = """\
2026-12-30T05:00:01.1234567Z ##[group]Run python -m pytest
2026-12-30T05:00:09.1234567Z ops/tests/test_a.py ..F.                      [ 50%]
2026-12-30T05:00:09.1234567Z =================================== FAILURES ===================================
2026-12-30T05:00:09.1234567Z _________________________________ test_wobbly __________________________________
2026-12-30T05:00:09.1234567Z E       assert 1 == 2
2026-12-30T05:00:09.1234567Z =========================== short test summary info ============================
2026-12-30T05:00:09.1234567Z FAILED ops/tests/test_a.py::test_wobbly - assert 1 == 2
2026-12-30T05:00:09.1234567Z FAILED pipeline/tests/test_b.py::test_other[case-1] - ValueError: no
2026-12-30T05:00:09.1234567Z ======================== 2 failed, 98 passed in 3.21s =========================
"""
VITEST_LOG = """\
2026-12-30T05:00:01.1234567Z  \u2713 tests/fine.test.ts (3 tests) 4ms
2026-12-30T05:00:01.1234567Z  \u276f tests/deck.test.ts (2 tests | 1 failed) 12ms
2026-12-30T05:00:02.1234567Z \u23af\u23af\u23af\u23af Failed Tests 1 \u23af\u23af\u23af\u23af
2026-12-30T05:00:02.1234567Z \x1b[41m\x1b[1m FAIL \x1b[22m\x1b[49m tests/deck.test.ts > deck > turns the page
2026-12-30T05:00:02.1234567Z AssertionError: expected 1 to be 2
2026-12-30T05:00:02.1234567Z       Tests  1 failed | 4 passed (5)
"""
PLAYWRIGHT_LOG = """\
2026-12-30T05:00:01.1234567Z Running 3 tests using 1 worker
2026-12-30T05:00:02Z   1) [webkit] \u203a tests/e2e/deck.spec.ts:12:3 \u203a deck \u203a opens offline \u2500\u2500
2026-12-30T05:00:02.1234567Z     Error: expect(locator).toBeVisible() failed
2026-12-30T05:00:03.1234567Z   1 failed
2026-12-30T05:00:03Z     [webkit] \u203a tests/e2e/deck.spec.ts:12:3 \u203a deck \u203a opens offline \u2500\u2500
2026-12-30T05:00:03.1234567Z   2 passed (4.0s)
"""


def test_o9_1_failed_tests_pytest() -> None:
    assert health_cli.failed_tests(PYTEST_LOG) == [
        "ops/tests/test_a.py::test_wobbly", "pipeline/tests/test_b.py::test_other[case-1]"]


@pytest.mark.parametrize(
    ("text", "parts"),
    [(VITEST_LOG, ("tests/deck.test.ts", "turns the page")),
     (PLAYWRIGHT_LOG, ("tests/e2e/deck.spec.ts", "opens offline"))],
    ids=["vitest", "playwright"],
)
def test_o9_1_failed_tests_app_tests_are_named_once_and_cleanly(text: str, parts: tuple[str, ...]) -> None:
    got = health_cli.failed_tests(text)
    assert len(got) == 1, got
    assert all(p in got[0] for p in parts)
    assert "\x1b" not in got[0] and "\u2500" not in got[0] and "2026-12-30" not in got[0], got


def test_o9_1_failed_tests_repeats_once_in_order_and_none_when_all_pass() -> None:
    got = health_cli.failed_tests(PLAYWRIGHT_LOG + PYTEST_LOG + PYTEST_LOG)
    assert len(got) == 3 and "deck.spec.ts" in got[0] and got[1].endswith("::test_wobbly")
    assert health_cli.failed_tests("2026-12-30T05:00:09Z ===== 98 passed in 3.21s =====\n") == []


# ================================================================ gather


def test_o9_1_gather_covers_the_seven_ist_days_before_today(gh: GitHub, data: Path) -> None:
    edition(data, TODAY, 1, 5)
    got = gather(gh, data)
    assert got.today == TODAY and got.days is not None
    assert [d.day for d in got.days] == WEEK
    assert {d.stories for d in got.days} == {18}
    assert got.month_usd == 0.375


@pytest.mark.parametrize(
    ("now", "today"),
    [(datetime(2027, 1, 3, 18, 29, tzinfo=UTC), date(2027, 1, 3)), (datetime(2027, 1, 3, 18, 30, tzinfo=UTC), TODAY),
     (datetime(2027, 1, 4, 18, 29, tzinfo=UTC), TODAY)],
)
def test_o9_1_gather_today_is_the_ist_date(gh: GitHub, data: Path, now: datetime, today: date) -> None:
    got = gather(gh, data, now)
    assert got.today == today and got.days is not None
    assert got.days[-1].day == today - timedelta(days=1)


# 1 Jan: run 104 started at 05:07 IST, 23:37:05 UTC on 31 Dec. Its commit is on the data branch whatever it did.
NEW_YEAR = date(2027, 1, 1)
FIRST = "2026-12-31T23:37:05Z"
STARTED = datetime(2026, 12, 31, 23, 37, 5, tzinfo=UTC)


def result(f: Facts, id: str) -> Result:
    return next(r for r in checks(f, load_config(ROOT / "config" / "health.toml")) if r.id == id)


def test_o9_1_gather_a_day_is_live_when_its_deploy_step_ends(gh: GitHub, data: Path) -> None:
    got = gather(gh, data)
    for day in WEEK:
        d = day_of(got, day)
        before = day - timedelta(days=1)
        assert d.event == "workflow_dispatch"
        assert d.started == datetime(before.year, before.month, before.day, 23, 37, 5, tzinfo=UTC)
        assert d.live_at == datetime(day.year, day.month, day.day, 0, 9, tzinfo=UTC), "the step's end, not the run's"
    assert result(got, "on_time").status == result(got, "worker_start").status == "ok"


def test_o9_1_gather_a_failed_first_run_makes_the_day_late_though_it_started_on_time(gh: GitHub, data: Path) -> None:
    gh.daily(104, FIRST, "skipped", "2026-12-31T23:52:00Z", publish="failure")
    gh.daily(120, "2027-01-01T03:30:00Z", "success", "2027-01-01T03:55:00Z")  # 09:00 IST
    got = gather(gh, data)
    day = day_of(got, NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED)
    assert day.live_at == datetime(2027, 1, 1, 3, 55, tzinfo=UTC)
    late = result(got, "on_time")
    assert late.status == "recovered" and "1 Jan" in late.text, late
    assert result(got, "worker_start").status == "ok"


def test_o9_1_gather_a_failed_deploy_does_not_make_the_day_live(gh: GitHub, data: Path) -> None:
    gh.daily(104, FIRST, "failure", "2027-01-01T00:09:00Z", publish="failure")
    gh.daily(120, "2027-01-01T00:37:05Z", "success", "2027-01-01T01:45:00Z", event="schedule")  # live at 07:15 IST
    got = gather(gh, data)
    day = day_of(got, NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED), "the first run's, not the one that deployed"
    assert day.live_at == datetime(2027, 1, 1, 1, 45, tzinfo=UTC)
    assert result(got, "on_time").status == "recovered"


def test_o9_1_gather_a_run_that_ended_red_after_a_good_deploy_is_live(gh: GitHub, data: Path) -> None:
    gh.daily(104, FIRST, "success", "2027-01-01T00:12:00Z", publish="failure")  # a thin edition
    gh.daily(120, "2027-01-01T03:30:00Z", "success", "2027-01-01T03:55:00Z")
    got = gather(gh, data)
    assert day_of(got, NEW_YEAR).live_at == datetime(2027, 1, 1, 0, 12, tzinfo=UTC)
    assert result(got, "on_time").status == "ok"


def test_o9_1_gather_the_backup_run_that_skips_its_deploy_changes_nothing(gh: GitHub, data: Path) -> None:
    gh.daily(120, "2027-01-01T00:37:05Z", "skipped", "2027-01-01T00:38:00Z", event="schedule")  # 06:07 IST
    day = day_of(gather(gh, data), NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED)
    assert day.live_at == datetime(2027, 1, 1, 0, 9, tzinfo=UTC)


def test_o9_1_gather_a_dry_run_and_a_branch_run_are_ignored(gh: GitHub, data: Path) -> None:
    # A dry run on main: daily.yml skips both jobs.
    gh.daily(118, "2026-12-31T22:00:00Z", "skipped", "2026-12-31T22:10:00Z", build="skipped", publish="skipped")
    gh.jobs[118].append(ci_job(1182, "dry-run", "success"))
    gh.daily(119, "2026-12-31T22:30:00Z", "success", "2026-12-31T22:40:00Z", head_branch="claude/x")
    day = day_of(gather(gh, data), NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED)
    assert day.live_at == datetime(2027, 1, 1, 0, 9, tzinfo=UTC)


@pytest.mark.parametrize("off", ["dry run", "DAILY_LIVE off"])
def test_o9_1_gather_a_run_that_failed_in_build_is_the_days_start(gh: GitHub, data: Path, off: str) -> None:
    dry = off == "dry run"
    # Neither job ran in this one, so it is no start, though it is the oldest.
    gh.daily(118, "2026-12-31T22:00:00Z", "skipped", "2026-12-31T22:10:00Z", build="skipped", publish="skipped",
             event="workflow_dispatch" if dry else "schedule", conclusion="success" if dry else "skipped")
    gh.jobs[118].append(ci_job(1182, "dry-run", "success" if dry else "skipped"))
    gh.daily(104, FIRST, "skipped", "2026-12-31T23:45:00Z", build="failure", publish="skipped")  # 05:07 IST
    gh.daily(120, "2027-01-01T00:37:05Z", "success", "2027-01-01T01:05:00Z", event="schedule")  # 06:07 IST
    got = gather(gh, data)
    day = day_of(got, NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED)
    assert day.live_at == datetime(2027, 1, 1, 1, 5, tzinfo=UTC)
    assert result(got, "worker_start").status == result(got, "on_time").status == "ok"


@pytest.mark.parametrize("unread", [104, 119])
def test_o9_2_gather_a_run_that_cannot_be_read_before_a_deploy_leaves_the_day_unknown(
    gh: GitHub, data: Path, unread: int
) -> None:
    gh.daily(104, FIRST, "skipped", "2026-12-31T23:52:00Z", publish="failure")
    gh.daily(119, "2027-01-01T00:37:05Z", "skipped", "2027-01-01T00:50:00Z", publish="failure", event="schedule")
    gh.daily(120, "2027-01-01T03:30:00Z", "success", "2027-01-01T03:55:00Z")
    gh.broken = [f"actions/runs/{unread}/jobs"]  # it may have been the one that deployed
    got = gather(gh, data)
    assert (day_of(got, NEW_YEAR).stories, day_of(got, NEW_YEAR).live_at) == (18, None)
    assert day_of(got, WEEK[5]).live_at is not None, "the other days are read"
    assert result(got, "on_time").status == "unknown"


def test_o9_2_gather_a_run_that_cannot_be_read_after_the_deploy_is_ignored(gh: GitHub, data: Path) -> None:
    gh.daily(120, "2027-01-01T00:37:05Z", "skipped", "2027-01-01T00:38:00Z", event="schedule")
    gh.broken = ["actions/runs/120/jobs"]
    got = gather(gh, data)
    assert day_of(got, NEW_YEAR).live_at == datetime(2027, 1, 1, 0, 9, tzinfo=UTC)
    assert result(got, "on_time").status == "ok"


def test_o9_2_gather_an_edition_no_deploy_was_found_for_is_unknown(gh: GitHub, data: Path) -> None:
    gh.daily(104, FIRST, "failure", "2027-01-01T00:09:00Z", publish="failure")
    got = gather(gh, data)
    day = day_of(got, NEW_YEAR)
    assert (day.stories, day.started, day.live_at) == (18, STARTED, None)
    assert result(got, "on_time").status == "unknown"
    assert result(got, "worker_start").status == "ok"


def test_o9_1_gather_finished_runs_on_main_of_the_week(gh: GitHub, data: Path) -> None:
    gh.run(1, "ci", "2026-12-27T18:29:59Z", "failure")  # 23:59:59 IST on 27 Dec
    gh.run(2, "ci", "2026-12-27T18:30:00Z", "failure")  # 00:00 IST on 28 Dec
    gh.run(3, "ci", "2027-01-03T18:29:59Z", "timed_out")
    gh.run(4, "ci", "2027-01-03T18:30:00Z", "failure")  # today
    gh.run(5, "ci", "2027-01-02T05:00:00Z", "failure", head_branch="claude/x", event="pull_request")
    gh.run(6, "ci", "2027-01-02T05:00:00Z", None)
    got = gather(gh, data)
    assert got.runs is not None
    assert sorted((r.created, r.conclusion, r.url) for r in got.runs if r.workflow == "ci") == [
        (datetime(2026, 12, 27, 18, 30, tzinfo=UTC), "failure", "https://github.com/o/r/actions/runs/2"),
        (datetime(2027, 1, 3, 18, 29, 59, tzinfo=UTC), "timed_out", "https://github.com/o/r/actions/runs/3")]
    assert {"daily", "morning", "digest"} <= {r.workflow for r in got.runs}


# GitHub's `branch=main` also lists pull request runs from a fork's own `main`; a deleted fork's run names no repository.
FORKS = pytest.mark.parametrize("head", [{"full_name": "stranger/r"}, None], ids=["fork", "deleted fork"])


@FORKS
def test_o9_1_gather_a_forks_failed_run_on_its_main_is_not_a_failed_run(
    gh: GitHub, data: Path, head: Json | None
) -> None:
    gh.run(1, "ci", "2027-01-01T05:00:00Z")
    gh.run(2, "ci", "2027-01-02T05:00:00Z", "failure", event="pull_request", head_repository=head)
    got = gather(gh, data)
    assert result(got, "failed_runs").status == "ok", result(got, "failed_runs")
    assert got.runs is not None
    assert [r.url for r in got.runs if r.workflow == "ci"] == ["https://github.com/o/r/actions/runs/1"]


@FORKS
def test_o9_1_gather_a_forks_passing_run_does_not_recover_a_failure(
    gh: GitHub, data: Path, head: Json | None
) -> None:
    gh.run(1, "ci", "2027-01-01T05:00:00Z", "failure")
    gh.run(2, "ci", "2027-01-02T05:00:00Z", event="pull_request", head_repository=head)
    got = result(gather(gh, data), "failed_runs")
    assert got.status == "action" and "ci" in got.text, got


@FORKS
def test_o9_1_gather_a_forks_daily_run_is_not_the_days_start(gh: GitHub, data: Path, head: Json | None) -> None:
    gh.daily(118, "2026-12-31T22:00:00Z", "skipped", "2026-12-31T22:10:00Z", publish="failure", event="pull_request",
             head_repository=head)
    got = gather(gh, data)
    day = day_of(got, NEW_YEAR)
    assert (day.event, day.started) == ("workflow_dispatch", STARTED)
    assert result(got, "worker_start").status == "ok"


@FORKS
def test_o9_1_gather_a_forks_daily_run_does_not_make_the_day_live(gh: GitHub, data: Path, head: Json | None) -> None:
    gh.daily(104, FIRST, "failure", "2027-01-01T00:09:00Z", publish="failure")
    gh.daily(119, "2027-01-01T00:20:00Z", "success", "2027-01-01T00:40:00Z", event="pull_request",
             head_repository=head)
    gh.daily(120, "2027-01-01T03:30:00Z", "success", "2027-01-01T03:55:00Z")  # 09:00 IST
    got = gather(gh, data)
    assert day_of(got, NEW_YEAR).live_at == datetime(2027, 1, 1, 3, 55, tzinfo=UTC)
    assert result(got, "on_time").status == "recovered", "one late day"


def test_o9_1_gather_every_dispatched_morning_and_digest_run_ever(gh: GitHub, data: Path) -> None:
    gh.run(20, "morning", "2026-11-02T01:27:00Z", "failure", event="workflow_dispatch")
    gh.run(21, "digest", "2026-11-02T01:27:01Z", event="workflow_dispatch")
    gh.run(22, "digest", "2027-01-02T04:40:00Z", event="schedule")
    got = gather(gh, data)
    assert got.morning_starts is not None and got.digest_starts is not None
    assert len(got.morning_starts) == len(got.digest_starts) == 8
    assert min(got.morning_starts) == datetime(2026, 11, 2, 1, 27, tzinfo=UTC)
    assert min(got.digest_starts) == datetime(2026, 11, 2, 1, 27, 1, tzinfo=UTC)
    assert datetime(2027, 1, 2, 4, 40, tzinfo=UTC) not in got.digest_starts, "the schedule doesn't count"


def test_o9_1_gather_workflow_states_and_configured_feeds(gh: GitHub, data: Path) -> None:
    got = gather(gh, data)
    assert got.workflows is not None and dict(got.workflows) == {"ci": "active", "watchdog": "disabled_inactivity"}
    assert got.feeds is not None
    assert sorted(got.feeds) == sorted(f.id for f in load_sources(ROOT / "config" / "sources.yaml"))


def test_o9_1_gather_counts_tests_that_failed_then_passed_on_one_commit(gh: GitHub, data: Path) -> None:
    pr: Json = {"head_branch": "claude/x", "event": "pull_request"}
    one = "2026-12-30T05:00:01Z FAILED ops/tests/test_a.py::test_wobbly - assert 1 == 2\n"
    # Rerun until green: attempt 1 failed.
    gh.run(31, "ci", "2026-12-30T05:00:00Z", run_attempt=2, **pr)
    gh.jobs[31] = [ci_job(311, "python", "failure"), ci_job(312, "app", "success"), ci_job(313, "python", "success", 2)]
    gh.logs[311] = one
    # A failed and a successful run of the same event on one commit.
    gh.run(32, "ci", "2026-12-31T05:00:00Z", "failure", head_sha="b" * 40, **pr)
    gh.run(33, "ci", "2026-12-31T06:00:00Z", head_sha="b" * 40, **pr)
    gh.jobs[32] = [ci_job(321, "python", "failure"), ci_job(322, "app", "failure")]
    gh.jobs[33] = [ci_job(331, "python", "success"), ci_job(332, "app", "success")]
    gh.logs[321] = one  # 322's log is gone
    # Not flaky: another event, never green, and before the week.
    gh.run(34, "ci", "2027-01-01T05:00:00Z", "failure", head_sha="c" * 40, **pr)
    gh.run(35, "ci", "2027-01-01T06:00:00Z", head_sha="c" * 40)
    gh.run(36, "ci", "2027-01-01T07:00:00Z", "failure", head_sha="d" * 40, **pr)
    gh.run(37, "ci", "2026-12-20T05:00:00Z", run_attempt=2, **pr)
    for run_id in (34, 36, 37):
        gh.jobs[run_id] = [ci_job(run_id * 10, "python", "failure")]
        gh.logs[run_id * 10] = "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_broken - no\n"
    got = gather(gh, data)
    assert got.flaky is not None
    assert dict(got.flaky) == {"ops/tests/test_a.py::test_wobbly": 2, "app (test not named)": 1}


def test_o9_1_gather_flaky_runs_from_forks_are_ignored(gh: GitHub, data: Path) -> None:
    fork: Json = {"head_branch": "main", "event": "pull_request", "head_repository": {"full_name": "stranger/r"}}
    gh.run(31, "ci", "2026-12-30T05:00:00Z", run_attempt=2, **fork)
    gh.run(32, "ci", "2026-12-31T05:00:00Z", "failure", head_sha="b" * 40, **fork)
    gh.run(33, "ci", "2026-12-31T06:00:00Z", head_sha="b" * 40, **fork)
    gh.run(34, "ci", "2027-01-01T05:00:00Z", run_attempt=2, event="pull_request", head_branch="claude/x")
    for run_id in (31, 32, 34):
        gh.jobs[run_id] = [ci_job(run_id * 10, "python", "failure")]
        gh.logs[run_id * 10] = f"2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_of_{run_id} - no\n"
    gh.jobs[34].append(ci_job(341, "python", "success", 2))
    got = gather(gh, data)
    assert got.flaky is not None and dict(got.flaky) == {"ops/tests/test_a.py::test_of_34": 1}


def test_o9_1_gather_flaky_runs_from_a_deleted_fork_are_ignored(gh: GitHub, data: Path) -> None:
    pr: Json = {"head_branch": "claude/x", "event": "pull_request", "run_attempt": 2}
    gh.run(31, "ci", "2026-12-30T05:00:00Z", head_repository=None, **pr)
    gh.run(32, "ci", "2026-12-31T05:00:00Z", **pr)
    for run_id in (31, 32):
        gh.jobs[run_id] = [ci_job(run_id * 10, "python", "failure"), ci_job(run_id * 10 + 1, "python", "success", 2)]
        gh.logs[run_id * 10] = f"2026-12-31T05:00:01Z FAILED ops/tests/test_a.py::test_of_{run_id} - no\n"
    got = gather(gh, data)
    assert got.flaky is not None and dict(got.flaky) == {"ops/tests/test_a.py::test_of_32": 1}


def test_o9_1_gather_a_log_that_names_no_test(gh: GitHub, data: Path) -> None:
    gh.run(31, "ci", "2026-12-30T05:00:00Z", run_attempt=2)
    gh.jobs[31] = [ci_job(311, "python", "failure"), ci_job(313, "python", "success", 2)]
    gh.logs[311] = "2026-12-30T05:00:01Z ##[error]The runner lost communication\n"
    got = gather(gh, data)
    assert got.flaky is not None and dict(got.flaky) == {"python (test not named)": 1}


def test_o9_2_gather_reads_each_fact_on_its_own(gh: GitHub, data: Path) -> None:
    gh.broken = ["actions/workflows"]  # also breaks workflow-specific run lists, if those are used
    got = gather(gh, data)
    assert got.workflows is None
    assert got.days is not None and got.feeds is not None and got.month_usd == 0.375


def test_o9_2_gather_without_github_keeps_what_the_folder_says(gh: GitHub, data: Path) -> None:
    gh.broken = [""]
    got = gather(gh, data)
    assert (got.runs, got.workflows, got.flaky, got.morning_starts, got.digest_starts) == (None,) * 5
    assert got.month_usd == 0.375 and got.feeds is not None
    assert got.days is not None and [d.stories for d in got.days] == [18] * 7


def test_o9_2_gather_with_a_broken_edition_file_keeps_the_rest(gh: GitHub, data: Path) -> None:
    (data / "editions" / f"{WEEK[2]}.v1.json").write_text("{", encoding="utf-8")
    got = gather(gh, data)
    assert got.today == TODAY and got.month_usd == 0.375
    assert None not in (got.feeds, got.runs, got.workflows, got.flaky, got.morning_starts, got.digest_starts)


# ================================================================ report


def test_o9_2_report_is_the_section_for_nows_ist_date(gh: GitHub, data: Path) -> None:
    text = health_cli.report(NOW, data)
    assert text.startswith(MARKER + "\n") and "Health, 28 Dec to 3 Jan: " in text
    assert "watchdog" in text and "Needs action" in text, "the workflow that is switched off"
    assert not gh.unknown, gh.unknown
    assert health_cli.report(datetime(2027, 1, 10, 18, 30, tzinfo=UTC), data).startswith("<!-- health:2027-W02 -->\n")


def test_o9_2_report_never_raises(gh: GitHub, data: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    gh.broken = [""]
    text = health_cli.report(NOW, tmp_path / "no-such-folder")
    assert text.startswith(MARKER) and "Health, 28 Dec to 3 Jan: " in text and "Couldn't check" in text

    def boom(*a: object, **k: object) -> Any:
        raise ValueError("no")

    monkeypatch.setattr(health_cli, "gather", boom)
    assert health_cli.report(NOW, data).startswith(MARKER)


# ================================================================ posted


def comment(created: str, body: str = f"Merges to main\n\n---\n\n{MARKER}\nHealth, ...", login: str = BOT) -> Json:
    return {"user": {"login": login}, "created_at": created, "updated_at": created, "body": body}


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Points CONFIG at a copy with another first Monday."""
    def use(first: str) -> None:
        text = (ROOT / "config" / "health.toml").read_text(encoding="utf-8")
        text, n = re.subn(r'(?m)^first = ".*"$', f'first = "{first}"', text)
        assert n == 1
        path = tmp_path / "health.toml"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setattr(health_cli, "CONFIG", path)
    use("2027-01-04")
    return use


TUESDAY = datetime(2027, 1, 5, 1, 27, tzinfo=UTC)  # 06:57 IST


def said(capsys: pytest.CaptureFixture[str], now: datetime) -> tuple[int, str]:
    code = health_cli.posted(now)
    return code, capsys.readouterr().out.strip()


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize("now", [TUESDAY, datetime(2027, 1, 4, 18, 30, tzinfo=UTC),  # 00:00 IST
                                 datetime(2027, 1, 5, 18, 29, tzinfo=UTC)])  # 23:59 IST
def test_o9_2_posted_on_tuesday_finds_yesterdays_report(
    gh: GitHub, capsys: pytest.CaptureFixture[str], now: datetime
) -> None:
    gh.comments = [comment("2026-12-28T01:27:00Z", "x"), comment("2027-01-04T01:28:00Z")]
    assert said(capsys, now) == (0, "ok 2027-01-04")
    gh.comments = gh.comments[:1]
    assert said(capsys, now) == (1, "health-report-missing 2027-01-04")


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize(
    "other",
    [comment("2027-01-04T01:28:00Z", login="someone"),
     comment("2027-01-04T01:28:00Z", login="newspaper-merger-kk[bot]"),
     comment("2027-01-04T01:28:00Z", "<!-- health:2026-W53 -->\nHealth, ..."),
     comment("2027-01-04T01:28:00Z", "Merges to main, 2027-01-04 (1 merge)")],
    ids=["a person", "another bot", "another week", "no section"],
)
def test_o9_2_posted_only_the_bots_marker_of_that_week_counts(
    gh: GitHub, capsys: pytest.CaptureFixture[str], other: Json
) -> None:
    gh.comments = [other]
    assert said(capsys, TUESDAY) == (1, "health-report-missing 2027-01-04")
    gh.comments = [other, comment("2027-01-04T01:29:00Z")]
    assert said(capsys, TUESDAY) == (0, "ok 2027-01-04")


@pytest.mark.usefixtures("settings")
def test_o9_2_posted_finds_the_report_among_many_comments(gh: GitHub, capsys: pytest.CaptureFixture[str]) -> None:
    chatter = [comment("2027-01-04T01:00:00Z", "hello", "someone") for _ in range(130)]
    gh.comments = [*chatter, comment("2027-01-04T01:28:00Z")]
    assert said(capsys, TUESDAY) == (0, "ok 2027-01-04")


@pytest.mark.usefixtures("settings")
def test_o9_2_posted_says_so_when_the_comments_cannot_be_read(gh: GitHub, capsys: pytest.CaptureFixture[str]) -> None:
    gh.broken = ["issues/"]
    assert said(capsys, TUESDAY) == (1, "health-report-unknown 2027-01-04")


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize("day", [4, 6, 7, 8, 9, 10, 11])
def test_o9_2_posted_nothing_is_due_on_other_days(
    gh: GitHub, capsys: pytest.CaptureFixture[str], day: int
) -> None:
    assert said(capsys, datetime(2027, 1, day, 1, 27, tzinfo=UTC)) == (0, "nothing due")
    assert said(capsys, datetime(2027, 1, 12, 1, 27, tzinfo=UTC))[0] == 1, "the next Tuesday it is"


@pytest.mark.usefixtures("settings")
def test_o9_2_posted_the_day_is_the_ist_day(gh: GitHub, capsys: pytest.CaptureFixture[str]) -> None:
    assert said(capsys, datetime(2027, 1, 4, 18, 29, tzinfo=UTC)) == (0, "nothing due")  # Monday 23:59 IST
    assert said(capsys, datetime(2027, 1, 4, 18, 30, tzinfo=UTC))[0] == 1
    assert said(capsys, datetime(2027, 1, 5, 18, 30, tzinfo=UTC)) == (0, "nothing due")  # Wednesday 00:00 IST


def test_o9_2_posted_nothing_is_due_before_the_first_report(
    gh: GitHub, capsys: pytest.CaptureFixture[str], settings: Callable[[str], None]
) -> None:
    before = datetime(2026, 12, 29, 1, 27, tzinfo=UTC)
    assert said(capsys, before) == (0, "nothing due")
    settings("2027-01-11")
    assert said(capsys, TUESDAY) == (0, "nothing due")
    settings("2026-12-28")
    assert said(capsys, before) == (1, "health-report-missing 2026-12-28")


@pytest.mark.usefixtures("settings")
def test_o9_2_the_posted_command_uses_the_clock_and_the_exit_code(
    gh: GitHub, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return TUESDAY.astimezone(tz)

    monkeypatch.setattr(health_cli, "datetime", Clock)
    assert health_cli.main(["posted"]) == 1
    assert capsys.readouterr().out.strip() == "health-report-missing 2027-01-04"
    gh.comments = [comment("2027-01-04T01:28:00Z")]
    assert health_cli.main(["posted"]) == 0


# ================================================================ the digest's Monday


@pytest.mark.parametrize(
    ("now", "monday"),
    [(datetime(2027, 1, 3, 18, 29, tzinfo=UTC), False),  # Sunday 23:59 IST
     (datetime(2027, 1, 3, 18, 30, tzinfo=UTC), True),  # Monday 00:00 IST, still Sunday in UTC
     (NOW, True),
     (datetime(2027, 1, 4, 18, 29, tzinfo=UTC), True),
     (datetime(2027, 1, 4, 18, 30, tzinfo=UTC), False)],  # Tuesday 00:00 IST, still Monday in UTC
)
def test_o9_2_a_quiet_digest_has_the_section_on_an_ist_monday_only(
    gh: GitHub, data: Path, now: datetime, monday: bool
) -> None:
    text = build(now, data)
    if monday:
        assert text is not None and text.count(MARKER) == 1 and "Health, 28 Dec to 3 Jan: " in text
    else:
        assert text is None


def test_o9_2_the_section_is_reported_from_the_folder_the_digest_was_given(gh: GitHub, data: Path) -> None:
    good = build(NOW, data)
    empty = build(NOW, data / "nothing-here")
    assert MARKER in good and MARKER in empty
    assert good != empty


def broken_report(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> str:
        raise KeyError("x")

    monkeypatch.setattr(health_cli, "report", boom)
    if hasattr(digest_cli, "report"):
        monkeypatch.setattr(digest_cli, "report", boom)


def test_o9_2_a_section_that_cannot_be_built_leaves_the_rest_of_the_digest(
    gh: GitHub, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken_report(monkeypatch)
    gh.pulls = [{"number": 7, "title": "PR 7", "merged_at": "2027-01-04T01:00:00Z", "head": {"sha": "a" * 40},
                 "html_url": "https://github.com/o/r/pull/7", "merged_by": {"login": "k"}}]
    real = gh.api

    def api(path: str, *a: Any, **k: Any) -> object:
        if path == "pulls/7":
            return gh.pulls[0]
        return {"statuses": []} if path.startswith(f"commits/{'a' * 40}") else real(path, *a, **k)

    monkeypatch.setattr(guard_cli, "api", api)
    text = build(NOW, data)
    assert f"{MARKER}\nHealth: couldn't be built (KeyError). Check the digest run." in text
    assert "Merges to main" in text and "#7" in text


def test_o9_2_a_merge_list_that_cannot_be_read_does_not_lose_the_section(gh: GitHub, data: Path) -> None:
    gh.broken = ["pulls"]
    text = build(NOW, data)
    assert text is not None and MARKER in text and "Health, 28 Dec to 3 Jan: " in text


def test_o9_2_a_quiet_monday_is_posted(gh: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return NOW.astimezone(tz)

    monkeypatch.setattr(digest_cli, "datetime", Clock)
    assert digest_cli.main() == 0
    assert len(gh.posted) == 1 and MARKER in gh.posted[0]
