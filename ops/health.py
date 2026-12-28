"""The weekly Health section (issue O9). Pure: no network, no files but the config.
Contract: ops/README.md, "Weekly Health section (issue O9)"."""
from __future__ import annotations

import re
import tomllib
from calendar import monthrange
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Literal

from ops.digest import safe

Status = Literal["ok", "recovered", "action", "unknown"]
Config = dict[str, Any]
Verdict = tuple[Status, str]

IST = timezone(timedelta(hours=5, minutes=30))
RUNBOOK = "https://github.com/marvindeepthought/newspaper/blob/main/docs/runbook.md"
BAD = ("failure", "timed_out", "startup_failure")
IGNORED = ("cancelled", "skipped")
MAX_LISTED = 5  # names on one line; the digest is one GitHub comment


@dataclass(frozen=True)
class Day:
    """One IST day, from the data branch and that day's `daily` runs."""

    day: date
    stories: int | None = None  # in the day's latest edition; None: no edition
    event: str | None = None  # the first run's trigger: "workflow_dispatch" or "schedule"
    started: datetime | None = None  # when the first run was created
    live_at: datetime | None = None  # when the first successful deploy finished
    selected: int = 0  # stories selected, promoted reserves that were tried included
    thin: int = 0  # of those, dropped for a thin source
    summary_failed: int = 0  # of those, dropped because the summary failed
    usd: float = 0.0
    feeds_seen: frozenset[str] = frozenset()  # feeds with any row in the run log
    feeds_new: frozenset[str] = frozenset()  # feeds with a row inside the news window


@dataclass(frozen=True)
class Run:
    """One finished workflow run on main."""

    workflow: str
    created: datetime
    conclusion: str
    url: str


@dataclass(frozen=True)
class Facts:
    """What the checks look at. None: it couldn't be read. `days` holds the 7 days before `today`, oldest first."""

    today: date
    days: tuple[Day, ...] | None = None
    month_usd: float | None = None  # model cost from the 1st of today's month to yesterday
    feeds: tuple[str, ...] | None = None  # configured feed ids
    runs: tuple[Run, ...] | None = None
    morning_starts: tuple[datetime, ...] | None = None  # creation times of every dispatched `morning` run
    digest_starts: tuple[datetime, ...] | None = None  # the same for `digest`
    workflows: Mapping[str, str] | None = None  # workflow name to GitHub's state
    flaky: Mapping[str, int] | None = None  # test name to how often it failed, then passed on one commit


@dataclass(frozen=True)
class Result:
    id: str
    title: str
    status: Status
    text: str
    action: str = ""


class Unread(Exception):
    """A fact the check needs is missing."""


def need[T](value: T | None) -> T:
    if value is None:
        raise Unread
    return value


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        return tomllib.load(f)


def _short(day: date) -> str:
    return f"{day.day} {day:%b}"


def _days(days: Iterable[date]) -> str:
    return ", ".join(_short(d) for d in days)


def _by_count(count: int, cfg: Config) -> Status:
    if count >= cfg["action"]:
        return "action"
    return "recovered" if count >= cfg["recovered"] else "ok"


def _clock(day: date, at: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(at), IST)


def _near(moment: datetime, day: date, cfg: Config) -> bool:
    return abs(moment - _clock(day, cfg["at"])) <= timedelta(minutes=cfg["within_minutes"])


def on_time(facts: Facts, config: Config) -> Verdict:
    cfg = config["on_time"]
    days = need(facts.days)
    late = [d.day for d in days if d.stories is None or need(d.live_at) > _clock(d.day, cfg["live_by"])]
    if not late:
        return "ok", f"live by {cfg['live_by']} on all {len(days)} days"
    return _by_count(len(late), cfg), f"late or missing on {len(late)} of {len(days)} days ({_days(late)})."


def worker_start(facts: Facts, config: Config) -> Verdict:
    cfg = config["worker_start"]
    days = need(facts.days)
    missed = [
        d.day
        for d in days
        if d.stories is None or need(d.event) != "workflow_dispatch" or not _near(need(d.started), d.day, cfg)
    ]
    if not missed:
        return "ok", f"started at about {cfg['at']} on all {len(days)} days"
    return _by_count(len(missed), cfg), (
        f"no start near {cfg['at']} on {len(missed)} of {len(days)} days ({_days(missed)})."
    )


def stories(facts: Facts, config: Config) -> Verdict:
    cfg = config["stories"]
    days = need(facts.days)
    counts = [d.stories or 0 for d in days]
    short = sum(c < cfg["bar"] for c in counts)
    text = f"{short} of {len(days)} days under {cfg['bar']} stories (median {median(counts):g})."
    return _by_count(short, cfg), text


