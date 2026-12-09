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


def line(m: Merge) -> str:
    """One Markdown list line: `- [#N title](url): risk <risk>, merged by <merger>`."""
    title = m.title.replace("[", "(").replace("]", ")").replace("\n", " ").replace("<", "&lt;")
    title = title.replace("@", "@\u200b").replace("#", "#\u200b")  # no pings, no cross-references
    return f"- [#{m.number} {title}]({m.url}): risk {m.risk}, merged by {m.merger}"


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
