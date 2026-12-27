"""Backup stories: promote select's reserves after summarise (issue O7; PRD section 5.2; TDD section 6
stages 4 to 7, section 7). The contract is pipeline/README.md, "Backup stories (issue O7)"; the
tests are pipeline/tests/test_backup_stories.py.

How it works:

- **Inputs.** `run(ctx, selected, reserves, clusters, bodies, summaries)`, called by the runner
  (`pipeline/run.py`) right after summarise, as part of that stage (so `--kill-after summarise`
  stops after it). `reserves` is `state/reserves.json` (`selection.reserves`), in rank order.
- **In.** The stories in are the kept stories with a Summary. While fewer than
  `selection.MAX_STORIES` (20) are in, the next reserve in rank order is tried, one at a time:
  1. it is skipped (`sports_cap`, `topic_cap`) when adding it would break `selection.SPORTS_CAP`
     or `selection.TOPIC_CAP`, counted on the stories in;
  2. full text (`fulltext.run` with one `fulltext.Pages` shared by every reserve, so reserves have
     their own cap of `MAX_RESERVE_PAGES` (20) pages; RSS text on any failure or past the cap), reused from
     `<artifacts>/reserve_full_text.json` when that file already holds the reserve's body;
  3. the 40-word thin check (`fulltext.thin`, which logs its own `thin_source` row) → `thin_source`;
  4. with `--replies`, no `summarise-<story id>.json` reply and no `summary.jsonl` line for it →
     `no_recorded_reply` (a replay of a set recorded without that reserve is not an error);
  5. one summarise call (`summarise.run`, which reuses a `summary.jsonl` line, retries once and
     logs `summary_failed` itself) → promoted, or `summary_failed`.
  Reserves left once 20 are in, or never reached, are `not_needed`. So a reserve is fetched and
  summarised only when it is needed at that moment.
- **Cost cap.** A `CostCapError` while summarising a reserve ends promotion: that reserve and every
  later one are `reserve_unused` with reason `str(error)`; the run goes on to validate and publish,
  and then alerts with exit 7 (`Promotion.cost_cap` carries the line; pipeline/run.py `finish`).
  Any other error propagates as before.
- **Log.** One `log.jsonl` row per reserve, stage `promote`, in reserve order, appended as each is
  decided: `{"stage": "promote", "id": <cluster id>, "topic", "score", "kept", "decision",
  "reason"}`, `decision` `promoted` (`kept` true) or `reserve_unused` (`kept` false).
- **Artifacts.** The bodies of the reserves that got full text go to
  `<ctx.artifacts_dir>/reserve_full_text.json` (`FullTextOutput`, in the order tried), never under
  the run folder; `full_text.json` keeps only the kept stories.
- **Output.** `Promotion(selected, summaries, cost_cap)` for validate: the surviving kept stories plus the
  promoted reserves in select's rank order (`selection.rank_key`), and their summaries. With nothing
  promoted, the inputs are returned unchanged. `cost_cap` is `str(CostCapError)` when one ended
  promotion, else None.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from pipeline import fulltext, llm, selection, summarise
from pipeline.datawriter import RESERVE_FULL_TEXT_FILE as RESERVE_FULL_TEXT_FILE  # in the artifact folder
from pipeline.meter import CostCapError, Meter
from pipeline.models import (
    Body,
    ClusterOutput,
    FullTextOutput,
    ReserveOutput,
    RunContext,
    Selected,
    SelectOutput,
    SummariseOutput,
    Summary,
    ThinOutput,
)

log = logging.getLogger("pipeline.promote")

# Page attempts for reserves a run (README, "The page cap"; his card, 27 Dec): separate from
# `fulltext.MAX_PAGES`, which stays for the kept stories, so a run reads at most 40 pages. Read when
# promotion runs (tests patch it); counts pages requested online and `--pages` files read offline.
MAX_RESERVE_PAGES = 20


class Promotion(NamedTuple):
    """What promotion hands to validate, and the cost-cap line if a cap ended it."""

    selected: SelectOutput
    summaries: SummariseOutput
    cost_cap: str | None = None


def _row(ctx: RunContext, story: Selected, reason: str | None) -> None:
    row = {"stage": "promote", "id": story.cluster_id, "topic": story.topic, "score": story.score,
           "kept": reason is None, "decision": "promoted" if reason is None else "reserve_unused",
           "reason": reason or "promoted"}
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    with (ctx.out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _saved_bodies(path: Path | None) -> dict[str, Body]:
    if path is None or not path.is_file():
        return {}
    try:
        saved = FullTextOutput.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        log.warning("promote: %s doesn't parse; fetching reserves again", path)
        return {}
    return {b.story_id: b for b in saved.bodies}


def _save_bodies(path: Path | None, bodies: list[Body]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(FullTextOutput(bodies=bodies).model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _cap_reason(story: Selected, topics: Counter[str]) -> str | None:
    if story.topic == "Sports" and topics[story.topic] >= selection.SPORTS_CAP:
        return "sports_cap"
    if topics[story.topic] >= selection.TOPIC_CAP:
        return "topic_cap"
    return None


def run(ctx: RunContext, selected: SelectOutput, reserves: ReserveOutput, clusters: ClusterOutput,
        bodies: FullTextOutput, summaries: SummariseOutput, meter: Meter | None = None
        ) -> Promotion:
    """Promote reserves to refill the edition toward 20 (module docstring)."""
    if not reserves.reserves:
        return Promotion(selected, summaries)
    summarised = {s.story_id for s in summaries.summaries}
    survivors = [s for s in selected.stories if s.story_id in summarised]
    topics: Counter[str] = Counter(s.topic for s in survivors)
    count = len(survivors)
    path = ctx.artifacts_dir / RESERVE_FULL_TEXT_FILE if ctx.artifacts_dir is not None else None
    saved = _saved_bodies(path)
    tried: list[Body] = []
    pages = fulltext.Pages(ctx, None, cap=MAX_RESERVE_PAGES)
    promoted: list[Selected] = []
    new_summaries: list[Summary] = []
    stopped: str | None = None
    for story in reserves.reserves:
        if stopped is not None:
            _row(ctx, story, stopped)
            continue
        if count >= selection.MAX_STORIES:
            _row(ctx, story, "not_needed")
            continue
        capped = _cap_reason(story, topics)
        if capped:
            _row(ctx, story, capped)
            continue
        one = SelectOutput(stories=[story])
        body = saved.get(story.story_id)
        if body is None:
            body = fulltext.run(ctx, one, clusters, pages=pages).bodies[0]
        tried.append(body)
        _save_bodies(path, tried)
        if fulltext.thin(ctx, one, FullTextOutput(bodies=[body])).thin:
            _row(ctx, story, "thin_source")
            continue
        done = summarise._read_done(ctx, {story.story_id})
        if (not done and ctx.replies_dir is not None
                and not (ctx.replies_dir / f"{summarise.reply_name(story.story_id)}.json").is_file()):
            log.info("promote: no recorded summarise reply for reserve %s; skipped", story.story_id)
            _row(ctx, story, "no_recorded_reply")
            continue
        if not done and meter is None:
            meter = llm.make_meter(ctx)
        try:
            got = summarise.run(ctx, one, FullTextOutput(bodies=[*bodies.bodies, *tried]),
                                ThinOutput(kept=[story.story_id], thin=[]), meter)
        except CostCapError as e:
            log.error("promote: stopped: %s", e)
            stopped = str(e)
            _row(ctx, story, stopped)
            continue
        if not got.summaries:
            _row(ctx, story, "summary_failed")
            continue
        _row(ctx, story, None)
        promoted.append(story)
        new_summaries.extend(got.summaries)
        topics[story.topic] += 1
        count += 1
    log.info("promote: %d of %d reserves promoted; %d stories in", len(promoted), len(reserves.reserves), count)
    if not promoted:
        return Promotion(selected, summaries, stopped)
    by_cluster = {c.id: c for c in clusters.clusters}
    stories = sorted([*survivors, *promoted], key=lambda s: selection.rank_key(s, by_cluster.get(s.cluster_id)))
    return Promotion(SelectOutput(stories=stories), SummariseOutput(summaries=[*summaries.summaries, *new_summaries]),
                     stopped)
