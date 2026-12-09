"""PRD section 12, criterion 9: reaching the $1 run cap stops the run and publishes nothing.

pipeline/README.md: the meter charges each recorded reply's `usage`, so the cost is mocked
by the fixture with no network. The cluster call's recorded usage is 2,000,000 output
tokens, $1.00 at TDD section 7's $0.50 per million; the next call (score) can't fit
under the cap. Synthetic fixtures only.
"""
from __future__ import annotations

import re
from pathlib import Path

from tests.acceptance.pipeline.scenario import Scenario, Story

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]


def test_criterion_9_cost_reaching_1_dollar_mid_run_stops_publishes_nothing_and_alerts(tmp_path: Path) -> None:
    stories = [Story(f"story{i}", topic=NON_SPORTS[i], score=8) for i in range(6)]
    sc = Scenario(tmp_path, stories, cluster_usage=(0, 2_000_000)).write()

    r = sc.run()

    assert r.returncode == 2, r.describe()
    assert re.match(r"cost-cap run: \$\d+(\.\d+)? \+ \$\d+(\.\d+)? > \$1(\.0+)?$", sc.summary_line()), (
        sc.summary_line()
    )
    costs = sc.jsonl("cost.jsonl")
    assert [row["stage"] for row in costs] == ["cluster"], "the call after the cap is reached isn't made"
    assert abs(float(costs[0]["usd"]) - 1.0) < 1e-9
    assert sc.jsonl("score.jsonl") == []
    assert sc.published() == [], "nothing is published"
    assert not (sc.out / "edition.json").exists()
