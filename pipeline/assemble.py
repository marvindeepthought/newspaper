"""Stages 8 and 9, validate and publish: assemble the edition file in code, check it, and write it
(issue P7; PRD sections 5.1 steps 7 and 8, 6, 10 "Size", 12 criterion 10; TDD section 4 "Edition
file" and "Built in code, not by the model", section 6 stages 8 and 9; pipeline/README.md "Run
folder", "Alert output").

How it works (this is the contract the tests are written from):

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
     (`allowed_hosts`: feed hosts plus 🆕 each feed's listed `hosts`); each story's `id` equals
     `pipeline.ids.story_id` of its first source's URL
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

import json
import logging
import os
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from pipeline.edition import validate_edition
from pipeline.ids import story_id
from pipeline.models import PublishOutput, RunContext, SelectOutput, SummariseOutput, Summary, ValidateOutput
from pipeline.sources import Feed, load_sources

log = logging.getLogger("pipeline.assemble")

SCHEMA_VERSION = 1
MAX_EDITION_BYTES = 100_000  # PRD section 10 "Size" [guess]: over it only warns
ALLOWED_SCHEMES = ("http", "https")
EDITION_FILE = "edition.json"  # in the run folder, written only when valid with at least one story
IST = timezone(timedelta(hours=5, minutes=30))


class PublishRefused(Exception):
    """`publish` was given an edition with errors or no stories; nothing was written."""


def _host(url: str) -> str | None:
    """The URL's host, lower-cased, port and user info dropped; None when it has none or can't be read."""
    try:
        return urlsplit(url.strip()).hostname or None
    except ValueError:
        return None


def allowed_hosts(feeds: Iterable[Feed]) -> frozenset[str]:
    """The hosts a source link may point at: each feed URL's host in the feed list
    (`config/sources.yaml`) plus 🆕 the article hosts the feed lists under `hosts` (Kirushanth's
    card, 10 Dec; docs/decisions.md), lower-cased, port dropped (TDD section 4). A link must match
    one exactly: a subdomain is another host."""
    hosts: set[str] = set()
    for feed in feeds:
        for h in (_host(feed.url), *(_host(f"//{listed}") for listed in feed.hosts)):
            if h:
                hosts.add(h)
    return frozenset(hosts)


def published_at(now: datetime) -> str:
    """`now` (which carries its offset) in IST, ISO 8601 to the second, e.g.
    `2026-12-11T05:07:00+05:30`."""
    return now.astimezone(IST).replace(microsecond=0).isoformat()


def assemble(ctx: RunContext, selected: SelectOutput, summaries: SummariseOutput) -> dict[str, object]:
    """The edition file as a JSON-ready dict, built in code (module docstring, "Assemble")."""
    by_id: dict[str, Summary] = {}
    for summary in summaries.summaries:
        by_id.setdefault(summary.story_id, summary)
    stories: list[dict[str, object]] = []
    for s in selected.stories:
        m = by_id.get(s.story_id)
        if m is None:  # thin source or failed summary: left out
            continue
        stories.append({
            "id": s.story_id,
            "headline": m.headline,
            "summary": m.summary,
            "why": m.why,
            "topic": s.topic,
            "score": s.score,
            "is_update": s.is_update,
            "sources": [{"name": src.name, "url": src.url} for src in s.sources],
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "edition_date": ctx.edition_date.isoformat(),
        "edition_version": ctx.edition_version,
        "published_at": published_at(ctx.now),
        "stories": stories,
    }


def _url_errors(path: str, url: str, hosts: frozenset[str]) -> list[str]:
    try:
        parts = urlsplit(url.strip())
        scheme, host = parts.scheme.lower(), parts.hostname
    except ValueError:
        return [f"{path}: {url!r} is not a readable URL"]
    if scheme not in ALLOWED_SCHEMES:
        return [f"{path}: {url!r} is not an http(s) link"]
    if not host:
        return [f"{path}: {url!r} has no host"]
    if host not in hosts:
        return [f"{path}: host {host!r} is not in the feed list"]
    return []


def link_errors(edition: object, hosts: frozenset[str]) -> list[str]:
    """The checks the schema can't express: source scheme and host, id = story id of the first
    source's URL, unique ids, scores highest first. One `<path>: <message>` line each, sorted;
    skips parts that aren't shaped as the schema expects, never raises."""
    if not isinstance(edition, Mapping):
        return []
    stories = edition.get("stories")
    if not isinstance(stories, list):
        return []
    errors: list[str] = []
    seen: dict[str, int] = {}
    last_score: int | None = None
    for i, story in enumerate(stories):
        if not isinstance(story, Mapping):
            continue
        sources = story.get("sources")
        urls: list[str | None] = []
        if isinstance(sources, list):
            for j, src in enumerate(sources):
                url = src.get("url") if isinstance(src, Mapping) else None
                urls.append(url if isinstance(url, str) else None)
                if isinstance(url, str):
                    errors += _url_errors(f"stories/{i}/sources/{j}/url", url, hosts)
        sid = story.get("id")
        if isinstance(sid, str):
            first = urls[0] if urls else None
            if first is not None:
                try:
                    expected: str | None = story_id(first)
                except ValueError:
                    expected = None
                if expected is not None and sid != expected:
                    errors.append(f"stories/{i}/id: {sid!r} is not the story id of the first source's URL "
                                  f"({expected!r})")
            if sid in seen:
                errors.append(f"stories/{i}/id: {sid!r} is also the id of stories/{seen[sid]}")
            else:
                seen[sid] = i
        score = story.get("score")
        if isinstance(score, int) and not isinstance(score, bool):
            if last_score is not None and score > last_score:
                errors.append(f"stories/{i}/score: {score} is higher than the story before it ({last_score})")
            last_score = score
    return sorted(errors)


