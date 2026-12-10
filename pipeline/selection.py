"""Stage 4, select: which scored clusters become stories, in code, with no model call
(issue P4; PRD section 5.2; TDD section 6 stage 4).

How it works (this is the contract the tests are written from):

- **Inputs.** `run(ctx, clusters, scores)`. Only clusters with a Score are considered; a cluster
  score dropped (`refused`, logged by score) gets no select line. A Score whose cluster id is not
  in `clusters` is ignored (logged as a warning).
- **Never eligible.** `excluded` true → decision `excluded`. A continuing story (`continues` set)
  with no `new_fact` → decision `no_new_fact`. Neither is ever taken, not even by the floor.
- **Order.** Eligible clusters are ranked by score, highest first; then the number
  of distinct sources (item `source` names) in the cluster, most first; then the newest item's
  `published_at`, newest first; then cluster id, so the order is total and deterministic.
- **Walk.** In that order, each eligible cluster scoring at or above `THRESHOLD` (6) is checked
  against, in this order: `SPORTS_CAP` (2 Sports stories) → `sports_cap`; `TOPIC_CAP` (6 stories
  of its topic) → `topic_cap`; `MAX_STORIES` (20) → `cap`. Otherwise it is kept: decision
  `update` for a continuing story with a new fact, else `kept`. A slot a cap frees goes to the
  next cluster in order, whatever its topic.
- **Floor.** If fewer than `FLOOR` (5) are kept after the walk, eligible clusters below the
  threshold are taken in the same order, under the same sports and topic caps, until 5 are kept.
  Below-threshold clusters not taken → `threshold`.
- **Output.** `SelectOutput`, stories in rank order (highest score first). Each `Selected` has
  `cluster_id` and `story_id` (`pipeline.ids.story_id` of the earliest item's URL; earliest by
  `published_at`, ties by item order), topic, score, `is_update` (true only for `update`),
  `new_fact` (only when `is_update`), and `sources`: one per distinct source name, that source's
  earliest item's URL, in order of those items' times.
- **Log.** One `log.jsonl` line per considered cluster, in rank order of the eligible then the
  rest: `{"stage": "select", "id": <cluster id>, "topic", "score", "kept", "decision",
  "reason"}`, where `reason` is the model's one-line reason from its Score.
- **State.** The runner (`pipeline/run.py`) writes the output to `state/select.json`; once it
  exists a restart reuses it and does not select again.
"""
from __future__ import annotations

from pipeline.models import ClusterOutput, RunContext, ScoreOutput, SelectOutput

THRESHOLD = 6
SPORTS_CAP = 2
TOPIC_CAP = 6
MAX_STORIES = 20
FLOOR = 5

DECISIONS = ("kept", "update", "excluded", "threshold", "no_new_fact", "sports_cap", "topic_cap", "cap")


def run(ctx: RunContext, clusters: ClusterOutput, scores: ScoreOutput) -> SelectOutput:
    """Select the edition's stories (see the module docstring)."""
    raise NotImplementedError("select is built in P4")