def lost(facts: Facts, config: Config) -> Verdict:
    cfg = config["lost"]
    days = need(facts.days)
    selected = sum(d.selected for d in days)
    if not selected:
        raise Unread
    causes = {"a thin source": sum(d.thin for d in days), "a failed summary": sum(d.summary_failed for d in days)}
    cause, count = max(causes.items(), key=lambda c: c[1])
    share = 100 * count / selected
    text = f"{share:.0f}% of selected stories ({count} of {selected}) lost to {cause}."
    if share > cfg["action_pct"]:
        return "action", text
    return ("recovered" if share > cfg["recovered_pct"] else "ok"), text


def cost(facts: Facts, config: Config) -> Verdict:
    cfg = config["cost"]
    days = need(facts.days)
    left = monthrange(facts.today.year, facts.today.month)[1] - facts.today.day + 1
    projection = need(facts.month_usd) + sum(d.usd for d in days) / len(days) * left
    top = max(days, key=lambda d: d.usd)
    text = f"month heading for ${projection:.2f}; dearest day ${top.usd:.2f} ({_short(top.day)})."
    if projection > cfg["month_usd"]:
        return "action", text
    return ("recovered" if top.usd > cfg["day_usd"] else "ok"), text


def feeds(facts: Facts, config: Config) -> Verdict:
    days = need(facts.days)
    names = need(facts.feeds)
    ran = [d for d in days if d.feeds_seen]
    if not ran:
        raise Unread
    down = [f for f in names if f not in ran[-1].feeds_seen]
    stale = [f for f in names if f not in down and not any(f in d.feeds_new for d in ran)]
    blips = [f for f in names if f not in down and any(f not in d.feeds_seen for d in ran)]
    parts = []
    if down:
        parts.append(f"{len(down)} of {len(names)} down: {', '.join(down)}")
    if stale:
        parts.append(f"{len(stale)} with nothing new all week: {', '.join(stale)}")
    if blips:
        parts.append(f"{len(blips)} failed, then came back: {', '.join(blips)}")
    if not parts:
        return "ok", f"all {len(names)} feeds answered with news"
    return ("action" if down or stale else "recovered"), "; ".join(parts) + "."


def failed_runs(facts: Facts, config: Config) -> Verdict:
    by_name: dict[str, list[Run]] = {}
    for run in sorted(need(facts.runs), key=lambda r: r.created):
        if run.workflow != "guard" and run.conclusion not in IGNORED:
            by_name.setdefault(run.workflow, []).append(run)
    red: list[str] = []
    recovered: list[str] = []
    for name, runs in sorted(by_name.items()):
        bad = [r for r in runs if r.conclusion in BAD]
        if bad:
            (red if runs[-1].conclusion in BAD else recovered).append(
                f"{safe(name)} ({len(bad)} failed, [latest]({bad[-1].url}))"
            )
    if not red and not recovered:
        return "ok", "no failed runs on main"
    parts = []
    if red:
        parts.append(f"still failing: {', '.join(red)}")
    if recovered:
        parts.append(f"failed, then passed: {', '.join(recovered)}")
    return ("action" if red else "recovered"), "; ".join(parts) + "."


def punctual(facts: Facts, config: Config) -> Verdict:
    cfg = config["punctual"]
    morning, digest = need(facts.morning_starts), need(facts.digest_starts)
    on_the_dot = [s.astimezone(IST).date() for s in morning if _near(s, s.astimezone(IST).date(), cfg)]
    if not on_the_dot:
        return "action", "the Worker has never started the morning check."
    first = min(on_the_dot)
    week = [facts.today - timedelta(days=n) for n in range(7, 0, -1)]
    counted = [d for d in week if d >= first]
    missed = [d for d in counted if not all(any(_near(s, d, cfg) for s in starts) for starts in (morning, digest))]
    if not missed:
        return "ok", f"both started at about {cfg['at']} on all {len(counted)} days"
    return _by_count(len(missed), cfg), (
        f"no start near {cfg['at']} on {len(missed)} of {len(counted)} days ({_days(missed)})."
    )


def workflows(facts: Facts, config: Config) -> Verdict:
    states = need(facts.workflows)
    off = [f"{safe(name)} ({safe(state)})" for name, state in sorted(states.items()) if state != "active"]
    if off:
        return "action", f"switched off: {', '.join(off)}."
    return "ok", f"all {len(states)} on"


