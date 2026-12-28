"""O9-1 to O9-3: the weekly Health checks and their text (Role: test-author).

Contract: ops/README.md, "Weekly Health section (issue O9)". Pure: facts are built here, no clock, no network.
The week is 28 Dec 2026 to 3 Jan 2027, so it crosses a month and a year end.
"""
from __future__ import annotations

import re
import tomllib
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from ops import health
from ops.health import Day, Facts, Result, Run

ROOT = Path(__file__).resolve().parents[2]
IST = timezone(timedelta(hours=5, minutes=30))
TODAY = date(2027, 1, 4)
IDS = ["on_time", "worker_start", "stories", "lost", "cost", "feeds", "failed_runs", "punctual", "workflows",
       "flaky", "tokens"]
FEEDS = ("bbc-world", "livemint-news", "the-hindu-national")
CONFIG: dict[str, Any] = {
    "on_time": {"live_by": "07:00", "recovered": 1, "action": 2},
    "worker_start": {"at": "05:07", "within_minutes": 10, "recovered": 1, "action": 2},
    "stories": {"bar": 15, "recovered": 1, "action": 3},
    "lost": {"recovered_pct": 10, "action_pct": 20},
    "cost": {"day_usd": 0.50, "month_usd": 7.00},
    "punctual": {"at": "06:57", "within_minutes": 15, "recovered": 1, "action": 2},
    "flaky": {"action": 2},
    "tokens": {"recovered_days": 30, "action_days": 14, "dates": {"worker token": "2027-06-01"}},
    "report": {"first": "2027-01-04"},
}


def ist(day: date, clock: str) -> datetime:
    """That IST wall-clock time, given in UTC as GitHub gives it."""
    return datetime.combine(day, time.fromisoformat(clock), IST).astimezone(UTC)


def week(today: date = TODAY, **every: Any) -> tuple[Day, ...]:
    """Seven good days before `today`; `every` changes a field on all of them."""
    days = [today - timedelta(days=n) for n in range(7, 0, -1)]
    good: dict[str, Any] = {"stories": 18, "event": "workflow_dispatch", "selected": 20, "thin": 1, "usd": 0.125,
                            "feeds_seen": frozenset(FEEDS), "feeds_new": frozenset(FEEDS)}
    return tuple(Day(day=d, started=ist(d, "05:07:10"), live_at=ist(d, "05:41:00"), **{**good, **every})
                 for d in days)


def changed(n: int, days: tuple[Day, ...] | None = None, first: int = 0, **fields: Any) -> tuple[Day, ...]:
    """The week with `fields` changed on `n` days in a row."""
    base = list(days or week())
    for i in range(first, first + n):
        base[i] = replace(base[i], **fields)
    return tuple(base)


def mornings(skip: tuple[int, ...] = (), clock: str = "06:57:09", today: date = TODAY) -> tuple[datetime, ...]:
    """A start on each day of the week and on 20 Dec, long before it; `skip` leaves out days of the week."""
    days = [today - timedelta(days=15)] + [today - timedelta(days=7 - i) for i in range(7) if i not in skip]
    return tuple(ist(d, clock) for d in days)


def run(workflow: str, conclusion: str, day: int = 3, clock: str = "10:00") -> Run:
    return Run(workflow, ist(TODAY - timedelta(days=7 - day), clock), conclusion, "https://github.com/o/r/actions/runs/1")


def facts(**changes: Any) -> Facts:
    base: dict[str, Any] = {
        "today": TODAY, "days": week(), "month_usd": 0.375, "feeds": FEEDS,
        "runs": (run("ci", "success"), run("daily", "success", 4)),
        "morning_starts": mornings(), "digest_starts": mornings(),
        "workflows": {"ci": "active", "daily": "active"}, "flaky": {},
    }
    return Facts(**{**base, **changes})


def config(section: str = "", **values: Any) -> dict[str, Any]:
    out = deepcopy(CONFIG)
    if section:
        out[section].update(values)
    return out


def dates(**values: str) -> dict[str, Any]:
    return config("tokens", dates=values)


