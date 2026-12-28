"""Posts the daily merge digest (issue M3). Runs only from main (digest.yml:
dispatched at 06:57 IST, with a late schedule as backup).

Lists PRs merged into main in the last 24 hours and comments on the "Merge
digest" issue named in ops/digest-issue.txt. On Mondays it adds the weekly pick
of 2 low-risk merges from last ISO week the Health section (issue O9) and the Bugs section (issue O10,
which also files the draft bug issues), so a Monday
always posts. On other days it posts nothing when there is nothing.
"""
from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from ops import bugs_cli, guard_cli, health_cli, merge_cli
from ops.digest import Merge, Waiting, line, message, waiting_section, weekly_pick

ISSUE_FILE = "ops/digest-issue.txt"
MAX_COMMENT = 60_000
IST = timezone(timedelta(hours=5, minutes=30))


def issue_number(path: str = ISSUE_FILE) -> int:
    with open(path) as f:
        return int(f.read().strip())


def when(pr: dict[str, object]) -> datetime | None:
    value = pr.get("merged_at")
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


def risk_of(status: object) -> str:
    """First word of the `risk` status on the merged head: low, high, else unknown."""
    if isinstance(status, dict):
        for s in status.get("statuses") or []:
            if isinstance(s, dict) and s.get("context") == "risk":
                word = str(s.get("description") or "").split(":")[0].strip()
                return word if word in ("low", "high") else "unknown"
    return "unknown"


def merger_of(pr: dict[str, object]) -> str:
    by = pr.get("merged_by")
    login = str(by.get("login", "")) if isinstance(by, dict) else ""
    return "enforcer" if login.endswith("[bot]") else "owner"


def to_merge(pr: dict[str, object]) -> Merge:
    full = guard_cli.api(f"pulls/{pr['number']}")
    full = full if isinstance(full, dict) else pr
    head = guard_cli.head_sha(full)
    return Merge(
        number=int(str(full["number"])),
        title=str(full.get("title", "")),
        risk=risk_of(guard_cli.api(f"commits/{head}/status")) if head else "unknown",
        merger=merger_of(full),
        url=str(full.get("html_url", "")),
    )


def merged_between(start: datetime, end: datetime) -> list[Merge]:
    prs = guard_cli.pages("pulls?state=closed&base=main&sort=updated&direction=desc", limit=5)
    hits = [p for p in prs if (t := when(p)) is not None and start <= t < end]
    hits.sort(key=lambda p: str(p.get("merged_at")))
    return [to_merge(p) for p in hits]


def state_of(combined: object, context: str) -> str:
    if isinstance(combined, dict):
        for s in combined.get("statuses") or []:
            if isinstance(s, dict) and s.get("context") == context:
                return str(s.get("state"))
    return "missing"


def waiting_prs() -> list[Waiting]:
    """Open PRs that need him: those main's risk rule rates high (or can't rate), and, while auto-merge
    is off (main's config/automerge.yaml), every open PR into main."""
    auto = merge_cli.enabled()
    out: list[Waiting] = []
    for item in guard_cli.pages("pulls?state=open&base=main&sort=created&direction=asc", limit=3):
        number = int(str(item["number"]))
        if item.get("draft"):
            continue
        try:
            pr = guard_cli.api(f"pulls/{number}")
            assert isinstance(pr, dict)
            level, _ = guard_cli.rate_pr(number, pr)
        except Exception:
            pr, level = item, "high"
        if level == "low" and auto:
            continue  # the merger's job
        head = guard_cli.head_sha(pr)
        try:
            status = guard_cli.api(f"commits/{head}/status")
            runs = guard_cli.pages(f"actions/runs?head_sha={head}&event=pull_request", key="workflow_runs", limit=1)
        except Exception:
            status, runs = None, []
        raw = pr.get("labels")
        labels = raw if isinstance(raw, list) else []
        out.append(
            Waiting(
                number=number,
                title=str(pr.get("title", "")),
                url=str(pr.get("html_url", "")),
                guard=state_of(status, "guard"),
                ci=merge_cli.latest_conclusions(runs).get("ci", "missing"),
                labelled=any(isinstance(x, dict) and x.get("name") == "approved-by-owner" for x in labels),
                risk=level,
            )
        )
    return out


def build(now: datetime, data: Path) -> str | None:
    parts: list[str] = []
    report_day = now.astimezone(IST).isoweekday() == 1
    try:
        waiting = waiting_section(waiting_prs())
    except Exception as e:  # the merge list still goes out
        waiting = f"Waiting on you: couldn't list open PRs ({type(e).__name__}); check the PR list."
    if waiting:
        parts.append(waiting)
    try:
        daily = message(merged_between(now - timedelta(hours=24), now), now.date().isoformat())
    except Exception as e:
        if not report_day:
            raise
        daily = f"Merges to main: couldn't list them ({type(e).__name__}); check the PR list."
    if daily:
        parts.append(daily)
    if report_day:
        try:
            parts.append(health_cli.report(now, data))
        except Exception as e:
            parts.append(health_cli.not_built(now, e))
        try:
            parts.append(bugs_cli.run(now, data))
        except Exception as e:
            parts.append(f"Bugs: couldn't be built ({type(e).__name__}). Check the digest run.")
    if now.isoweekday() == 1:
        monday = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        year, week, _ = monday.isocalendar()
        try:
            picks = weekly_pick(merged_between(monday, monday + timedelta(days=7)), year, week)
        except Exception as e:  # the Health section still goes out
            picks = []
            parts.append(f"Weekly spot check: couldn't list last week's merges ({type(e).__name__}).")
        if picks:
            parts.append(f"Weekly spot check, {year}-W{week:02d}: read these low-risk merges in full.\n\n"
                         + "\n".join(line(m) for m in picks))
    return "\n\n---\n\n".join(parts) if parts else None


def posted_today(now: datetime) -> bool:
    """Whether the digest bot already commented since 00:00 IST today (issue O8). False when the
    comments can't be read: a second digest is better than none."""
    start = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    since = start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        comments = guard_cli.pages(f"issues/{issue_number()}/comments?since={since}")
    except Exception as e:
        print(f"Couldn't read today's comments ({type(e).__name__}); posting anyway.")
        return False
    for c in comments:  # `since` filters on updated_at, so the creation time is checked here
        user = c.get("user")
        created = datetime.fromisoformat(str(c.get("created_at")).replace("Z", "+00:00"))
        if isinstance(user, dict) and user.get("login") == "github-actions[bot]" and created >= start:
            return True
    return False


def fit(text: str) -> str:
    """GitHub refuses a comment over 65,536 characters, and a refused digest is no digest."""
    if len(text) <= MAX_COMMENT:
        return text
    return text[:MAX_COMMENT].rpartition("\n")[0] + "\n\nCut: this digest was too long for one comment."


def main() -> int:
    now = datetime.now(UTC)
    if posted_today(now):
        print("Digest already posted today; nothing posted.")
        return 0
    text = build(now, Path(os.environ.get("DATA_DIR", "data")))
    if text is None:
        print("No merges in the last 24 hours; nothing posted.")
        return 0
    guard_cli.api(f"issues/{issue_number()}/comments", "POST", {"body": fit(text)})
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