def flaky(facts: Facts, config: Config) -> Verdict:
    seen = {name: n for name, n in need(facts.flaky).items() if n > 0}
    if not seen:
        return "ok", "none"
    ranked = sorted(seen.items(), key=lambda t: (-t[1], t[0]))
    listed = ", ".join(f"{safe(name)} ({n})" for name, n in ranked[:MAX_LISTED])
    if len(ranked) > MAX_LISTED:
        listed += f" and {len(ranked) - MAX_LISTED} more"
    status: Status = "action" if max(seen.values()) >= config["flaky"]["action"] else "recovered"
    return status, f"failed, then passed on the same commit: {listed}."


def tokens(facts: Facts, config: Config) -> Verdict:
    cfg = config["tokens"]
    unknown: list[str] = []
    known: list[tuple[int, str]] = []
    for name, raw in cfg["dates"].items():
        if not raw:
            unknown.append(name)
            continue
        left = (date.fromisoformat(raw) - facts.today).days
        when = f"expired {_short(date.fromisoformat(raw))}" if left < 0 else f"{left} days left"
        known.append((left, f"{name}: {when}"))
    known.sort()
    near = [text for left, text in known if left <= cfg["recovered_days"]]
    text = "; ".join(near + [f"{name}: date not recorded" for name in unknown]) + "."
    if known and known[0][0] <= cfg["action_days"]:
        return "action", text
    if near:
        return "recovered", text
    if unknown or not known:
        return "unknown", text if unknown else "no dates recorded."
    return "ok", known[0][1]


Check = Callable[[Facts, Config], Verdict]
# id, title, what to do first. Each title is a heading in docs/runbook.md.
CHECKS: tuple[tuple[str, str, Check, str], ...] = (
    ("on_time", "Edition live by 7 AM", on_time, "open the late day's daily run and see when it started."),
    ("worker_start", "Edition started by the Worker", worker_start,
     "look at the Worker's cron log in Cloudflare; a 401 means its GitHub token expired."),
    ("stories", "Stories per edition", stories, "compare with the lost-stories line, then ask a thread for the drops."),
    ("lost", "Stories lost to one cause", lost, "ask a thread to list the drops from the run logs."),
    ("cost", "Model cost", cost, "ask a thread which step grew, from the week's cost logs."),
    ("feeds", "Feeds", feeds, "open the feed's address in a browser; if it is gone, ask for a replacement."),
    ("failed_runs", "Failed runs on main", failed_runs, "open the linked run and read its last error."),
    ("punctual", "Morning check and digest on time", punctual,
     "look at the Worker's cron log in Cloudflare for the 6:57 start."),
    ("workflows", "Workflows switched on", workflows, "Actions tab, pick the workflow, Enable workflow."),
    ("flaky", "Flaky tests", flaky, "ask a thread to find the cause; never skip the test."),
    ("tokens", "Token expiry", tokens, "make a new token before the date, or record the missing date."),
)


def checks(facts: Facts, config: Config) -> list[Result]:
    """One Result per check, in table order. A check that can't be computed is `unknown`."""
    out: list[Result] = []
    for id_, title, check, action in CHECKS:
        try:
            status, text = check(facts, config)
        except Unread:
            status, text = "unknown", "the facts for this couldn't be read."
        except Exception as e:  # one broken check must not hide the others
            status, text = "unknown", f"the check failed ({type(e).__name__})."
        out.append(Result(id_, title, status, text, "" if status == "ok" else action))
    return out


def anchor(title: str) -> str:
    """GitHub's link target for a heading made of letters, digits and spaces."""
    return re.sub(r"[^a-z0-9 -]", "", title.lower()).replace(" ", "-")


def marker(today: date) -> str:
    year, week, _ = today.isocalendar()
    return f"<!-- health:{year}-W{week:02d} -->"


def section(results: list[Result], today: date) -> str:
    """The Markdown block for the 7 days before `today`."""
    groups: dict[Status, list[Result]] = {"action": [], "recovered": [], "unknown": [], "ok": []}
    for r in results:
        groups[r.status].append(r)
    count = {status: len(items) for status, items in groups.items()}
    out = [
        marker(today),
        f"Health, {_short(today - timedelta(days=7))} to {_short(today - timedelta(days=1))}: "
        f"{count['action']} need action, {count['recovered']} recovered, "
        f"{count['unknown']} unknown, {count['ok']} fine",
    ]
    headings: tuple[tuple[Status, str], ...] = (
        ("action", "Needs action"), ("recovered", "Recovered"), ("unknown", "Couldn't check"),
    )
    for status, heading in headings:
        if groups[status]:
            out += ["", heading, ""]
            out += [
                f"- **{r.title}**: {r.text} First: {r.action} ([runbook]({RUNBOOK}#{anchor(r.title)}))"
                for r in groups[status]
            ]
    if groups["ok"]:
        out += ["", "Fine: " + ", ".join(r.title for r in groups["ok"])]
    return "\n".join(out)
