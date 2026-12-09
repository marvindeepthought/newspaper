"""Posts the daily merge digest (issue M3). Runs only from main (digest.yml, on a schedule).

Lists PRs merged into main in the last 24 hours and comments on the "Merge
digest" issue named in ops/digest-issue.txt. On Mondays it adds the weekly pick
of 2 low-risk merges from last ISO week. Posts nothing when there is nothing.
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

from ops import guard_cli
from ops.digest import Merge, line, message, weekly_pick

ISSUE_FILE = "ops/digest-issue.txt"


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


def build(now: datetime) -> str | None:
    parts: list[str] = []
    daily = message(merged_between(now - timedelta(hours=24), now), now.date().isoformat())
    if daily:
        parts.append(daily)
    if now.isoweekday() == 1:
        monday = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        year, week, _ = monday.isocalendar()
        picks = weekly_pick(merged_between(monday, monday + timedelta(days=7)), year, week)
        if picks:
            parts.append(f"Weekly spot check, {year}-W{week:02d}: read these low-risk merges in full.\n\n"
                         + "\n".join(line(m) for m in picks))
    return "\n\n---\n\n".join(parts) if parts else None


def main() -> int:
    text = build(datetime.now(UTC))
    if text is None:
        print("No merges in the last 24 hours; nothing posted.")
        return 0
    guard_cli.api(f"issues/{issue_number()}/comments", "POST", {"body": text})
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
