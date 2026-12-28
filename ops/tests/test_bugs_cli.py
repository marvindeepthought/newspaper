"""O10-1, O10-2 and O10-4: reading failures, filing drafts and the digest's Bugs section (Role: test-author).

Contract: ops/README.md, "Bug stream (issue O10)". GitHub is test_health_cli's fake with issues, annotations and pull
requests added; the `data` folder and every message are made up.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from ops import bugs, bugs_cli, digest_cli, guard_cli
from ops.bugs import Bug, Case, Merged
from ops.health import IST
from ops.tests.test_health_cli import BOT, NOW, TODAY, GitHub, Json, commit_all, log, parse, row

DAY = date(2027, 1, 2)
RUNS = "https://github.com/o/r/actions/runs"
FULL_DISK = "daily / run / Run it: no space left"
MIDNIGHT = datetime(2027, 1, 3, 18, 30, tzinfo=UTC)  # Monday 00:00 IST
MARKER = "<!-- health:2027-W01 -->"
LEAK = "the minister wept at dawn"  # made up; stands for a sentence from an article


def ist(day: date, hour: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=IST)


def z(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"


def ago(days: int, hour: int = 12) -> str:
    """That many IST days before today, as GitHub writes it."""
    return z(ist(TODAY - timedelta(days=days), hour))


def note(message: str, level: str = "failure") -> Json:
    return {"path": ".github", "start_line": 1, "annotation_level": level, "title": "", "message": message}


def clean(text: str) -> str:
    """Without the zero-width marks `digest.safe` adds; a title may go through it twice."""
    return text.replace("\u200b", "")


class Repo(GitHub):
    """The fake GitHub, with issues that can be opened."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(monkeypatch)
        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        self.issues: list[Json] = []
        self.notes: dict[int, list[Json]] = {}  # job id -> annotations
        self.sent: list[Json] = []  # every try to open an issue
        self.refuse = ""  # an issue whose title contains this can't be opened
        self.now = z(NOW)

    def issue(self, number: int, title: str, *, body: str = "", labels: tuple[str, ...] = ("bug",), by: str = BOT,
              created: str = "2026-12-30T05:00:00Z", closed: str | None = None, **more: Any) -> Json:
        item = {"number": number, "title": title, "body": body, "labels": [{"name": n} for n in labels],
                "user": {"login": by}, "author_association": "OWNER" if by == "o" else "NONE",
                "state": "closed" if closed else "open", "created_at": created, "updated_at": closed or created,
                "closed_at": closed, "html_url": f"https://github.com/o/r/issues/{number}", **more}
        self.issues.append(item)
        return item

    def pull(self, number: int, merged: str | None, title: str = "", base: str = "main") -> None:
        when = merged or "2027-01-02T05:00:00Z"
        self.pulls.append({
            "number": number, "title": title or f"PR {number}", "state": "closed", "merged_at": merged,
            "closed_at": when, "created_at": when, "updated_at": when, "base": {"ref": base},
            "html_url": f"https://github.com/o/r/pull/{number}"})

    def fail(self, id: int, name: str, at: str, *messages: str, job: str = "run", step: str = "Run it",
             conclusion: str = "failure", **more: Any) -> None:
        """A run with one failed job, whose annotations are `messages`."""
        self.run(id, name, at, conclusion, **more)
        self.job(id, id * 10, job, at, step, conclusion)
        self.notes[id * 10] = [note(m) for m in messages]

    def job(self, run: int, id: int, name: str, at: str, step: str = "Run it", conclusion: str = "failure") -> None:
        ok = conclusion == "success"
        self.jobs.setdefault(run, []).append({
            "id": id, "run_id": run, "name": name, "status": "completed", "conclusion": conclusion, "run_attempt": 1,
            "created_at": at, "started_at": at, "completed_at": at, "html_url": f"{RUNS}/{run}/job/{id}",
            "check_run_url": f"https://api.github.com/repos/o/r/check-runs/{id}",
            "steps": [{"number": n, "name": s, "status": "completed", "conclusion": c} for n, (s, c) in enumerate(
                [("Set up job", "success"), (step, "success" if ok else "failure"),
                 ("Clean up", "success" if ok else "failure")], 1)]})

    def api(self, path: str, method: str = "GET", body: dict[str, object] | None = None) -> object:
        parts = urlsplit(path)
        where, q = parts.path, {k: v[-1] for k, v in parse_qs(parts.query).items()}
        mine = where in ("issues", "pulls") or where.startswith("check-runs/")
        if not mine:
            return super().api(path, method, body)
        if method == "POST":
            assert where == "issues" and body is not None, path
            self.sent.append(dict(body))
            if self.refuse and self.refuse in str(body["title"]):
                raise OSError("HTTP 502")
        if any(where.startswith(b) for b in self.broken):
            raise OSError(f"HTTP 502 for {where}")
        if method == "POST":
            assert body is not None
            raw = body.get("labels")
            labels = tuple(str(n) for n in raw) if isinstance(raw, list) else ()
            return self.issue(500 + len(self.issues), str(body["title"]), body=str(body["body"]), labels=labels,
                              created=self.now)
        if m := re.fullmatch(r"check-runs/(\d+)/annotations", where):
            hits = self.notes.get(int(m[1]), [])
        elif where == "pulls":
            hits = [p for p in self.pulls if q.get("state", "open") in ("all", p["state"])
                    and q.get("base") in (None, p["base"]["ref"])]
        else:
            assert where == "issues", path
            want = set(filter(None, q.get("labels", "").split(",")))
            hits = [i for i in self.issues if q.get("state", "open") in ("all", i["state"])
                    and want <= {x["name"] for x in i["labels"]} and q.get("creator") in (None, i["user"]["login"])
                    and ("since" not in q or parse(i["updated_at"]) >= parse(q["since"]))]
        if where in ("issues", "pulls"):
            key = {"updated": "updated_at"}.get(q.get("sort", "created"), "created_at")
            hits = sorted(hits, key=lambda i: str(i[key]), reverse=q.get("direction", "desc") == "desc")
        size, n = int(q.get("per_page", "30")), int(q.get("page", "1"))
        return hits[(n - 1) * size : n * size]


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> Repo:
    return Repo(monkeypatch)


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A data folder with a day that lost nothing."""
    folder = tmp_path / "data"
    log(folder, DAY, 1, [row("select", "kept", kept=True)])
    return folder


def failed(why: str, story: str = "0a1b2c3d4e5f") -> Json:
    return row("summarise", "summary_failed", f"summarise call summarise-{story} failed twice: {why}")


def run(data: Path, gh: Repo, now: datetime = NOW) -> str:
    gh.now = z(now)
    text = bugs_cli.run(now, data)
    assert not gh.unknown, f"paths outside this fake: {gh.unknown}"
    return clean(text)


def titles(gh: Repo) -> list[str]:
    return [clean(str(i["title"])) for i in gh.sent]


def lines(text: str, start: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(start)]


# ================================================================ O10-1: cases from the run logs


def test_o10_1_failed_summaries_become_cases_and_editorial_drops_do_not(gh: Repo, data: Path) -> None:
    log(data, DAY, 1, [
        failed("SummaryLengthError: headline: 17 words, allowed 14 words"),
        *[row("select", d, "why") for d in ("cap", "topic_cap", "sports_cap", "threshold", "excluded", "no_new_fact")],
        row("fetch", "out_of_window", "bbc-world: old"), row("thin_check", "thin_source", "9 words"),
        *[row("promote", "reserve_unused", r) for r in ("summary_failed", "thin_source", "topic_cap")],
        row("score", "dropped", "low")])
    log(data, DAY, 2, [failed("SummaryLengthError: headline: 21 words, allowed 14 words", "ffee00112233")])
    got = bugs_cli.summary_cases(data, TODAY, 21)
    assert len(got) == 2 and len({c.signature for c in got}) == 1, got
    assert got[0].signature.startswith("summarise: ")
    assert got[0].signature.endswith("SummaryLengthError: headline: <n> words, allowed <n> words")
    assert "summarise call" not in got[0].signature
    assert {c.at for c in got} == {datetime(2027, 1, 1, 23, 37, tzinfo=UTC)}, "05:07 IST that day"


def test_o10_1_a_summary_reason_is_read_from_the_last_failed_twice(gh: Repo, data: Path) -> None:
    log(data, DAY, 1, [failed("one thing failed twice: another"), row("summarise", "summary_failed", "bad reply")])
    first, second = bugs_cli.summary_cases(data, TODAY, 21)
    assert first.signature.endswith("another") and "one thing" not in first.signature
    assert second.signature == "summarise: bad reply"


def test_o10_1_a_summary_case_links_the_run_that_first_published_the_day(gh: Repo, data: Path) -> None:
    other = DAY + timedelta(days=1)
    for day in (DAY, other):
        log(data, day, 1, [failed("no reply")])
    gh.run(71, "daily", "2027-01-01T23:37:05Z", event="workflow_dispatch")
    gh.run(72, "daily", "2027-01-02T04:00:00Z", event="schedule")
    commit_all(data, gh, [
        (f"run {DAY} data/runs/{DAY}/v1/ (workflow_dispatch, run 71/1)", "2027-01-02T00:05:00Z", f"runs/{DAY}/v1/a"),
        (f"run {DAY} data/runs/{DAY}/v2/ (schedule, run 72/1)", "2027-01-02T04:25:00Z", f"runs/{DAY}/v2/a")])
    by_day = {c.at.astimezone(IST).date(): c.url for c in bugs_cli.summary_cases(data, TODAY, 21)}
    assert by_day[DAY] == f"{RUNS}/71"
    folder = re.compile(rf"https://github\.com/o/r/tree/data/runs/{other}(/v1)?/?")
    assert folder.fullmatch(by_day[other]), by_day
    gh.broken = ["commits"]
    assert len(bugs_cli.summary_cases(data, TODAY, 21)) == 2, "the link is a nicety"


def test_o10_1_summary_cases_cover_the_days_before_today(gh: Repo, data: Path) -> None:
    for n in (0, 1, 21, 22):
        log(data, TODAY - timedelta(days=n), 1, [failed("no reply")])
    got = bugs_cli.summary_cases(data, TODAY, 21)
    assert sorted(c.at.astimezone(IST).date() for c in got) == [date(2026, 12, 14), date(2027, 1, 3)]


# ================================================================ O10-1: cases from failed runs


def test_o10_1_a_failed_job_on_main_is_a_case(gh: Repo) -> None:
    gh.fail(1, "daily", ago(3), "no space left")
    gh.job(1, 19, "tell", ago(3), conclusion="success")
    assert bugs_cli.run_cases(TODAY, 21) == [Case(FULL_DISK, parse(ago(3)), f"{RUNS}/1")]


def test_o10_1_every_failed_job_of_a_run_is_its_own_case(gh: Repo) -> None:
    gh.fail(1, "daily", ago(3), "no space left")
    gh.job(1, 12, "deploy", ago(3), "Send it")
    gh.notes[12] = [note("no answer")]
    got = bugs_cli.run_cases(TODAY, 21)
    assert sorted(c.signature for c in got) == ["daily / deploy / Send it: no answer", FULL_DISK]


@pytest.mark.parametrize(
    ("notes", "want"),
    [([note("Process completed with exit code 1."), note("no space left"), note("later")], "no space left"),
     ([note("old action", "warning"), note("no space left")], "no space left"),
     ([note("Process completed with exit code 1.")], "Process completed with exit code 1."),
     ([note("old action", "warning")], "failure"),
     ([], "failure")],
    ids=["skips the exit code", "skips warnings", "only the exit code", "only a warning", "none"],
)
def test_o10_1_the_message_is_the_jobs_first_telling_annotation(gh: Repo, notes: list[Json], want: str) -> None:
    gh.fail(1, "daily", ago(3))
    gh.notes[10] = notes
    assert [c.signature for c in bugs_cli.run_cases(TODAY, 21)] == [f"daily / run / Run it: {want}"]


def test_o10_1_a_run_that_failed_without_a_failed_job_is_one_case(gh: Repo) -> None:
    gh.run(1, "daily", ago(3), "startup_failure")
    gh.run(2, "deploy-app", ago(2), "timed_out")
    gh.job(2, 21, "app", ago(2), conclusion="success")
    got = sorted(bugs_cli.run_cases(TODAY, 21), key=lambda c: c.at)
    assert [c.url for c in got] == [f"{RUNS}/1", f"{RUNS}/2"]
    assert got[0].signature.startswith("daily") and "startup_failure" in got[0].signature
    assert got[1].signature.startswith("deploy-app") and "timed_out" in got[1].signature


def test_o10_1_other_runs_are_no_case(gh: Repo) -> None:
    gh.fail(1, "guard", ago(3), "refused")
    gh.fail(2, "daily", ago(3), "no", head_branch="claude/x")
    gh.fail(3, "daily", ago(3), "no", conclusion="cancelled")
    gh.run(4, "daily", ago(3), None)
    gh.run(5, "daily", ago(3))
    gh.fail(6, "ci", ago(3), "no", head_branch="claude/x", event="pull_request")
    gh.fail(7, "daily", ago(3), "too long", conclusion="timed_out")
    assert [c.url for c in bugs_cli.run_cases(TODAY, 21)] == [f"{RUNS}/7"]


def test_o10_1_failed_runs_are_read_between_ist_midnights(gh: Repo) -> None:
    for n, stamp in enumerate(("2026-12-13T18:29:59Z", "2026-12-13T18:30:00Z", "2027-01-03T18:29:59Z",
                               "2027-01-03T18:30:00Z"), 1):
        gh.fail(n, "daily", stamp, "no space left")
    assert sorted(c.url for c in bugs_cli.run_cases(TODAY, 21)) == [f"{RUNS}/2", f"{RUNS}/3"]


def test_o10_1_a_failed_run_is_found_behind_more_runs_than_github_lists(gh: Repo) -> None:
    for id, conclusion in enumerate(("failure", "timed_out", "startup_failure"), 1):
        gh.fail(id, "daily", ago(20), "no space left", conclusion=conclusion)
    for n in range(1100):
        gh.run(1000 + n, "merger", ago(1 + n % 15))
    assert sorted(c.url for c in bugs_cli.run_cases(TODAY, 21)) == [f"{RUNS}/{n}" for n in (1, 2, 3)]


def test_o10_1_ci_on_main_gives_one_case_per_failed_test(gh: Repo) -> None:
    gh.fail(1, "ci", ago(3), "Process completed with exit code 1.", job="python", step="Run pytest")
    gh.logs[10] = ("2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_one[3] - assert 1 == 2\n"
                   "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_two - assert 1 == 2\n")
    gh.fail(2, "ci", ago(2), "the runner was lost", job="app", step="Run Vitest")
    gh.logs[20] = "2027-01-02T05:00:01Z nothing to see\n"
    assert sorted((c.signature, c.url) for c in bugs_cli.run_cases(TODAY, 21)) == [
        ("ci / app / Run Vitest: the runner was lost", f"{RUNS}/2"),
        ("ci test ops/tests/test_a.py::test_one[3]", f"{RUNS}/1"),
        ("ci test ops/tests/test_a.py::test_two", f"{RUNS}/1")]


def test_o10_1_flaky_tests_are_cases_as_in_the_health_section(gh: Repo) -> None:
    pr: Json = {"head_branch": "claude/x", "event": "pull_request"}
    line = "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_wobbly - no\n"
    gh.fail(1, "ci", ago(15), "no", head_sha="b" * 40, **pr)
    gh.run(2, "ci", ago(15, 13), head_sha="b" * 40, **pr)
    gh.run(3, "ci", ago(2), run_attempt=2, **pr)  # rerun until green
    gh.job(3, 30, "python", ago(2))
    gh.jobs[3].append({**gh.jobs[3][0], "id": 31, "conclusion": "success", "run_attempt": 2})
    gh.fail(4, "ci", ago(2), "no", head_sha="d" * 40, **pr)  # never green
    gh.fail(5, "ci", ago(22), "no", head_sha="e" * 40, **pr)  # too old
    gh.run(6, "ci", ago(22, 13), head_sha="e" * 40, **pr)
    gh.logs = dict.fromkeys((10, 30, 40, 50), line)
    name = "flaky test ops/tests/test_a.py::test_wobbly"
    assert sorted(bugs_cli.flaky_cases(TODAY, 21), key=lambda c: c.at) == [
        Case(name, parse(ago(15)), f"{RUNS}/1"), Case(name, parse(ago(2)), f"{RUNS}/3")]


def test_o10_2_a_flaky_run_from_a_fork_files_nothing(gh: Repo, data: Path) -> None:
    fork: Json = {"event": "pull_request", "head_repository": {"full_name": "stranger/r"}, "run_attempt": 2}
    line = "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_{} - no\n"
    for id, branch in ((1, "claude/x"), (2, "main")):  # a fork's branch may be called main too
        gh.run(id, "ci", ago(2), head_branch=branch, **fork)
        gh.job(id, id * 10, "python", ago(2))
        gh.logs[id * 10] = line.format("buy_this")
    text = run(data, gh)
    assert gh.sent == [] and text.strip() == "Bugs: 0 new, 0 regressions, 0 open"
    gh.run(3, "ci", ago(2), **{**fork, "head_repository": {"full_name": "o/r"}, "head_branch": "claude/y"})
    gh.job(3, 30, "python", ago(2))
    gh.logs[30] = line.format("ours")
    run(data, gh)
    assert titles(gh) == ["B1 flaky test ops/tests/test_a.py::test_ours"]


@pytest.mark.parametrize("head", [{"full_name": "stranger/r"}, None], ids=["fork", "deleted fork"])
def test_o10_2_a_failed_ci_run_on_a_forks_main_files_nothing(gh: Repo, data: Path, head: Json | None) -> None:
    gh.fail(1, "ci", ago(2), "buy this", job="python", step="Run pytest", event="pull_request", head_repository=head)
    gh.logs[10] = "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_buy_this - no\n"
    gh.fail(2, "ci", ago(1), "no", job="python", step="Run pytest")
    gh.logs[20] = "2027-01-02T05:00:01Z FAILED ops/tests/test_a.py::test_ours - no\n"
    text = run(data, gh)
    assert titles(gh) == ["B1 ci test ops/tests/test_a.py::test_ours"]
    assert text.startswith("Bugs: 1 new, 0 regressions, ")
    assert len(lines(text, "- New")) == 1 and "test_ours" in lines(text, "- New")[0], text
    assert "buy" not in text and f"{RUNS}/1" not in text + str(gh.sent[0]["body"])


# ================================================================ known bugs and merges


def marked(sig: str) -> str:
    return f"<!-- bug:{bugs.key(sig)} -->\nDrafted by the weekly Health job."


def test_o10_2_known_bugs_are_labelled_issues_and_the_owners_app_problems(gh: Repo) -> None:
    gh.issue(1, "B3 daily: no", body=marked("a"))
    gh.issue(2, "B4 gone", body=marked("b"), closed="2027-01-01T05:00:00Z", labels=("bug", "ready"))
    gh.issue(3, "App problem: blank screen", labels=(), by="o")
    gh.issue(4, "App problem: labelled too", by="o")
    gh.issue(5, "Bigger letters", by="o")
    gh.issue(6, "App problem: from a stranger", labels=(), by="stranger")
    gh.issue(7, "An idea", labels=(), by="o")
    gh.issue(8, "B9 a pull request", pull_request={"url": "x"})
    gh.issue(9, "B9 no label", body=marked("c"), labels=())
    got = bugs_cli.known_bugs()
    assert len(got) == 5, "each once"
    by_number = {b.number: b for b in got}
    assert sorted(by_number) == [1, 2, 3, 4, 5]
    at = datetime(2026, 12, 30, 5, tzinfo=UTC)
    assert by_number[1] == Bug(1, "B3", "B3 daily: no", "https://github.com/o/r/issues/1", True, at, None,
                               bugs.key("a"))
    assert by_number[2] == Bug(2, "B4", "B4 gone", "https://github.com/o/r/issues/2", False, at,
                               datetime(2027, 1, 1, 5, tzinfo=UTC), bugs.key("b"))
    assert [(by_number[n].id, by_number[n].key) for n in (3, 4, 5)] == [(None, None)] * 3


def test_o10_2_only_the_bots_own_labelled_issues_carry_a_key(gh: Repo) -> None:
    gh.issue(1, "B1 forged", body=marked("a"), by="stranger")
    gh.issue(2, "App problem: x", body=marked("a"), by="o")
    gh.issue(3, "B2 another bot", body=marked("a"), by="newspaper-merger-kk[bot]")
    gh.issue(4, "B5 no marker")
    assert {b.number: b.key for b in bugs_cli.known_bugs()} == {1: None, 2: None, 3: None, 4: None}


def test_o10_2_known_bugs_are_read_past_the_first_page(gh: Repo) -> None:
    for n in range(1, 131):
        gh.issue(n, f"B{n} x")
    assert len(bugs_cli.known_bugs()) == 130


def test_o10_3_merges_are_merged_pull_requests_into_main(gh: Repo) -> None:
    gh.pull(7, ago(3), "Swap the cache")
    gh.pull(8, None)
    gh.pull(9, ago(3), base="claude/other")
    assert bugs_cli.merges(TODAY, 21) == [
        Merged(7, "Swap the cache", "https://github.com/o/r/pull/7", parse(ago(3)))]


# ================================================================ O10-2: run() files drafts


def test_o10_2_a_new_failure_opens_one_draft_labelled_bug_only(gh: Repo, data: Path) -> None:
    for n, days in enumerate((15, 2, 1), 1):
        gh.fail(n, "daily", ago(days), "no space left")
    gh.pull(31, ago(15, 9), "Swap the cache")
    text = run(data, gh)
    assert len(gh.sent) == 1
    sent = gh.sent[0]
    assert sent["labels"] == ["bug"]
    assert set(sent) == {"title", "body", "labels"}, "no assignee, no milestone"
    assert sent["title"] == f"B1 {FULL_DISK}"
    body = str(sent["body"])
    assert body.startswith(f"<!-- bug:{bugs.key(FULL_DISK)} -->")
    assert all(f"{RUNS}/{n}" in body for n in (1, 2, 3)) and "/pull/31" in body
    assert text.startswith("Bugs: 1 new, 0 regressions, ")
    assert lines(text, "- New: ") == [f"- New: [B1 {FULL_DISK}]({gh.issues[0]['html_url']}), 2 cases"]


def test_o10_2_a_quiet_week_files_nothing(gh: Repo, data: Path) -> None:
    assert run(data, gh).strip() == "Bugs: 0 new, 0 regressions, 0 open"
    assert gh.sent == []


def test_o10_2_no_article_text_reaches_github(gh: Repo, data: Path) -> None:
    log(data, DAY, 1, [failed(f"ValueError: copied '{LEAK}' and \"{LEAK}"), failed(f"KeyError: {{`{LEAK}`: 1}}")])
    gh.fail(1, "daily", ago(1), f"bad line \u201c{LEAK}\u201d")
    text = run(data, gh)
    assert len(gh.sent) == 3
    for said in (text, *(f"{i['title']}\n{i['body']}" for i in gh.sent)):
        assert not [w for w in ("minister", "wept", "dawn") if w in said], said


@pytest.mark.parametrize("closed", [None, "2027-01-03T17:00:00Z"])
def test_o10_2_a_known_signature_opens_nothing(gh: Repo, data: Path, closed: str | None) -> None:
    gh.issue(50, f"B1 {FULL_DISK}", body=marked(FULL_DISK), closed=closed)
    gh.fail(1, "daily", ago(1), "no space left")
    text = run(data, gh)
    assert gh.sent == [] and text.startswith("Bugs: 0 new, ")


def test_o10_4_a_failure_that_returns_after_its_bug_was_closed_is_listed(gh: Repo, data: Path) -> None:
    gh.issue(50, f"B1 {FULL_DISK}", body=marked(FULL_DISK), closed="2027-01-01T05:00:00Z")
    gh.fail(1, "daily", ago(1), "no space left")
    text = run(data, gh)
    assert gh.sent == []
    assert [ln for ln in lines(text, "- ") if "https://github.com/o/r/issues/50" in ln and "[B1 " in ln], text


@pytest.mark.parametrize("by", ["stranger", "o"])
def test_o10_2_a_forged_marker_does_not_hide_a_failure(gh: Repo, data: Path, by: str) -> None:
    gh.issue(50, "looks known", body=marked(FULL_DISK), by=by)
    gh.issue(51, "looks known", body=marked(FULL_DISK), labels=(), by="stranger")
    gh.fail(1, "daily", ago(1), "no space left")
    run(data, gh)
    assert titles(gh) == [f"B1 {FULL_DISK}"]


def five(gh: Repo) -> None:
    """Five kinds of failure this week: `w5` five times, down to `w1` once."""
    for kind in range(1, 6):
        for n in range(kind):
            gh.fail(kind * 10 + n, f"w{kind}", ago(1, 6 + n), "no space left")


def test_o10_2_three_a_week_the_most_frequent_first_and_the_rest_listed(gh: Repo, data: Path) -> None:
    gh.issue(50, "B7 an old one", by="o", closed="2026-12-30T05:00:00Z")
    five(gh)
    text = run(data, gh)
    assert [t.split(" / ")[0] for t in titles(gh)] == ["B8 w5", "B9 w4", "B10 w3"]
    assert text.startswith("Bugs: 5 new, ")
    assert [ln.rsplit(", ", 1)[1] for ln in lines(text, "- New: ")] == ["5 cases", "4 cases", "3 cases"]
    held = "\n".join(lines(text, "- New, not filed (3 a week): "))
    assert "w2 / run" in held and "w1 / run" in held


def test_o10_2_a_second_run_on_the_same_monday_files_nothing_twice(gh: Repo, data: Path) -> None:
    five(gh)
    first = run(data, gh)
    again = run(data, gh, NOW + timedelta(hours=10))
    assert len(gh.sent) == 3
    assert again.startswith("Bugs: 5 new, 0 regressions, 3 open, oldest 0 days")
    assert sorted(lines(again, "- New")) == sorted(lines(first, "- New"))


def test_o10_2_the_next_monday_files_what_is_left(gh: Repo, data: Path) -> None:
    five(gh)
    run(data, gh)
    for kind in (1, 2, 5):
        gh.fail(90 + kind, f"w{kind}", "2027-01-08T05:00:00Z", "no space left")
    text = run(data, gh, NOW + timedelta(days=7))
    assert [t.split(" / ")[0] for t in titles(gh)[3:]] == ["B4 w1", "B5 w2"]
    assert len(lines(text, "- New: ")) == 2, "last week's three are old news"


def test_o10_2_the_week_ends_at_ist_midnight(gh: Repo, data: Path) -> None:
    gh.fail(1, "daily", "2027-01-03T18:29:59Z", "no space left")
    gh.fail(2, "watchdog", "2027-01-03T18:30:00Z", "no space left")  # today
    assert run(data, gh, MIDNIGHT - timedelta(seconds=1)).startswith("Bugs: 0 new, "), "still Sunday"
    run(data, gh, MIDNIGHT)
    assert titles(gh) == [f"B1 {FULL_DISK}"]


def test_o10_2_the_draft_looks_back_21_days_and_one_more_for_merges(gh: Repo, data: Path) -> None:
    for n, stamp in enumerate(("2026-12-13T18:29:59Z", "2026-12-13T18:30:00Z", ago(1)), 1):
        gh.fail(n, "daily", stamp, "no space left")
    gh.pull(31, "2026-12-12T18:30:00Z")  # 00:00 IST on the day before the first case
    gh.pull(32, "2026-12-12T18:29:59Z")
    run(data, gh)
    body = str(gh.sent[0]["body"])
    assert sorted(set(re.findall(r"/runs/(\d+)", body))) == ["2", "3"]
    assert set(re.findall(r"/pull/(\d+)", body)) == {"31"}


def test_o10_1_a_thin_edition_is_not_filed_twice(gh: Repo, data: Path) -> None:
    gh.fail(1, "daily", ago(1), "the run exited 6 (see the summary)")
    gh.fail(2, "daily", ago(2), "the run exited 3 (see the summary)")
    text = run(data, gh)
    assert titles(gh) == ["B1 daily / run / Run it: the run exited 3 (see the summary)"]
    assert "exited 6" not in text


def test_o10_3_the_section_names_the_merge_before_a_regression(gh: Repo, data: Path) -> None:
    gh.fail(1, "daily", ago(1), "no space left")
    gh.pull(31, ago(2), "Swap the cache")
    text = run(data, gh)
    assert text.startswith("Bugs: 1 new, 1 regression")
    assert lines(text, "- After a merge: ") == [
        f"- After a merge: {FULL_DISK}, 0 before and 1 after [#31 Swap the cache](https://github.com/o/r/pull/31)"]


def test_o10_4_an_old_open_bug_asks_for_a_decision(gh: Repo, data: Path) -> None:
    gh.issue(50, "App problem: blank", labels=(), by="o", created="2026-12-10T05:00:00Z")
    gh.issue(51, "B2 newer", created="2026-12-20T05:00:00Z")
    text = run(data, gh)
    assert text.splitlines()[0] == "Bugs: 0 new, 0 regressions, 2 open, oldest 25 days"
    assert lines(text, "- Decide: ") == [
        "- Decide: [App problem: blank](https://github.com/o/r/issues/50) has been open 25 days. "
        "Label it `ready` or close it."]


# ================================================================ failing sources


def boom(*a: object, **k: object) -> Any:
    raise OSError("HTTP 502")


@pytest.mark.parametrize("source", ["summary_cases", "run_cases", "flaky_cases", "merges"])
def test_o10_4_a_source_that_fails_is_named_and_the_rest_go_on(
    gh: Repo, data: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    log(data, DAY, 1, [failed("no reply")])
    gh.fail(1, "daily", ago(1), "no space left")
    gh.fail(2, "ci", ago(2), "no", head_sha="b" * 40, head_branch="claude/x", event="pull_request")
    gh.run(3, "ci", ago(2, 13), head_sha="b" * 40, head_branch="claude/x", event="pull_request")
    gh.logs[20] = "2027-01-01T05:00:01Z FAILED ops/tests/test_a.py::test_wobbly - no\n"
    starts = {"summary_cases": "summarise", "run_cases": "daily", "flaky_cases": "flaky test"}
    monkeypatch.setattr(bugs_cli, source, boom)
    text = run(data, gh)
    unread = lines(text, "- Couldn't read: ")
    assert len(unread) == 1 and len(unread[0]) > len("- Couldn't read: ")
    want = [v for k, v in starts.items() if k != source]
    assert len(gh.sent) == len(want)
    assert all(any(t.split(" ", 1)[1].startswith(w) for t in titles(gh)) for w in want), titles(gh)


def test_o10_4_a_missing_data_folder_is_named(gh: Repo, tmp_path: Path) -> None:
    gh.fail(1, "daily", ago(1), "no space left")
    text = run(tmp_path / "nothing-here", gh)
    assert len(lines(text, "- Couldn't read: ")) == 1 and len(gh.sent) == 1


@pytest.mark.parametrize("how", ["function", "github"])
def test_o10_2_nothing_is_filed_when_the_known_bugs_cannot_be_read(
    gh: Repo, data: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    gh.fail(1, "daily", ago(1), "no space left")
    if how == "github":
        gh.broken = ["issues"]
    else:
        monkeypatch.setattr(bugs_cli, "known_bugs", boom)
    text = run(data, gh)
    assert gh.sent == [], "not even tried"
    assert text.startswith("Bugs: ") and len(lines(text, "- Couldn't read: ")) == 1


def test_o10_2_an_issue_that_cannot_be_opened_is_listed_as_not_filed(gh: Repo, data: Path) -> None:
    gh.fail(1, "daily", ago(1), "no space left")
    gh.fail(2, "daily", ago(1), "no space left")
    gh.fail(3, "watchdog", ago(1), "no answer")
    gh.refuse = "daily"
    text = run(data, gh)
    assert [str(i["title"]).split(" ", 1)[1] for i in gh.issues] == ["watchdog / run / Run it: no answer"]
    assert [ln for ln in lines(text, "- New, not filed") if FULL_DISK in ln], text
    filed = lines(text, "- New: ")
    assert len(filed) == 1 and "watchdog" in filed[0]
    assert text.startswith("Bugs: 2 new, ")


# ================================================================ the digest


Calls = list[tuple[datetime, Path]]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    seen: Calls = []

    def fake(now: datetime, data: Path) -> str:
        seen.append((now, data))
        return "Bugs: 0 new, 0 regressions, 0 open"

    monkeypatch.setattr(bugs_cli, "run", fake)
    return seen


def test_o10_4_the_digest_carries_the_section_on_ist_mondays_only(gh: Repo, data: Path, calls: Calls) -> None:
    for now in (MIDNIGHT - timedelta(seconds=1), MIDNIGHT + timedelta(days=1), NOW + timedelta(days=3)):
        assert digest_cli.build(now, data) is None
    assert calls == []
    mondays = [MIDNIGHT, NOW, MIDNIGHT + timedelta(days=1, seconds=-1)]
    for now in mondays:
        text = digest_cli.build(now, data)
        assert text is not None and text.count("Bugs: 0 new") == 1
        assert text.index(MARKER) < text.index("Bugs: 0 new")
    assert calls == [(now, data) for now in mondays]


def test_o10_4_the_section_comes_right_after_health(gh: Repo, data: Path, monkeypatch: pytest.MonkeyPatch,
                                                    calls: Calls) -> None:
    monkeypatch.setattr(digest_cli, "waiting_section", lambda items: "Waiting on you")
    monkeypatch.setattr(digest_cli, "message", lambda merges, day: "Merges to main")
    monkeypatch.setattr(digest_cli, "weekly_pick", boom)  # becomes a "Weekly spot check" line
    text = digest_cli.build(NOW, data)
    assert text is not None
    places = [text.index(s) for s in ("Waiting on you", "Merges to main", MARKER, "Bugs: ", "Weekly spot check")]
    assert places == sorted(places), text


def test_o10_4_a_section_that_cannot_be_built_leaves_the_rest(
    gh: Repo, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(now: datetime, data: Path) -> str:
        raise KeyError("x")

    monkeypatch.setattr(bugs_cli, "run", broken)
    text = digest_cli.build(NOW, data)
    assert text is not None and MARKER in text and "Health, 28 Dec to 3 Jan: " in text
    assert "Bugs: couldn't be built (KeyError). Check the digest run." in text


def test_o10_4_a_merge_that_breaks_200_tests_still_gives_a_whole_digest(
    gh: Repo, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return NOW.astimezone(tz)

    gh.pull(31, ago(2, 9), "Swap the cache for one that is shared by every page")
    gh.fail(1, "ci", ago(2), "Process completed with exit code 1.", job="python", step="Run pytest")
    name = "tests/acceptance/test_edition.py::test_e2_a_story_without_a_source_is_left_out_of_the_edition"
    gh.logs[10] = "".join(f"2027-01-02T06:30:01Z FAILED {name}[case-{n}] - no\n" for n in range(200))
    real = gh.api

    def api(path: str, *a: Any, **k: Any) -> object:
        if path == "pulls/31":
            return {**gh.pulls[0], "head": {"sha": "a" * 40}}
        return {"statuses": []} if path.startswith(f"commits/{'a' * 40}") else real(path, *a, **k)

    monkeypatch.setattr(guard_cli, "api", api)
    monkeypatch.setattr(digest_cli, "datetime", Clock)
    monkeypatch.setenv("DATA_DIR", str(data))
    assert digest_cli.main() == 0
    assert len(gh.posted) == 1 and len(gh.sent) == 3
    body = clean(gh.posted[0])
    assert len(gh.posted[0]) < 60_000, len(gh.posted[0])
    assert MARKER in body and "Health, 28 Dec to 3 Jan: " in body
    assert "\nBugs: 200 new, 200 regressions, 3 open" in body
    assert "Cut: " not in body, "short enough without cutting"


def test_o10_2_mondays_digest_files_the_draft(gh: Repo, data: Path) -> None:
    gh.fail(1, "daily", ago(1), "no space left")
    build: Callable[[datetime, Path], str | None] = digest_cli.build
    text = build(NOW, data)
    assert titles(gh) == [f"B1 {FULL_DISK}"]
    assert text is not None and f"- New: [B1 {FULL_DISK}]({gh.issues[0]['html_url']}), " in text
