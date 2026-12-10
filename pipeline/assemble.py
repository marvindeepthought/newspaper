"""Stages 8 and 9, validate and publish: assemble the edition file in code, check it, and write it
(issue P7; PRD sections 5.1 steps 7 and 8, 6, 10 "Size", 12 criterion 10; TDD section 4 "Edition
file" and "Built in code, not by the model", section 6 stages 8 and 9; pipeline/README.md "Run
folder", "Alert output").

How it works (this is the contract the tests are written from; bodies are stubs until built):

- **Inputs.** The validate stage, `run(ctx, selected, summaries)`, takes select's `SelectOutput`
  (story order, ids, topic, score, `is_update`, sources) and summarise's `SummariseOutput`
  (headline, summary, why). The model wrote only the three texts; everything else comes from
  code and fetched data (TDD section 4).
- **Assemble** (`assemble`). A pure function, no I/O. The edition is a plain JSON-ready dict:
  `schema_version` `SCHEMA_VERSION` (1); `edition_date` `ctx.edition_date` as `YYYY-MM-DD`;
  `edition_version` `ctx.edition_version`; `published_at` `ctx.now` in IST (+05:30), ISO with
  seconds (`published_at`), so a rerun of the same `--now` builds the same file; `stories`, one
  per `Selected` in `selected.stories` order (select's rank order, highest score first) **that
  has a Summary** with the same story id. A selected story with no Summary (thin source, or
  summary failed) is left out, which is how the edition can have fewer stories than select
  kept. A Summary whose id is not in `selected` is ignored. Each story is
  `{"id": Selected.story_id, "headline", "summary", "why"` (from the Summary, as written; `why`
  may be null), `"topic", "score", "is_update"` (from Selected), `"sources": [{"name", "url"}]`
  (from `Selected.sources`, same order; the first is the Read original link)`}`. Nothing else:
  no new_fact, cluster id, reason, cost or run-log id (TDD section 4).
- **Validate** (`edition_errors`). Every way the edition is wrong, one line each, `<path>:
  <message>` with the path as in `pipeline.edition.validate_edition` (`stories/0/summary`,
  `(root)`), the whole list sorted. An empty list means valid. Two kinds:
  1. the JSON Schema (`pipeline.edition.validate_edition`): word limits (headline 12, summary 50
     to 70, why 45 or null), the topic enum, score 0 to 10, at most 20 stories, http(s) source
     URLs, required and extra keys, and so on;
  2. the link and order checks the schema can't express (`link_errors`): each source URL's
     scheme is `http` or `https` and its host (lower-cased, port dropped) is in `hosts`
     (`allowed_hosts`); each story's `id` equals `pipeline.ids.story_id` of its first source's URL
     (the earliest item's canonical URL, as select builds it); no two stories share an id;
     scores never rise from one story to the next (highest first). These checks skip anything
     not shaped as the schema expects (the schema reports that), so `edition_errors` never
     raises on a malformed edition.
  Any error fails the **whole edition**: nothing is dropped or repaired, nothing is published,
  and the run stops (criterion 10). Size is not a validation rule: an edition whose
  `serialise`d bytes reach `MAX_EDITION_BYTES` (100 KB, a PRD guess) only logs a warning.
- **The validate stage** (`run`). Assembles, validates and returns `ValidateOutput(edition,
  errors)`. Hosts come from `allowed_hosts(load_sources(ctx.sources_file))`. Writes
  `<out>/edition.json` (`serialise`d, atomically) only when `errors` is empty **and** there is at
  least one story; otherwise it writes no `edition.json` and removes one left by an earlier
  attempt. It writes nothing to `log.jsonl` (the README's decision values have none for it).
  Console (logger `pipeline.assemble`): `validate: <n> stories, valid` or `validate: invalid
  (<n> errors): <first error>`.
- **Publish** (`publish`). Refuses, raising `PublishRefused`, when `validated.errors` is non-empty
  or the edition has no stories: it writes nothing. Without `ctx.editions_dir` it writes
  nothing and returns `PublishOutput(path=None)` (console `publish: no --editions; nothing
  written`). Otherwise it writes the `serialise`d edition to `edition_path(editions_dir,
  date, version)` = `<editions>/<YYYY-MM-DD>.v<version>.json`, creating the folder, through a
  temporary file whose name doesn't end in `.json` then a rename, so a crash never leaves a
  partial edition. An edition file is never rewritten (PRD section 6): if the path already
  exists (a restart after publishing) it is left as it is, with a console warning, and its path
  returned. Console: `publish: wrote <path>`.
- **Serialisation** (`serialise`). UTF-8 JSON, `ensure_ascii=False`, 2-space indent, keys in the
  order above, one trailing newline; the same bytes go to `edition.json` and the published file.
  A 20-story edition at the word limits is under 100 KB.
- **Exit codes** (the runner, `pipeline/run.py`, README "Alert output"). Validate errors → exit
  3, `summary.txt` `invalid: <first error>` (`edition_errors(...)[0]`), nothing published.
  Valid with 0 stories → exit 4, `summary.txt` `empty: 0 stories`, nothing published. Otherwise
  publish runs. The summary line and exit after publishing (`ok <n> stories`, `thin <n>
  stories`, `source-down: ...`) are P8's and P9's. Precedence (README): cost-cap 2, then 3,
  then 4.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from pathlib import Path

from pipeline.models import PublishOutput, RunContext, SelectOutput, SummariseOutput, ValidateOutput
from pipeline.sources import Feed

log = logging.getLogger("pipeline.assemble")

SCHEMA_VERSION = 1
MAX_EDITION_BYTES = 100_000  # PRD section 10 "Size" [guess]: over it only warns
ALLOWED_SCHEMES = ("http", "https")
EDITION_FILE = "edition.json"  # in the run folder, written only when valid with at least one story


class PublishRefused(Exception):
    """`publish` was given an edition with errors or no stories; nothing was written."""


def allowed_hosts(feeds: Iterable[Feed]) -> frozenset[str]:
    """The hosts a source link may point at: each feed URL's host in the feed list
    (`config/sources.yaml`), lower-cased, port dropped (TDD section 4)."""
    raise NotImplementedError


def published_at(now: datetime) -> str:
    """`now` (which carries its offset) in IST, ISO 8601 to the second, e.g.
    `2026-12-11T05:07:00+05:30`."""
    raise NotImplementedError


def assemble(ctx: RunContext, selected: SelectOutput, summaries: SummariseOutput) -> dict[str, object]:
    """The edition file as a JSON-ready dict, built in code (module docstring, "Assemble")."""
    raise NotImplementedError


def link_errors(edition: object, hosts: frozenset[str]) -> list[str]:
    """The checks the schema can't express: source scheme and host, id = story id of the first
    source's URL, unique ids, scores highest first. One `<path>: <message>` line each, sorted;
    skips parts that aren't shaped as the schema expects, never raises."""
    raise NotImplementedError


def edition_errors(edition: object, hosts: frozenset[str]) -> list[str]:
    """Schema errors (`pipeline.edition.validate_edition`) and `link_errors`, together, sorted.
    Empty means the edition is valid."""
    raise NotImplementedError


def serialise(edition: Mapping[str, object]) -> bytes:
    """The bytes written to `edition.json` and to the published file (module docstring)."""
    raise NotImplementedError


def edition_path(editions_dir: Path, edition_date: date, version: int) -> Path:
    """`<editions_dir>/<YYYY-MM-DD>.v<version>.json`."""
    raise NotImplementedError


def run(ctx: RunContext, selected: SelectOutput, summaries: SummariseOutput) -> ValidateOutput:
    """The validate stage: assemble, check, and write `<out>/edition.json` only when valid with at
    least one story (module docstring, "The validate stage")."""
    raise NotImplementedError


def publish(ctx: RunContext, validated: ValidateOutput) -> PublishOutput:
    """The publish stage: write `<editions>/<date>.v<version>.json`, never over an existing file;
    raises `PublishRefused` on errors or zero stories (module docstring, "Publish")."""
    raise NotImplementedError

