"""Daily merge digest (issue M3). Pure: no network.

`message(merges)` builds the day's comment for the pinned "Merge digest" issue,
one line per merge, or None when nothing merged. `weekly_pick(merges, year,
week)` picks 2 low-risk merges for the owner to read in full, seeded by the ISO
week so a test can predict it.
"""
from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Merge:
    number: int
    title: str
    risk: str  # "low", "high" or "unknown" (from the `risk` status on the merged head)
    merger: str  # "enforcer" (the merger app) or "owner"
    url: str


def safe(title: str) -> str:
    """A PR title that can't break the link, hide text, ping anyone or cross-reference another repo."""
    out = title.replace("[", "(").replace("]", ")").replace("\n", " ").replace("<", "&lt;")
    return out.replace("@", "@\u200b").replace("#", "#\u200b")


def line(m: Merge) -> str:
    """One Markdown list line: `- [#N title](url): risk <risk>, merged by <merger>`."""
    return f"- [#{m.number} {safe(m.title)}]({m.url}): risk {m.risk}, merged by {m.merger}"


def message(merges: list[Merge], day: str) -> str | None:
    """The comment for one day (`day` as YYYY-MM-DD): a heading line, then one line per merge in the
    order given. None when there are no merges."""
    if not merges:
        return None
    count = f"{len(merges)} merge" + ("" if len(merges) == 1 else "s")
    return "\n".join([f"Merges to main, {day} ({count})", "", *(line(m) for m in merges)])


def weekly_pick(merges: list[Merge], year: int, week: int, k: int = 2) -> list[Merge]:
    """Up to k low-risk merges, chosen by random.Random(f"{year}-W{week:02d}") from the low-risk ones
    sorted by number, returned sorted by number. Fewer than k low-risk merges → all of them."""
    low = sorted((m for m in merges if m.risk == "low"), key=lambda m: m.number)
    if len(low) <= k:
        return low
    picked = random.Random(f"{year}-W{week:02d}").sample(low, k)  # noqa: S311 - a spot check, not security
    return sorted(picked, key=lambda m: m.number)


@dataclass(frozen=True)
class Waiting:
    """An open PR into main that needs the owner: high risk, or any PR while auto-merge is off."""

    number: int
    title: str
    url: str
    guard: str  # state of the `guard` status on the head: success, failure, pending, or "missing"
    ci: str  # conclusion of the newest `ci` run on the head, "" while running, or "missing"
    labelled: bool  # carries approved-by-owner
    risk: str = "high"  # main's risk rule; "low" ones are listed only while auto-merge is off


def waiting_section(items: list[Waiting]) -> str | None:
    """A "Waiting on you" block: a heading line, then one list line per PR in the order given,
    `- [#N title](url): <what he should do>`, where the action is "label, then merge once guard is green"
    when not labelled, "merge" when labelled and guard and ci are both success, and otherwise
    "labelled; waiting on guard <guard>, ci <ci>". Titles are escaped as in line(). None when empty."""
    if not items:
        return None
    out = [f"Waiting on you ({len(items)} PR" + ("" if len(items) == 1 else "s") + ")", ""]
    for w in items:
        if w.risk == "low":  # no label needed: low-risk paths are outside G4
            action = "merge" if w.guard == "success" and w.ci == "success" else (
                f"merge once guard and ci are green (now guard {w.guard}, ci {w.ci or 'running'})"
            )
            action += " (low risk)"
        elif not w.labelled:
            action = "label, then merge once guard is green"
        elif w.guard == "success" and w.ci == "success":
            action = "merge"
        else:
            action = f"labelled; waiting on guard {w.guard}, ci {w.ci or 'running'}"
        out.append(f"- [#{w.number} {safe(w.title)}]({w.url}): {action}")
    return "\n".join(out)