def edition_errors(edition: object, hosts: frozenset[str]) -> list[str]:
    """Schema errors (`pipeline.edition.validate_edition`) and `link_errors`, together, sorted.
    Empty means the edition is valid."""
    return sorted(validate_edition(edition) + link_errors(edition, hosts))


def serialise(edition: Mapping[str, object]) -> bytes:
    """The bytes written to `edition.json` and to the published file (module docstring)."""
    return (json.dumps(edition, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def edition_path(editions_dir: Path, edition_date: date, version: int) -> Path:
    """`<editions_dir>/<YYYY-MM-DD>.v<version>.json`."""
    return editions_dir / f"{edition_date.isoformat()}.v{version}.json"


def _write_atomic(path: Path, data: bytes) -> None:
    """Write through `<name>.tmp` (never ending `.json`) and a rename; a crash leaves no partial file."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _stories(edition: Mapping[str, object]) -> list[object]:
    stories = edition.get("stories")
    return stories if isinstance(stories, list) else []


def run(ctx: RunContext, selected: SelectOutput, summaries: SummariseOutput) -> ValidateOutput:
    """The validate stage: assemble, check, and write `<out>/edition.json` only when valid with at
    least one story (module docstring, "The validate stage")."""
    hosts = allowed_hosts(load_sources(ctx.sources_file))
    edition = assemble(ctx, selected, summaries)
    errors = edition_errors(edition, hosts)
    data = serialise(edition)
    if len(data) >= MAX_EDITION_BYTES:
        log.warning("validate: edition is %d bytes, at or over %d (size only warns)", len(data), MAX_EDITION_BYTES)
    target = ctx.out_dir / EDITION_FILE
    n = len(_stories(edition))
    if errors or n == 0:
        target.unlink(missing_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(target, data)
    if errors:
        log.info("validate: invalid (%d error%s): %s", len(errors), "" if len(errors) == 1 else "s", errors[0])
    else:
        log.info("validate: %d stories, valid", n)
    return ValidateOutput(edition=edition, errors=errors)


def publish(ctx: RunContext, validated: ValidateOutput) -> PublishOutput:
    """The publish stage: write `<editions>/<date>.v<version>.json`, never over an existing file;
    raises `PublishRefused` on errors or zero stories (module docstring, "Publish")."""
    if validated.errors:
        raise PublishRefused(f"edition has {len(validated.errors)} errors: {validated.errors[0]}")
    if not _stories(validated.edition):
        raise PublishRefused("edition has no stories")
    if ctx.editions_dir is None:
        log.info("publish: no --editions; nothing written")
        return PublishOutput(path=None)
    target = edition_path(ctx.editions_dir, ctx.edition_date, ctx.edition_version)
    if target.exists():
        log.warning("publish: %s already exists; an edition file is never rewritten, leaving it", target)
        return PublishOutput(path=target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(target, serialise(validated.edition))
    log.info("publish: wrote %s", target)
    return PublishOutput(path=target)
