"""Stage 4, select: which scored clusters become stories, in code, with no model call
(issue P4; PRD section 5.2; TDD section 6 stage 4).

How it works (this is the contract the tests are written from):

- **Inputs.** `run(ctx, clusters, scores)`. Only clusters with a Score are considered; a cluster
  score dropped (`refused`, logged by score) gets no select line. A Score whose cluster id is not
  in `clusters`, or repeats one already seen, is ignored (logged as a warning).
- **Never eligible.** `excluded` true → decision `excluded`. A continuing story (`continues` set)
  with no `new_fact` → decision `no_new_fact`. Neither is ever taken, not even by the floor.
- **Order.** Eligible clusters are ranked by score, highest first; then the number
  of distinct sources (item `source` names) in the cluster, most first; then the newest item's
  `published_at`, newest first; then cluster id, so the order is total and deterministic.
- **Walk.** In that order, each eligible cluster scoring at or above `THRESHOLD` (2) is checked
  against, in this order: `SPORTS_CAP` (2 Sports stories) → `sports_cap`; `TOPIC_CAP` (6 stories
  of its topic) → `topic_cap`; `MAX_STORIES` (20) → `cap`. Otherwise it is kept: decision
  `update` for a continuing story with a new fact, else `kept`. A slot a cap frees goes to the
  next cluster in order, whatever its topic.
- **Floor.** If fewer than `FLOOR` (5) are kept after the walk, eligible clusters below the
  threshold are taken in the same order, under the same sports and topic caps, until 5 are kept.
  At threshold 2 the floor only ever takes clusters scoring 0 or 1.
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
- 🆕 **Reserves** (issue O7; pipeline/README.md, "Backup stories (issue O7)"). `reserves(clusters,
  scores)` makes the same decisions with no log line and returns `ReserveOutput`: up to
  `MAX_RESERVES` (20) eligible clusters scoring at or above `THRESHOLD` that the walk did not keep
  (`cap`, `topic_cap` or `sports_cap`), in rank order, each as `to_selected` makes it. The runner
  writes them to `state/reserves.json` with `state/select.json`. `rank_key` gives a `Selected`'s
  place in that rank order from its cluster, so promotion can put a promoted reserve in its rank
  place in the edition.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from pipeline.ids import story_id
from pipeline.models import (
    Cluster,
    ClusterOutput,
    FeedItem,
    ReserveOutput,
    RunContext,
    Score,
    ScoreOutput,
    Selected,
    SelectOutput,
    Source,
)

log = logging.getLogger("pipeline.select")

THRESHOLD = 2
"""🆕 2, was 6 (Kirushanth's card, 18 Dec, "Filter low, rank for the 20"): the score filters noise, and
the rank and `MAX_STORIES` decide the edition."""
SPORTS_CAP = 2
TOPIC_CAP = 6
MAX_STORIES = 20
FLOOR = 5
MAX_RESERVES = 20  # 🆕 O7

DECISIONS = ("kept", "update", "excluded", "threshold", "no_new_fact", "sports_cap", "topic_cap", "cap")
KEPT = ("kept", "update")


@dataclass(frozen=True)
class Candidate:
    cluster: Cluster
    score: Score

    @property
    def source_count(self) -> int:
        return len({i.source for i in self.cluster.items})

    @property
    def newest(self) -> datetime:
        return max(i.published_at for i in self.cluster.items)


def order_key(c: Candidate) -> tuple[int, int, float, str]:
    """Score, then distinct source count, then newest item, all highest first; then cluster id."""
    return (-c.score.score, -c.source_count, -c.newest.timestamp(), c.cluster.id)


def ineligible(score: Score) -> str | None:
    """`excluded` or `no_new_fact` for a cluster that never goes in, else None."""
    if score.excluded:
        return "excluded"
    if score.continues is not None and not (score.new_fact or "").strip():
        return "no_new_fact"
    return None


def sources(items: Iterable[FeedItem]) -> list[Source]:
    """One Source per distinct source name: its earliest item's URL, in order of those items' times."""
    first: dict[str, FeedItem] = {}
    for item in sorted(items, key=lambda i: i.published_at):  # stable: ties keep item order
        first.setdefault(item.source, item)
    return [Source(name=i.source, url=i.url) for i in first.values()]


def to_selected(c: Candidate) -> Selected:
    earliest = min(c.cluster.items, key=lambda i: i.published_at)  # first wins on a tie
    update = c.score.continues is not None
    return Selected(cluster_id=c.cluster.id, story_id=story_id(earliest.url), topic=c.score.topic,
                    score=c.score.score, is_update=update, new_fact=c.score.new_fact if update else None,
                    sources=sources(c.cluster.items))


def decide(candidates: Sequence[Candidate]) -> tuple[list[Candidate], dict[str, str]]:
    """The kept candidates in rank order, and a decision for every candidate by cluster id."""
    decisions: dict[str, str] = {}
    eligible: list[Candidate] = []
    for c in candidates:
        why = ineligible(c.score)
        if why:
            decisions[c.cluster.id] = why
        else:
            eligible.append(c)
    eligible.sort(key=order_key)
    kept: list[Candidate] = []
    topics: Counter[str] = Counter()

    def take(c: Candidate) -> str | None:
        """Keep `c` unless a cap stops it; the cap's decision, or None when kept."""
        topic = c.score.topic
        if topic == "Sports" and topics[topic] >= SPORTS_CAP:
            return "sports_cap"
        if topics[topic] >= TOPIC_CAP:
            return "topic_cap"
        if len(kept) >= MAX_STORIES:
            return "cap"
        kept.append(c)
        topics[topic] += 1
        return None

    below: list[Candidate] = []
    for c in eligible:
        if c.score.score < THRESHOLD:
            below.append(c)
            continue
        decisions[c.cluster.id] = take(c) or ("update" if c.score.continues else "kept")
    if len(kept) < FLOOR and below:
        log.info("select: %d above the threshold, filling to the floor of %d", len(kept), FLOOR)
    for c in below:
        if len(kept) < FLOOR:
            capped = take(c)
            decisions[c.cluster.id] = capped or ("update" if c.score.continues else "kept")
        else:
            decisions[c.cluster.id] = "threshold"
    return kept, decisions


def _rows(candidates: Sequence[Candidate], decisions: Mapping[str, str]) -> list[dict[str, object]]:
    ranked = sorted(candidates, key=lambda c: (ineligible(c.score) is not None, order_key(c)))
    return [{"stage": "select", "id": c.cluster.id, "topic": c.score.topic, "score": c.score.score,
             "kept": decisions[c.cluster.id] in KEPT, "decision": decisions[c.cluster.id],
             "reason": c.score.reason} for c in ranked]


def _candidates(clusters: ClusterOutput, scores: ScoreOutput, warn: bool = True) -> list[Candidate]:
    by_id = {c.id: c for c in clusters.clusters}
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for s in scores.scores:
        if s.cluster_id not in by_id or s.cluster_id in seen:
            if warn:
                log.warning("select: ignoring a score for %s (unknown or repeated cluster)", s.cluster_id)
            continue
        seen.add(s.cluster_id)
        candidates.append(Candidate(by_id[s.cluster_id], s))
    unscored = len(by_id) - len(seen)
    if unscored and warn:
        log.info("select: %d clusters have no score (dropped by score) and are not considered", unscored)
    return candidates


def reserves(clusters: ClusterOutput, scores: ScoreOutput) -> ReserveOutput:
    """🆕 O7: the eligible clusters at or above the threshold that select did not keep, in rank
    order, at most MAX_RESERVES (module docstring, "Reserves"). Logs nothing."""
    candidates = _candidates(clusters, scores, warn=False)
    _, decisions = decide(candidates)
    ranked = sorted((c for c in candidates if ineligible(c.score) is None), key=order_key)
    out = [to_selected(c) for c in ranked
           if c.score.score >= THRESHOLD and decisions[c.cluster.id] in ("cap", "topic_cap", "sports_cap")]
    return ReserveOutput(reserves=out[:MAX_RESERVES])


def rank_key(story: Selected, cluster: Cluster | None) -> tuple[int, int, float, str]:
    """🆕 O7: `order_key` for a `Selected`, from its cluster (score, source count, newest item,
    cluster id). Without its cluster only the score and cluster id count."""
    if cluster is None:
        return (-story.score, 0, 0.0, story.cluster_id)
    return (-story.score, -len({i.source for i in cluster.items}),
            -max(i.published_at for i in cluster.items).timestamp(), cluster.id)


def run(ctx: RunContext, clusters: ClusterOutput, scores: ScoreOutput) -> SelectOutput:
    """Select the edition's stories (see the module docstring)."""
    candidates = _candidates(clusters, scores)
    kept, decisions = decide(candidates)
    rows = _rows(candidates, decisions)
    if rows:
        ctx.out_dir.mkdir(parents=True, exist_ok=True)
        with (ctx.out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    out = SelectOutput(stories=[to_selected(c) for c in kept])
    counts = Counter(decisions.values())
    log.info("select: %d of %d scored clusters kept (%s)", len(out.stories), len(candidates),
             ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return out
