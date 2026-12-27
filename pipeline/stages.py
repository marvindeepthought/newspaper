"""Pipeline stages (TDD section 6), as typed stubs. Issue H4; each is built by its own issue.

Order: fetch → cluster → score → select → full_text → thin_check → summarise → validate → publish.

🆕 O7: the runner (pipeline/run.py) also computes select's reserves (`selection.reserves`, saved as
`state/reserves.json`) and, after summarise and as part of it, promotes them to refill the edition
(pipeline/promote.py; log stage `promote`, not a stage here). Validate and publish then get the
surviving kept stories plus the promoted reserves.
"""
from __future__ import annotations

from pipeline import assemble as assemble_stage
from pipeline import cluster as cluster_stage
from pipeline import fetch as fetch_stage
from pipeline import fulltext as fulltext_stage
from pipeline import score as score_stage
from pipeline import selection as select_stage
from pipeline import summarise as summarise_stage
from pipeline.models import (
    ClusterOutput,
    FetchOutput,
    FullTextOutput,
    PublishOutput,
    RunContext,
    ScoreOutput,
    SelectOutput,
    SummariseOutput,
    ThinOutput,
    ValidateOutput,
)


def fetch(ctx: RunContext) -> FetchOutput:
    """Items from config/sources.yaml feeds in the 24 hours before 05:07 IST on the edition date (P1).

    Writes one `log.jsonl` line per item and, with `--health`, the per-feed failure counts."""
    return fetch_stage.run(ctx)


def cluster(ctx: RunContext, fetched: FetchOutput) -> ClusterOutput:
    """Group items about the same event: one model call, split only above the 80K-token request
    cap and merged across splits in code, falling back to headline similarity (P2)."""
    return cluster_stage.run(ctx, fetched)


def score(ctx: RunContext, clusters: ClusterOutput) -> ScoreOutput:
    """Topic, score 0 to 10, excluded flag and reason per cluster, in batches of 15, with
    yesterday's stories as hidden context for continuing stories (P3)."""
    return score_stage.run(ctx, clusters)


def select(ctx: RunContext, clusters: ClusterOutput, scores: ScoreOutput) -> SelectOutput:
    """In code, no model call: excluded and continuing stories with no new fact out, threshold 2,
    sports cap 2, topic cap 6, cap 20, floor of 5, tie-break by source count then newest item (P4)."""
    return select_stage.run(ctx, clusters, scores)


def full_text(ctx: RunContext, selected: SelectOutput, clusters: ClusterOutput) -> FullTextOutput:
    """Full text per selected story, one page each, robots.txt checked, 10 s timeout, no retry,
    at most 20 pages a run, RSS text on any failure or paywall; the clusters give each source's
    RSS text (P5)."""
    return fulltext_stage.run(ctx, selected, clusters)


def thin_check(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput) -> ThinOutput:
    """Skip stories under 40 words of source text, one `thin_source` log line each (P5)."""
    return fulltext_stage.thin(ctx, selected, bodies)


def summarise(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput, thin: ThinOutput) -> SummariseOutput:
    """Headline, summary and why per kept story, one call each from its tagged source blocks, with
    yesterday's headlines as hidden context; why is null on thin stories; a story whose reply fails
    twice is dropped with a `summary_failed` log line; the number check only logs (P6)."""
    return summarise_stage.run(ctx, selected, bodies, thin)


def validate(ctx: RunContext, selected: SelectOutput, summaries: SummariseOutput) -> ValidateOutput:
    """Assemble the edition file in code (ids, sources, links and order from select; texts from
    summarise) and check it against the schema plus the link checks: source scheme and host in the
    feed list, id = story id of the first source. Any error fails the whole edition. Writes
    `edition.json` only when valid with at least one story (P7)."""
    return assemble_stage.run(ctx, selected, summaries)


def publish(ctx: RunContext, validated: ValidateOutput) -> PublishOutput:
    """Write <editions>/<date>.v<version>.json, never over an existing file; nothing without
    `--editions`; refuses (`PublishRefused`) when there are errors or zero stories (P7)."""
    return assemble_stage.publish(ctx, validated)