def results(f: Facts, c: dict[str, Any] | None = None) -> dict[str, Result]:
    return {r.id: r for r in health.checks(f, c or config())}


def status(check: str, f: Facts, c: dict[str, Any] | None = None) -> str:
    return results(f, c)[check].status


def soon(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


# One set of facts per check that gives each status. `None` where the contract says it can't happen.
RECOVERED: dict[str, tuple[Facts, dict[str, Any]]] = {
    "on_time": (facts(days=changed(1, live_at=ist(date(2026, 12, 28), "08:12"))), config()),
    "worker_start": (facts(days=changed(1, event="schedule", started=ist(date(2026, 12, 28), "09:00"))), config()),
    "stories": (facts(days=changed(1, stories=9)), config()),
    "lost": (facts(days=week(thin=3)), config()),  # 15%
    "cost": (facts(days=changed(1, usd=0.75)), config()),
    "feeds": (facts(days=changed(1, feeds_seen=frozenset(FEEDS[1:]), feeds_new=frozenset(FEEDS[1:]))), config()),
    "failed_runs": (facts(runs=(run("deploy-app", "failure", 2), run("deploy-app", "success", 3))), config()),
    "punctual": (facts(digest_starts=mornings(skip=(2,))), config()),
    "flaky": (facts(flaky={"test_wobbly": 1}), config()),
    "tokens": (facts(), dates(worker=soon(20))),
}
ACTION: dict[str, tuple[Facts, dict[str, Any]]] = {
    "on_time": (facts(days=changed(2, stories=None, live_at=None)), config()),
    "worker_start": (facts(days=changed(2, event="schedule")), config()),
    "stories": (facts(days=changed(3, stories=9)), config()),
    "lost": (facts(days=week(summary_failed=5)), config()),  # 25%
    "cost": (facts(month_usd=6.90), config()),
    "feeds": (facts(days=changed(1, first=6, feeds_seen=frozenset(FEEDS[1:]))), config()),
    "failed_runs": (facts(runs=(run("deploy-app", "success", 2), run("deploy-app", "failure", 3))), config()),
    "punctual": (facts(morning_starts=mornings(skip=(2, 5))), config()),
    "workflows": (facts(workflows={"ci": "active", "watchdog": "disabled_inactivity"}), config()),
    "flaky": (facts(flaky={"test_wobbly": 2}), config()),
    "tokens": (facts(), dates(worker=soon(3))),
}
UNKNOWN: dict[str, tuple[Facts, dict[str, Any]]] = {
    "on_time": (facts(days=changed(1, live_at=None)), config()),
    "worker_start": (facts(days=changed(1, started=None)), config()),
    "stories": (facts(days=None), config()),
    "lost": (facts(days=None), config()),
    "cost": (facts(month_usd=None), config()),
    "feeds": (facts(feeds=None), config()),
    "failed_runs": (facts(runs=None), config()),
    "punctual": (facts(morning_starts=None), config()),
    "workflows": (facts(workflows=None), config()),
    "flaky": (facts(flaky=None), config()),
    "tokens": (facts(), dates(worker="")),
}
FINDINGS = [pytest.param(name, *case, id=f"{name}-{kind}")
            for kind, table in (("recovered", RECOVERED), ("action", ACTION), ("unknown", UNKNOWN))
            for name, case in table.items()]


# ================================================================ O9-1: config and the four statuses


def test_o9_1_the_config_file_holds_every_threshold() -> None:
    got = health.load_config(ROOT / "config" / "health.toml")
    assert set(got) == set(CONFIG) | {"bugs"}, "[bugs] is issue O10's"
    for section, values in CONFIG.items():
        assert set(got[section]) == set(values), section
    assert got["tokens"]["dates"], "the tokens are named, dated or not"


def test_o9_1_load_config_reads_the_path_it_is_given(tmp_path: Path) -> None:
    path = tmp_path / "h.toml"
    path.write_text('[stories]\nbar = 3\n[tokens.dates]\n"a b" = "2027-02-01"\n', encoding="utf-8")
    assert health.load_config(path) == tomllib.loads(path.read_text(encoding="utf-8"))


def test_o9_1_a_good_week_is_ok_everywhere_in_the_tables_order() -> None:
    got = health.checks(facts(), config())
    assert [r.id for r in got] == IDS
    assert {r.id: r.status for r in got} == dict.fromkeys(IDS, "ok")
    assert len({r.title for r in got}) == len(IDS) and all(r.title.strip() and r.text.strip() for r in got)


@pytest.mark.parametrize("name", IDS)
def test_o9_1_each_status_of_each_check_and_no_other_check_changes(name: str) -> None:
    for want, table in (("recovered", RECOVERED), ("action", ACTION), ("unknown", UNKNOWN)):
        if name not in table:
            assert (name, want) == ("workflows", "recovered")
            continue
        assert status(name, *table[name]) == want, want


# ---------------------------------------------------------------- on_time


@pytest.mark.parametrize(("clock", "want"), [("07:00:00", "ok"), ("07:01:00", "recovered")])
def test_o9_1_on_time_edge_is_live_by(clock: str, want: str) -> None:
    f = facts(days=changed(1, live_at=ist(date(2026, 12, 28), clock)))
    assert status("on_time", f) == want


def test_o9_1_on_time_counts_late_days_missing_days_and_the_next_day() -> None:
    late = changed(1, live_at=ist(date(2026, 12, 28), "07:30"))
    assert status("on_time", facts(days=late)) == "recovered"
    assert status("on_time", facts(days=changed(1, late, first=3, stories=None, live_at=None))) == "action"
    next_morning = changed(1, first=2, live_at=ist(date(2026, 12, 31), "05:30"))  # 30 Dec's, a day late
    assert status("on_time", facts(days=next_morning)) == "recovered"


def test_o9_1_on_time_thresholds_come_from_the_config() -> None:
    f = facts(days=changed(2, live_at=ist(date(2026, 12, 28), "07:30")))
    f = replace(f, days=changed(1, f.days, first=1, live_at=ist(date(2026, 12, 29), "07:30")))
    assert status("on_time", f) == "action"
    assert status("on_time", f, config("on_time", live_by="07:45")) == "ok"
    assert status("on_time", f, config("on_time", action=3)) == "recovered"
    assert status("on_time", f, config("on_time", recovered=3, action=4)) == "ok"


# ---------------------------------------------------------------- worker_start


@pytest.mark.parametrize(
    ("clock", "want"),
    [("04:57:00", "ok"), ("05:17:00", "ok"), ("04:56:00", "recovered"), ("05:18:00", "recovered"),
     ("06:07:00", "recovered")],
)
def test_o9_1_worker_start_edges_before_and_after(clock: str, want: str) -> None:
    assert status("worker_start", facts(days=changed(1, started=ist(date(2026, 12, 28), clock)))) == want


def test_o9_1_worker_start_a_schedule_run_on_time_still_counts() -> None:
    assert status("worker_start", facts(days=changed(1, event="schedule"))) == "recovered"
    assert status("worker_start", facts(days=changed(2, event="schedule"))) == "action"


def test_o9_1_worker_start_thresholds_come_from_the_config() -> None:
    f = facts(days=changed(1, started=ist(date(2026, 12, 28), "05:30")))
    assert status("worker_start", f) == "recovered"
    assert status("worker_start", f, config("worker_start", within_minutes=23)) == "ok"
    assert status("worker_start", f, config("worker_start", action=1)) == "action"
    assert status("worker_start", facts(), config("worker_start", at="05:47")) == "action"


# ---------------------------------------------------------------- stories


@pytest.mark.parametrize(
    ("days", "stories", "want"),
    [(7, 15, "ok"), (1, 14, "recovered"), (2, 14, "recovered"), (3, 14, "action"), (1, None, "recovered"),
     (3, None, "action"), (1, 0, "recovered")],
)
def test_o9_1_stories_edges(days: int, stories: int | None, want: str) -> None:
    assert status("stories", facts(days=changed(days, stories=stories))) == want


def test_o9_1_stories_thresholds_come_from_the_config() -> None:
    f = facts(days=changed(3, stories=14))
    assert status("stories", f) == "action"
    assert status("stories", f, config("stories", bar=14)) == "ok"
    assert status("stories", f, config("stories", action=4)) == "recovered"


# ---------------------------------------------------------------- lost


def lost_week(thin: int = 0, failed: int = 0) -> Facts:
    """100 stories selected over the week, all on two days."""
    days = changed(1, week(selected=0, thin=0), selected=60, thin=thin)
    return facts(days=changed(1, days, first=4, selected=40, summary_failed=failed))


@pytest.mark.parametrize("cause", ["thin", "failed"])
@pytest.mark.parametrize(("n", "want"), [(0, "ok"), (10, "ok"), (11, "recovered"), (20, "recovered"), (21, "action")])
def test_o9_1_lost_edges_for_each_cause_over_the_week(cause: str, n: int, want: str) -> None:
    assert status("lost", lost_week(**{cause: n})) == want


def test_o9_1_lost_takes_the_bigger_cause_not_the_sum() -> None:
    assert status("lost", lost_week(thin=10, failed=10)) == "ok"
    assert status("lost", lost_week(thin=5, failed=21)) == "action"


def test_o9_1_lost_thresholds_come_from_the_config() -> None:
    assert status("lost", lost_week(thin=15)) == "recovered"
    assert status("lost", lost_week(thin=15), config("lost", recovered_pct=15)) == "ok"
    assert status("lost", lost_week(thin=15), config("lost", action_pct=14)) == "action"


# ---------------------------------------------------------------- cost


@pytest.mark.parametrize(("usd", "want"), [(0.50, "ok"), (0.51, "recovered")])
def test_o9_1_cost_edge_of_one_day(usd: float, want: str) -> None:
    assert status("cost", facts(days=changed(1, usd=usd))) == want


@pytest.mark.parametrize(
    ("today", "month_usd", "mean", "want"),
    [
        (TODAY, 3.50, 0.125, "ok"),  # 3.50 + 28 days x 0.125 = 7.00
        (TODAY, 3.51, 0.125, "action"),
        (date(2026, 12, 28), 6.50, 0.125, "ok"),  # 4 days left, today included
        (date(2026, 12, 28), 6.51, 0.125, "action"),
        (date(2027, 2, 1), 0.0, 0.25, "ok"),  # 28 days
        (date(2027, 3, 1), 0.0, 0.25, "action"),  # 31 days
        (date(2027, 1, 31), 6.75, 0.25, "ok"),  # the last day of the month still counts
        (date(2027, 1, 31), 6.76, 0.25, "action"),
    ],
)
def test_o9_1_cost_month_projection(today: date, month_usd: float, mean: float, want: str) -> None:
    f = facts(today=today, days=week(today, usd=mean), month_usd=month_usd)
    assert status("cost", f) == want


def test_o9_1_cost_projects_from_the_mean_of_the_seven_days() -> None:
    spiky = changed(1, week(usd=0.0), usd=0.49)  # mean 0.07, x 28 = 1.96
    assert status("cost", facts(days=spiky, month_usd=5.00)) == "ok"
    assert status("cost", facts(days=spiky, month_usd=5.10)) == "action"


def test_o9_1_cost_action_wins_over_a_dear_day() -> None:
    assert status("cost", facts(days=changed(1, usd=0.75), month_usd=7.5)) == "action"


def test_o9_1_cost_thresholds_come_from_the_config() -> None:
    f = facts(days=changed(1, usd=0.75))
    assert status("cost", f) == "recovered"
    assert status("cost", f, config("cost", day_usd=0.75)) == "ok"
    assert status("cost", f, config("cost", month_usd=1.0)) == "action"


def test_o9_1_cost_is_unknown_without_either_fact() -> None:
    assert status("cost", facts(month_usd=None)) == "unknown"
    assert status("cost", facts(days=None)) == "unknown"


# ---------------------------------------------------------------- feeds


def test_o9_1_feeds_down_earlier_or_on_the_latest_day() -> None:
    without = frozenset(FEEDS[1:])
    assert status("feeds", facts(days=changed(6, feeds_seen=without))) == "recovered"
    latest = facts(days=changed(1, first=6, feeds_seen=without))
    assert status("feeds", latest) == "action"
    assert FEEDS[0] in results(latest)["feeds"].text


def test_o9_1_feeds_stale_only_when_nothing_is_new_on_any_day() -> None:
    without = frozenset(FEEDS[1:])
    assert status("feeds", facts(days=week(feeds_new=without))) == "action"
    assert status("feeds", facts(days=changed(6, feeds_new=without))) == "ok"


def test_o9_1_feeds_looks_only_at_configured_feeds() -> None:
    dropped = facts(days=changed(1, first=6, feeds_seen=frozenset(FEEDS[1:])), feeds=FEEDS[1:])
    assert status("feeds", dropped) == "ok"
    assert status("feeds", facts(feeds=(*FEEDS, "never-seen"))) == "action"


# ---------------------------------------------------------------- failed_runs


@pytest.mark.parametrize("bad", ["failure", "timed_out", "startup_failure"])
def test_o9_1_failed_runs_newest_run_decides_whatever_the_order_given(bad: str) -> None:
    fixed = (run("deploy-app", "success", 4), run("deploy-app", bad, 3))
    broken = (run("deploy-app", bad, 4), run("deploy-app", "success", 3))
    for runs, want in ((fixed, "recovered"), (broken, "action")):
        assert status("failed_runs", facts(runs=runs)) == want
        assert status("failed_runs", facts(runs=runs[::-1])) == want
    assert "deploy-app" in results(facts(runs=broken))["failed_runs"].text


def test_o9_1_failed_runs_judges_each_workflow_alone() -> None:
    runs = (run("daily", "failure", 2), run("ci", "success", 5))
    assert status("failed_runs", facts(runs=runs)) == "action"


@pytest.mark.parametrize("skipped", ["cancelled", "skipped"])
def test_o9_1_failed_runs_ignores_cancelled_and_skipped(skipped: str) -> None:
    assert status("failed_runs", facts(runs=(run("ci", "success", 1), run("ci", skipped, 2)))) == "ok"
    assert status("failed_runs", facts(runs=(run("ci", "failure", 1), run("ci", skipped, 2)))) == "action"


def test_o9_1_failed_runs_leaves_out_guard_refusals_only() -> None:
    assert status("failed_runs", facts(runs=(run("guard", "failure"),))) == "ok"
    assert status("failed_runs", facts(runs=(run("guard-trigger", "failure"),))) == "action"


# ---------------------------------------------------------------- punctual


@pytest.mark.parametrize("which", ["morning_starts", "digest_starts"])
@pytest.mark.parametrize(("clock", "want"), [("06:42", "ok"), ("07:12", "ok"), ("06:41", "recovered"),
                                             ("07:13", "recovered")])
def test_o9_1_punctual_edges_for_each_workflow(which: str, clock: str, want: str) -> None:
    starts = (*mornings(skip=(3,)), ist(date(2026, 12, 31), clock))
    assert status("punctual", facts(**{which: starts})) == want


def test_o9_1_punctual_counts_days_not_runs() -> None:
    same = facts(morning_starts=mornings(skip=(3,)), digest_starts=mornings(skip=(3,)))
    assert status("punctual", same) == "recovered"
    two = facts(morning_starts=mornings(skip=(3,)), digest_starts=mornings(skip=(4,)))
    assert status("punctual", two) == "action"


def test_o9_1_punctual_leaves_out_days_before_the_first_morning_run() -> None:
    first = [ist(TODAY - timedelta(days=n), "06:57:05") for n in (3, 2, 1)]
    assert status("punctual", facts(morning_starts=tuple(first), digest_starts=tuple(first))) == "ok"
    assert status("punctual", facts(morning_starts=tuple(first), digest_starts=tuple(first[1:]))) == "recovered"
    assert status("punctual", facts(morning_starts=tuple(first), digest_starts=())) == "action"
    # A trial run at another time of day is not "such a run", so it doesn't start the count.
    trial = (ist(TODAY - timedelta(days=6), "15:00"), *first)
    assert status("punctual", facts(morning_starts=trial, digest_starts=tuple(first))) == "ok"


def test_o9_1_punctual_needs_action_when_there_was_never_a_morning_run() -> None:
    assert status("punctual", facts(morning_starts=())) == "action"
    assert status("punctual", facts(morning_starts=mornings(clock="12:00"))) == "action"


@pytest.mark.parametrize("which", ["morning_starts", "digest_starts"])
def test_o9_1_punctual_is_unknown_when_either_list_is(which: str) -> None:
    assert status("punctual", facts(**{which: None})) == "unknown"


def test_o9_1_punctual_thresholds_come_from_the_config() -> None:
    f = facts(morning_starts=(*mornings(skip=(3,)), ist(date(2026, 12, 31), "07:20")))
    assert status("punctual", f) == "recovered"
    assert status("punctual", f, config("punctual", within_minutes=23)) == "ok"
    assert status("punctual", f, config("punctual", action=1)) == "action"
    assert status("punctual", facts(), config("punctual", at="07:57")) == "action"


# ---------------------------------------------------------------- workflows, flaky, tokens


@pytest.mark.parametrize("state", ["disabled_manually", "disabled_inactivity", "deleted"])
def test_o9_1_workflows_any_state_but_active(state: str) -> None:
    got = results(facts(workflows={"ci": "active", "watchdog": state}))["workflows"]
    assert got.status == "action" and "watchdog" in got.text


def test_o9_1_flaky_edges_and_threshold() -> None:
    assert status("flaky", facts(flaky={"test_a": 1, "test_b": 1})) == "recovered", "no test twice"
    twice = facts(flaky={"test_a": 1, "test_b": 2})
    assert status("flaky", twice) == "action" and "test_b" in results(twice)["flaky"].text
    assert status("flaky", twice, config("flaky", action=3)) == "recovered"


@pytest.mark.parametrize(("tests", "more"), [(5, 0), (6, 1), (600, 595)])
def test_o9_2_the_flaky_line_names_at_most_five_tests(tests: int, more: int) -> None:
    names = [f"test_n{n:03d}" for n in range(tests)]
    text = results(facts(flaky=dict.fromkeys(names, 1)))["flaky"].text
    assert sum(name in text for name in names) == 5, text[:500]
    assert re.findall(r" and (\d+) more", text) == ([str(more)] if more else [])


@pytest.mark.parametrize(
    ("days", "want"),
    [(31, "ok"), (30, "recovered"), (15, "recovered"), (14, "action"), (0, "action"), (-1, "action")],
)
def test_o9_1_tokens_edges(days: int, want: str) -> None:
    got = results(facts(), dates(near=soon(days), far=soon(200)))["tokens"]
    assert got.status == want
    assert want == "ok" or "near" in got.text


@pytest.mark.parametrize(("other", "want"), [(200, "unknown"), (20, "recovered"), (3, "action"), (-5, "action")])
def test_o9_1_tokens_an_empty_date_is_unknown_unless_another_is_near(other: int, want: str) -> None:
    assert status("tokens", facts(), dates(a="", b=soon(other))) == want
    assert status("tokens", facts(), dates(b=soon(other), a="")) == want


def test_o9_1_tokens_thresholds_come_from_the_config() -> None:
    near = config("tokens", dates={"a": soon(20)})
    assert status("tokens", facts(), near) == "recovered"
    near["tokens"]["recovered_days"] = 19
    assert status("tokens", facts(), near) == "ok"
    near["tokens"].update(recovered_days=30, action_days=20)
    assert status("tokens", facts(), near) == "action"


# ================================================================ O9-2: one broken check never stops the rest

DEPENDS = {
    "days": {"on_time", "worker_start", "stories", "lost", "cost", "feeds"},
    "month_usd": {"cost"}, "feeds": {"feeds"}, "runs": {"failed_runs"}, "morning_starts": {"punctual"},
    "digest_starts": {"punctual"}, "workflows": {"workflows"}, "flaky": {"flaky"},
}


@pytest.mark.parametrize("fact", DEPENDS)
@pytest.mark.parametrize("value", [None, object()], ids=["None", "raises"])
def test_o9_2_a_missing_or_broken_fact_makes_only_its_checks_unknown(fact: str, value: object) -> None:
    got = health.checks(facts(**{fact: value}), config())
    assert [r.id for r in got] == IDS
    assert {r.id for r in got if r.status == "unknown"} == DEPENDS[fact]
    assert {r.id for r in got if r.status == "ok"} == set(IDS) - DEPENDS[fact]


def test_o9_2_with_every_fact_missing_all_checks_still_answer() -> None:
    got = health.checks(Facts(today=TODAY), config())
    assert [r.id for r in got] == IDS
    assert {r.status for r in got if r.id != "tokens"} == {"unknown"}
    assert got[-1].status == "ok", "the token dates are in the config"


@pytest.mark.parametrize(
    "name", ["on_time", "worker_start", "stories", "lost", "cost", "punctual", "tokens"])
def test_o9_2_a_missing_config_section_makes_only_its_check_unknown(name: str) -> None:
    broken = config()
    del broken[name]
    got = health.checks(facts(), broken)
    assert {r.id: r.status for r in got} == {i: "unknown" if i == name else "ok" for i in IDS}


def test_o9_2_a_date_that_is_not_a_date_makes_only_tokens_unknown() -> None:
    got = results(facts(), dates(a="next spring"))
    assert {i for i, r in got.items() if r.status != "ok"} == {"tokens"}
    assert got["tokens"].status == "unknown"


# ================================================================ O9-3: first action and runbook


@pytest.mark.parametrize(("name", "f", "c"), FINDINGS)
def test_o9_3_every_finding_says_what_was_seen_and_the_first_action(name: str, f: Facts, c: dict[str, Any]) -> None:
    got = results(f, c)[name]
    assert got.status != "ok"
    assert got.text.strip() and got.action.strip()
    if got.status != "unknown" and name != "workflows":
        assert re.search(r"\d", got.text), f"the numbers: {got.text!r}"


def test_o9_3_a_check_that_raised_has_an_action_too() -> None:
    broken: Any = object()
    for r in health.checks(Facts(TODAY, broken, broken, broken, broken, broken, broken, broken, broken), {}):
        assert r.status == "unknown" and r.text.strip() and r.action.strip(), r.id


def test_o9_3_a_checks_title_is_the_same_in_every_status() -> None:
    titles = {r.id: r.title for r in health.checks(facts(), config())}
    for table in (RECOVERED, ACTION, UNKNOWN):
        for name, case in table.items():
            assert results(*case)[name].title == titles[name]


@pytest.mark.parametrize("name", IDS)
def test_o9_3_the_runbook_has_a_heading_for_every_check(name: str) -> None:
    title = results(facts())[name].title
    runbook = ROOT / "docs" / "runbook.md"
    assert runbook.is_file(), "docs/runbook.md"
    lines = [ln.rstrip() for ln in runbook.read_text(encoding="utf-8").splitlines()]
    assert lines.count(f"## {title}") == 1, title


# ================================================================ the section's text

MADE = [
    Result("a", "Edition on time", "action", "2 of 7 days late.", "Open the daily run."),
    Result("b", "Run cost", "ok", "$0.12 a day."),
    Result("c", "Flaky tests", "recovered", "1 test, once.", "Nothing now."),
    Result("d", "Token expiry", "unknown", "1 date not known.", "Fill in the date."),
    Result("e", "Stories per edition", "action", "3 of 7 days under 15.", "Read the run log."),
    Result("f", "Feeds", "ok", "12 of 12 seen."),
]


def heading(line: str) -> str:
    return line.strip().strip("#*:_ ")


def slug(title: str) -> str:
    """GitHub's anchor for a heading."""
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


def test_o9_2_section_starts_with_the_marker_and_the_counts() -> None:
    lines = health.section(MADE, TODAY).splitlines()
    assert lines[0] == "<!-- health:2027-W01 -->"
    assert next(ln for ln in lines[1:] if ln.strip()) == (
        "Health, 28 Dec to 3 Jan: 2 need action, 1 recovered, 1 unknown, 2 fine")


@pytest.mark.parametrize(
    ("today", "marker", "span"),
    [
        (date(2026, 12, 28), "2026-W53", "21 Dec to 27 Dec"),
        (date(2027, 1, 1), "2026-W53", "25 Dec to 31 Dec"),  # a 2027 date in an ISO week of 2026
        (date(2027, 2, 1), "2027-W05", "25 Jan to 31 Jan"),
        (date(2027, 3, 1), "2027-W09", "22 Feb to 28 Feb"),
        (date(2027, 3, 8), "2027-W10", "1 Mar to 7 Mar"),
    ],
)
def test_o9_2_section_dates_and_iso_week(today: date, marker: str, span: str) -> None:
    text = health.section(MADE, today)
    assert text.startswith(f"<!-- health:{marker} -->\n")
    assert f"\nHealth, {span}: 2 need action" in text


def test_o9_3_section_groups_findings_with_action_and_runbook_link() -> None:
    lines = [ln for ln in health.section(MADE, TODAY).splitlines() if ln.strip()]
    order = [heading(ln) for ln in lines if heading(ln) in ("Needs action", "Recovered", "Couldn't check")]
    assert order == ["Needs action", "Recovered", "Couldn't check"]
    where = {heading(ln): i for i, ln in enumerate(lines)}
    items = {r.title: i for r in MADE for i, ln in enumerate(lines) if ln.startswith(f"- **{r.title}**: ")}
    assert set(items) == {r.title for r in MADE if r.status != "ok"}
    assert where["Needs action"] < items["Edition on time"] < items["Stories per edition"] < where["Recovered"]
    assert where["Recovered"] < items["Flaky tests"] < where["Couldn't check"] < items["Token expiry"]
    for r in MADE:
        if r.status == "ok":
            continue
        line = lines[items[r.title]]
        assert line.startswith(f"- **{r.title}**: {r.text} First: {r.action}")
        # A relative link in an issue comment doesn't reach the repo's files, so it must be a full address.
        assert re.search(rf"\]\(https://github\.com/[^)\s]+/docs/runbook\.md#{re.escape(slug(r.title))}\)", line), line
    assert lines[-1] == "Fine: Run cost, Feeds"


def test_o9_2_section_leaves_out_empty_parts() -> None:
    all_fine = health.section([r for r in MADE if r.status == "ok"], TODAY)
    assert "Health, 28 Dec to 3 Jan: 0 need action, 0 recovered, 0 unknown, 2 fine" in all_fine
    assert not {heading(ln) for ln in all_fine.splitlines()} & {"Needs action", "Recovered", "Couldn't check"}
    assert all_fine.rstrip().endswith("Fine: Run cost, Feeds")
    none_fine = health.section([MADE[0]], TODAY)
    assert "Needs action" in {heading(ln) for ln in none_fine.splitlines()}
    assert "\nFine:" not in none_fine and "0 fine" in none_fine


NASTY = "deck.spec.ts @someone [here](https://evil.test) <!-- o/r#3\n- **Fake**: line"


@pytest.mark.parametrize(
    ("check", "f"),
    [("flaky", facts(flaky={NASTY: 2})), ("flaky", facts(flaky={NASTY: 1})),
     ("workflows", facts(workflows={NASTY: "disabled_manually"})),
     ("failed_runs", facts(runs=(run(NASTY, "failure"),))),
     ("failed_runs", facts(runs=(run(NASTY, "failure", 2), run(NASTY, "success", 3))))],
    ids=["flaky-action", "flaky-recovered", "workflows", "failed-action", "failed-recovered"],
)
def test_o9_2_outside_names_cannot_ping_hide_text_or_break_the_list(check: str, f: Facts) -> None:
    got = health.checks(f, config())
    title = next(r.title for r in got if r.id == check)
    text = health.section(got, TODAY)
    line = next(ln for ln in text.splitlines() if ln.startswith(f"- **{title}**"))
    assert "deck.spec.ts" in line and "someone" in line, "the name is shown"
    assert "@someone" not in text and "r#3" not in text and "[here](" not in text
    assert text.count("<!--") == 1, "only the marker"
    assert not any(ln.startswith("- **Fake**") for ln in text.splitlines())
