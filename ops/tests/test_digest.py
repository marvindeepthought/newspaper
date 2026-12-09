"""M3 daily merge digest (unit criterion): fixture merges into ops/digest.py."""
from __future__ import annotations

import random

import pytest

from ops.digest import Merge, line, message, weekly_pick

DAY = "2026-12-09"


def mk(number: int, risk: str = "low", merger: str = "enforcer") -> Merge:
    return Merge(number=number, title=f"Change {number}",
                 risk=risk, merger=merger, url=f"https://github.com/o/r/pull/{number}")


def fmt(m: Merge) -> str:
    return f"- [#{m.number} {m.title}]({m.url}): risk {m.risk}, merged by {m.merger}"


THREE = [mk(12, "low", "enforcer"), mk(7, "high", "owner"), mk(30, "unknown", "owner")]
SIX_LOW = [mk(n) for n in (3, 8, 11, 15, 21, 40)]
MIXED = [mk(5, "high"), mk(9), mk(2, "unknown"), mk(14), mk(1), mk(20, "high"), mk(6)]


def expected_pick(merges: list[Merge], year: int, week: int, k: int = 2) -> list[int]:
    low = sorted((m for m in merges if m.risk == "low"), key=lambda m: m.number)
    if len(low) <= k:
        return [m.number for m in low]
    rng = random.Random(f"{year}-W{week:02d}")
    return sorted(m.number for m in rng.sample(low, k))


@pytest.mark.parametrize("m", THREE)
def test_line_has_title_risk_merger_and_link(m: Merge) -> None:
    assert line(m) == fmt(m)


def test_three_merges_give_three_lines_in_order() -> None:
    out = message(THREE, DAY)
    assert out is not None
    items = [ln for ln in out.splitlines() if ln.startswith("- ")]
    assert items == [fmt(m) for m in THREE]
    for ln, m in zip(items, THREE, strict=True):
        assert m.title in ln and m.risk in ln and m.merger in ln and m.url in ln


def test_three_merges_message_has_heading_naming_the_day() -> None:
    out = message(THREE, DAY)
    assert out is not None
    first = out.splitlines()[0]
    assert DAY in first
    assert not first.startswith("- ")


def test_zero_merges_no_message() -> None:
    assert message([], DAY) is None


@pytest.mark.parametrize(("year", "week"), [(2026, 1), (2026, 9), (2026, 50), (2027, 53)])
def test_weekly_pick_seeded_by_iso_week_is_predictable(year: int, week: int) -> None:
    got = weekly_pick(SIX_LOW, year, week)
    assert [m.number for m in got] == expected_pick(SIX_LOW, year, week)
    assert weekly_pick(SIX_LOW, year, week) == got


def test_weekly_pick_differs_across_weeks() -> None:
    picks = {tuple(m.number for m in weekly_pick(SIX_LOW, 2026, w)) for w in range(1, 53)}
    assert len(picks) > 1


@pytest.mark.parametrize("week", [1, 2, 3, 27, 52])
def test_weekly_pick_excludes_high_and_unknown_risk(week: int) -> None:
    got = weekly_pick(MIXED, 2026, week)
    assert len(got) == 2
    assert all(m.risk == "low" for m in got)
    assert [m.number for m in got] == expected_pick(MIXED, 2026, week)


@pytest.mark.parametrize("week", [4, 33])
def test_weekly_pick_sorted_by_number(week: int) -> None:
    shuffled = list(reversed(SIX_LOW))
    got = [m.number for m in weekly_pick(shuffled, 2026, week)]
    assert got == sorted(got)
    assert got == expected_pick(SIX_LOW, 2026, week)


def test_weekly_pick_fewer_than_k_low_returns_all() -> None:
    merges = [mk(9, "high"), mk(4), mk(2, "unknown")]
    assert [m.number for m in weekly_pick(merges, 2026, 10)] == [4]
    assert [m.number for m in weekly_pick([mk(8), mk(3)], 2026, 10, k=3)] == [3, 8]


@pytest.mark.parametrize("merges", [[], [mk(1, "high"), mk(2, "unknown")]])
def test_weekly_pick_none_low_returns_empty(merges: list[Merge]) -> None:
    assert weekly_pick(merges, 2026, 10) == []
