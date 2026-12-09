"""PRD section 12, criterion 8: kill after scoring, restart, and no scoring call is made twice.

pipeline/README.md: --kill-after stops as a crash would (exit 9, no summary.txt); existing
state in --out is reused; cost.jsonl has one line per model call; --dump-requests writes
each request the run sends. The cluster and score replies are removed before the restart,
so a repeated call would also be an error (a call with no recorded reply). Synthetic only.
"""
from __future__ import annotations

from pathlib import Path

from tests.acceptance.pipeline.scenario import DATE, Scenario, Story

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]


def _stage_count(sc: Scenario, stage: str) -> int:
    return sum(1 for row in sc.jsonl("cost.jsonl") if row.get("stage") == stage)


def test_criterion_8_restart_after_kill_resumes_at_summarise_with_no_new_scoring_calls(tmp_path: Path) -> None:
    # 20 clusters: two score calls (batches of 15), all above threshold.
    stories = [Story(f"story{i:02d}", topic=NON_SPORTS[i % 6], score=6 + i % 5) for i in range(20)]
    sc = Scenario(tmp_path, stories).write()

    killed = sc.run("--kill-after", "score")

    assert killed.returncode == 9, killed.describe()
    assert not (sc.out / "summary.txt").exists(), "a crash leaves no summary"
    scored = sc.jsonl("score.jsonl")
    assert sorted(row["cluster_id"] for row in scored) == sorted(s.id for s in stories)
    score_calls = _stage_count(sc, "score")
    cluster_calls = _stage_count(sc, "cluster")
    assert score_calls == 2 and cluster_calls == 1
    assert _stage_count(sc, "summarise") == 0

    for done in [*sc.replies.glob("cluster-*.json"), *sc.replies.glob("score-*.json")]:
        done.unlink()
    restart_dump = tmp_path / "dump-restart"

    r = sc.run("--dump-requests", str(restart_dump))

    assert r.returncode == 0, r.describe()
    assert sc.published() == [sc.editions / f"{DATE}.v1.json"]
    assert len(sc.jsonl("score.jsonl")) == len(scored), "no cluster scored again"
    assert _stage_count(sc, "score") == score_calls
    assert _stage_count(sc, "cluster") == cluster_calls
    assert _stage_count(sc, "summarise") == len(stories)
    sent = sorted(p.name for p in restart_dump.glob("*.json"))
    assert sent == sorted(f"summarise-{s.id}.json" for s in stories), "the restart only summarises"
