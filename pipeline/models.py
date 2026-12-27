"""Typed inputs and outputs of every pipeline stage (TDD section 6). Issue H4.

Each stage in `pipeline/stages.py` takes and returns these pydantic models, so
stages can be built and tested in isolation and their state files
(`state/<stage>.json`) are just these models serialised.
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Topic = Literal["India", "World", "Business", "Economy", "Sports", "Tech", "Science"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunContext(Model):
    """One run: the CLI arguments resolved."""

    now: datetime  # the run's clock (--now); the fetch window ends at 05:07 IST on the edition date
    edition_date: date
    edition_version: int = Field(ge=1)
    feeds_dir: Path  # recorded feed files (tests) or a cache of fetched ones
    # Published editions (--editions). The previous IST date's newest version feeds select's
    # continuing-story rule and summarise's hidden context. None means no continuing stories.
    editions_dir: Path | None = None
    replies_dir: Path | None = None  # recorded model replies; a missing reply in tests is an error, never a live call
    sources_file: Path = Path("config/sources.yaml")  # --sources
    pages_dir: Path | None = None  # offline full text (--pages); only read with replies_dir
    health_file: Path | None = None  # per-feed consecutive failure counts (--health)
    dump_dir: Path | None = None  # tests only (--dump-requests): each model request is written here
    # The run's artifact folder (P5): fetched article text goes here and nowhere under out_dir.
    # Outside git: /artifacts/ is in .gitignore and the data branch is checked out at ./data/.
    # None keeps the text in memory only.
    artifacts_dir: Path | None = None
    out_dir: Path  # run folder: state/, score.jsonl, summary.jsonl, log.jsonl, cost.jsonl
    # 🆕 O5 (--month-costs, repeatable, in order): more folders whose cost.jsonl count toward the
    # month cap (fetched dev artifacts; data/runs/ in a dev run). Passed as Meter(extra_cost_roots=).
    month_cost_dirs: tuple[Path, ...] = ()


class FeedItem(Model):
    source: str  # name from config/sources.yaml
    url: str
    title: str
    description: str  # RSS text, used as the fallback body
    published_at: datetime


class FetchOutput(Model):
    items: list[FeedItem]


class Cluster(Model):
    id: str
    items: list[FeedItem] = Field(min_length=1)


class ClusterOutput(Model):
    clusters: list[Cluster]


class Score(Model):
    cluster_id: str
    topic: Topic
    score: int = Field(ge=0, le=10)
    excluded: bool
    reason: str
    continues: str | None = None  # id of the story in yesterday's edition this continues, or None
    new_fact: str | None = None  # for a continuing story: the new fact, or None if there is none


class ScoreOutput(Model):
    scores: list[Score]


class Source(Model):
    name: str
    url: str


class Selected(Model):
    cluster_id: str
    story_id: str  # hash of the canonical URL of the cluster's earliest item
    topic: Topic
    score: int = Field(ge=0, le=10)
    is_update: bool
    new_fact: str | None = None  # set when is_update; summarise leads with it
    sources: list[Source] = Field(min_length=1)


class SelectOutput(Model):
    stories: list[Selected] = Field(max_length=20)  # ordered by score, highest first


class ReserveOutput(Model):
    """🆕 O7: select's reserves, `state/reserves.json` (pipeline/README.md, "Backup stories (issue O7)"):
    eligible clusters at or above the threshold that select did not keep, in its rank order, at most
    20. Each is the same shape as a `state/select.json` story."""

    reserves: list[Selected] = Field(max_length=20)


class SourceText(Model):
    """One source's text for a story (P5): its fetched page, or its RSS text."""

    name: str  # the source's name, as in Selected.sources (summarise quotes it in <source name="...">)
    url: str  # that source's item URL, as in Selected.sources
    text: str  # never written under the run folder: article text stays out of git (TDD section 6)
    from_rss: bool  # True when this is the RSS text, not a fetched page


class Body(Model):
    story_id: str
    text: str  # every source's text, in Selected.sources order, joined by a blank line
    from_rss: bool  # True when the full text couldn't be fetched (every source is RSS text)
    sources: list[SourceText] = Field(min_length=1)  # one per Selected.sources entry, same order


class FullTextOutput(Model):
    bodies: list[Body]


class ThinOutput(Model):
    kept: list[str]  # story ids with at least 40 words of source text
    thin: list[str]


class Summary(Model):
    story_id: str
    headline: str
    summary: str
    why: str | None


class SummariseOutput(Model):
    summaries: list[Summary]


class ValidateOutput(Model):
    edition: dict[str, object]  # the assembled edition file
    errors: list[str]  # empty when it is valid; publishing stops otherwise


class PublishOutput(Model):
    path: Path | None  # <editions>/<date>.v<version>.json, or None when no --editions dir was given
