"""PRD section 12, criterion 35 (run part): thin-edition and run-failed alerts.

pipeline/README.md "Alert output": exit 6 and `thin <n> stories` after publishing 1 to 4
stories; exit 4 and `empty: 0 stories` with nothing published. The run-missing part is in
test_watchdog.py. Synthetic fixtures only.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.acceptance.pipeline.scenario import DATE, Scenario, Story

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]


def test_criterion_35_three_stories_publish_then_raise_thin_edition_alert(tmp_path: Path) -> None:
    # Only 3 clusters exist, so the floor of 5 has nothing to fill with.
    stories = [Story(f"story{i}", topic=NON_SPORTS[i], score=8) for i in range(3)]
    sc = Scenario(tmp_path, stories).write()

    r = sc.run()

    assert r.returncode == 6, r.describe()
    assert sc.summary_line() == "thin 3 stories"
    assert sc.published() == [sc.editions / f"{DATE}.v1.json"], "the thin edition is still published"
    edition = json.loads(sc.published()[0].read_text(encoding="utf-8"))
    assert {s["id"] for s in edition["stories"]} == {s.id for s in stories}


def test_criterion_35_zero_stories_publish_nothing_and_raise_run_failed_alert(tmp_path: Path) -> None:
    # Every cluster is an excluded topic, so none is eligible, even for the floor.
    stories = [Story(f"story{i}", topic="India", score=9, excluded=True) for i in range(3)]
    sc = Scenario(tmp_path, stories).write()

    r = sc.run()

    assert r.returncode == 4, r.describe()
    assert sc.summary_line() == "empty: 0 stories"
    assert sc.published() == [], "nothing is published"
    assert not (sc.out / "edition.json").exists()
