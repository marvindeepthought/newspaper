"""PRD section 12, criteria 7 and 10: the offline dry run, and validation stopping a bad edition.

Through the CLI and run-folder files only (pipeline/README.md). Synthetic fixtures only.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from pipeline.edition import validate_edition
from pipeline.selection import THRESHOLD
from tests.acceptance.pipeline.scenario import DATE, Scenario, Story, words

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]


def test_criterion_7_dry_run_writes_a_schema_valid_edition_and_a_full_run_log(tmp_path: Path) -> None:
    assert 1 <= THRESHOLD <= 7, f"fixture needs a score below the threshold and kept stories at 7 to 9, not {THRESHOLD}"
    kept = [Story(f"kept{i}", topic=NON_SPORTS[i], score=9 - i % 3) for i in range(6)]
    dropped = [
        # Below the threshold (2 since his card, 18 Dec, "Filter low, rank for the 20"); six others
        # pass it, so the floor of 5 never takes it.
        Story("low", topic="World", score=THRESHOLD - 1),
        Story("excluded", topic="India", score=9, excluded=True),
    ]
    stories = kept + dropped
    sc = Scenario(tmp_path, stories).write()

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert sc.summary_line().startswith("ok 6 stories"), sc.summary_line()
    assert sc.published() == [sc.editions / f"{DATE}.v1.json"]
    edition = json.loads(sc.published()[0].read_text(encoding="utf-8"))
    assert validate_edition(edition) == []
    assert edition["edition_date"] == DATE
    assert edition["edition_version"] == 1
    assert {s["id"] for s in edition["stories"]} == {s.id for s in kept}
    local = json.loads((sc.out / "edition.json").read_text(encoding="utf-8"))
    assert validate_edition(local) == []

    rows = sc.log("select")
    assert sorted(row["id"] for row in rows) == sorted(s.id for s in stories), "every cluster, once"
    by_id = {row["id"]: row for row in rows}
    for s in stories:
        row = by_id[s.id]
        assert row["score"] == s.score, row
        assert row["reason"] == s.reason, row
        assert row["kept"] is (s in kept), row


def _break_summary(sc: Scenario) -> None:
    """After summarise: one recorded summary line grows to 71 words; the restart reuses the lines."""
    path = sc.out / "summary.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert lines, "summarise wrote its lines before the kill"
    lines[0]["summary"] = words(71, 2)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def _break_source_url(sc: Scenario) -> None:
    """After select: one story's source link is not http(s), which the edition schema forbids."""
    path = sc.out / "state" / "select.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["stories"][0]["sources"][0]["url"] = "ftp://news.example.test/story/kept0"
    path.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.parametrize(
    ("kill_after", "corrupt"),
    [("summarise", _break_summary), ("select", _break_source_url)],
    ids=["summary_71_words", "malformed_edition_non_http_source"],
)
def test_criterion_10_validation_fails_and_nothing_is_published(
    tmp_path: Path, kill_after: str, corrupt: Callable[[Scenario], None]
) -> None:
    stories = [Story(f"kept{i}", topic=NON_SPORTS[i], score=9 - i % 3) for i in range(6)]
    sc = Scenario(tmp_path, stories).write()

    first = sc.run("--kill-after", kill_after)
    assert first.returncode == 9, first.describe()
    corrupt(sc)

    r = sc.run()

    assert r.returncode == 3, r.describe()
    assert sc.summary_line().startswith("invalid: "), sc.summary_line()
    assert sc.published() == [], "nothing is published"
    assert not (sc.out / "edition.json").exists()
