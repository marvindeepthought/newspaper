"""Stage 3, score: topic, score 0 to 10, excluded flag and a one-line reason per cluster
(issue P3; PRD sections 5.2 and 7; TDD section 6 stage 3, section 7).

How it works (this was the contract the tests were written from):

- **Batches.** Clusters are sorted by cluster id and cut into batches of `BATCH_SIZE` (15);
  batch `n` (from 0) is one model call with reply name `score-<n>` (pipeline/README.md,
  "Recorded replies"). 30 clusters are 2 calls.
- **Request.** Model `llm.MODEL`, effort `EFFORT` ("low"), structured output against
  `pipeline/schemas/score_reply.schema.json`. The system prompt is
  `pipeline/prompts/<PROMPT_VERSION>.md`, sent as one system text block marked for prompt
  caching (`cache_control` ephemeral), so the rubric is the cached prefix. 🆕 `PROMPT_VERSION` is
  `score_v2` (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"): the same reply
  contract, bands, exclusions and 3-or-more-sources rule as `score_v1` (the PRD section 7 rubric,
  verbatim, kept unchanged for older recordings), with bands that rate how much this reader would
  want the story in a short morning digest, written from the dev half of the labels only.
  The user message holds yesterday's stories (id and headline, from `yesterday`) as
  hidden context, then each cluster with its id and source count and each of its items (source
  name, title, the first `DESCRIPTION_CHARS` characters of its description) inside its own
  `<source name="...">` block (`llm.source_block`).
- **Reply.** `{"scores": [{"cluster_id", "topic", "score", "excluded", "reason", "continues",
  "new_fact"}]}`. A score for a cluster id not in the call is ignored; a repeated id keeps the
  first. `continues` must be the id of one of yesterday's stories, else it and `new_fact` are set
  to null (logged). `new_fact` without `continues`, or blank, is null. A reason that names no
  rubric band (`names_band`) is kept and logged.
- **Results.** Each Score is appended to `<out>/score.jsonl` as its call returns. On a restart,
  clusters with a line already are not sent again; a batch with nothing left makes no call, and
  a batch with some left sends only those, under the same reply name.
- **Failures.** A call whose reply is refused (`stop_reason` `refusal`), cut off (`max_tokens`),
  not JSON, not valid for the schema, or that leaves some of its clusters unscored, or that
  fails with an API error, is retried once with the clusters still unscored, under the same
  reply name. Clusters still unscored after the retry are dropped: one `log.jsonl` line each,
  `{"stage": "score", "id": <cluster id>, "topic": null, "score": null, "kept": false,
  "decision": "refused", "reason": <why>}`. Meter errors (cost cap, refused request, bad cost
  file) and a missing recorded reply are not model failures: they stop the run.
- **Output.** `ScoreOutput` with one Score per scored cluster, in cluster-id order.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from html import escape

import jsonschema
from pydantic import ValidationError

from pipeline import llm
from pipeline.meter import Meter, MeterError
from pipeline.models import Cluster, ClusterOutput, RunContext, Score, ScoreOutput

log = logging.getLogger("pipeline.score")

PROMPT_VERSION = "score_v2"
BATCH_SIZE = 15
EFFORT = "low"
MAX_TOKENS = 16_000  # output, thinking included; TDD section 7 guesses ~2K a call
DESCRIPTION_CHARS = 200
# The rubric's bands, as PRD section 7 writes them; a reason names one of them.
BANDS = ("9 to 10", "7 to 8", "6", "3 to 5", "0 to 2")
_BAND = re.compile(r"(?<![\w.])(?:" + "|".join(re.escape(b) for b in BANDS) + r")(?![\w.])")
_EDITION = re.compile(r"^(\d{4}-\d{2}-\d{2})\.v(\d+)\.json$")


def names_band(reason: str) -> bool:
    """Whether `reason` names one of the rubric's bands (`BANDS`) as a whole phrase."""
    return _BAND.search(reason) is not None


# --- inputs ---------------------------------------------------------------------------------------


def yesterday(ctx: RunContext) -> list[tuple[str, str]]:
    """(story id, headline) for each story in the highest version of the previous IST date's
    edition in `ctx.editions_dir` (`<date>.v<n>.json`). Empty when there is no such dir or file.
    A file that exists but can't be read raises: a silent miss would re-run yesterday's stories."""
    if ctx.editions_dir is None or not ctx.editions_dir.is_dir():
        return []
    day = (ctx.edition_date - timedelta(days=1)).isoformat()
    versions = []
    for path in ctx.editions_dir.iterdir():
        m = _EDITION.match(path.name)
        if m and m.group(1) == day:
            versions.append((int(m.group(2)), path))
    if not versions:
        log.info("score: no edition for %s, so no continuing stories", day)
        return []
    path = max(versions)[1]
    data = json.loads(path.read_text(encoding="utf-8"))
    stories = data["stories"]
    if not isinstance(stories, list):
        raise ValueError(f"{path}: stories is not a list")
    out = [(str(s["id"]), str(s["headline"])) for s in stories]
    log.info("score: %d stories from %s as yesterday's context", len(out), path.name)
    return out


def batches(clusters: Sequence[Cluster]) -> list[list[Cluster]]:
    """Clusters sorted by id, in batches of BATCH_SIZE; batch n is reply `score-<n>`."""
    ordered = sorted(clusters, key=lambda c: c.id)
    return [ordered[i:i + BATCH_SIZE] for i in range(0, len(ordered), BATCH_SIZE)]


def cluster_block(cluster: Cluster) -> str:
    items = "\n".join(
        llm.source_block(i.source, f"title: {i.title}\ndescription: {i.description[:DESCRIPTION_CHARS]}")
        for i in cluster.items)
    count = len({i.source for i in cluster.items})
    return f'<cluster id="{escape(cluster.id, quote=True)}" sources="{count}">\n{items}\n</cluster>'


def yesterday_block(previous: Sequence[tuple[str, str]]) -> str:
    if not previous:
        return "<yesterday>\n(no edition yesterday)\n</yesterday>"
    lines = "\n".join(f'<story id="{escape(sid, quote=True)}">{escape(headline, quote=False)}</story>'
                      for sid, headline in previous)
    return f"<yesterday>\n{lines}\n</yesterday>"


def build_request(batch: Sequence[Cluster], previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                  schema: Mapping[str, object], *, model: str = llm.MODEL) -> dict[str, object]:
    """The request for one batch (see the module docstring). `model` is for the eval (E1a)."""
    body = "\n\n".join(cluster_block(c) for c in batch)
    text = f"{yesterday_block(previous)}\n\nScore these {len(batch)} clusters.\n\n{body}"
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        # The rubric is the stable prefix, marked for caching (TDD section 7).
        "system": [{"type": "text", "text": prompt.text, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": dict(schema)}},
    }


# --- reply ----------------------------------------------------------------------------------------


class ScoreReplyError(Exception):
    """A score reply that can't be used at all."""


def _clean(entry: Mapping[str, object], known: set[str], name: str) -> Score:
    continues = entry["continues"]
    new_fact = entry["new_fact"]
    if isinstance(new_fact, str) and not new_fact.strip():
        new_fact = None
    if continues is not None and continues not in known:
        log.warning("score: %s: %s continues %r, not one of yesterday's stories; cleared",
                    name, entry["cluster_id"], continues)
        continues, new_fact = None, None
    if continues is None and new_fact is not None:
        log.warning("score: %s: %s has a new fact but continues no story; cleared", name, entry["cluster_id"])
        new_fact = None
    return Score.model_validate({**entry, "continues": continues, "new_fact": new_fact})


def parse_reply(reply: Mapping[str, object], wanted: set[str], known: set[str], schema: Mapping[str, object],
                name: str) -> list[Score]:
    """The reply's scores for clusters in `wanted`, first per id. Raises ScoreReplyError (or
    llm.ReplyError) when nothing in it can be used."""
    data = llm.reply_json(reply)
    try:
        jsonschema.Draft202012Validator(schema).validate(data)
    except jsonschema.ValidationError as e:
        raise ScoreReplyError(f"reply does not match the schema: {e.message}") from e
    assert isinstance(data, dict)
    out: list[Score] = []
    seen: set[str] = set()
    ignored = 0
    for entry in data["scores"]:
        cid = entry["cluster_id"]
        if cid not in wanted or cid in seen:
            ignored += 1
            continue
        try:
            s = _clean(entry, known, name)
        except ValidationError as e:
            log.warning("score: %s: unusable score for %s: %s", name, cid, e)
            continue
        seen.add(cid)
        if not names_band(s.reason):
            log.warning("score: %s: reason for %s names no rubric band: %r", name, cid, s.reason)
        out.append(s)
    if ignored:
        log.warning("score: %s: ignored %d scores for unknown or repeated clusters", name, ignored)
    return out


# --- the stage --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Drop:
    cluster_id: str
    reason: str

    def as_json(self) -> dict[str, object]:
        return {"stage": "score", "id": self.cluster_id, "topic": None, "score": None, "kept": False,
                "decision": "refused", "reason": self.reason}


def _read_done(ctx: RunContext, wanted: set[str]) -> dict[str, Score]:
    """Scores already in score.jsonl for this run's clusters (the resume state), first per id."""
    path = ctx.out_dir / "score.jsonl"
    done: dict[str, Score] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = Score.model_validate_json(line)
            if s.cluster_id in wanted:
                done.setdefault(s.cluster_id, s)
    return done


def _append(ctx: RunContext, name: str, rows: Sequence[Mapping[str, object]]) -> None:
    if not rows:
        return
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    with (ctx.out_dir / name).open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def score_batch(ctx: RunContext, meter: Meter, n: int, todo: Sequence[Cluster],
                previous: Sequence[tuple[str, str]], prompt: llm.Prompt, schema: Mapping[str, object], *,
                model: str = llm.MODEL, prompt_version: str = PROMPT_VERSION) -> list[Score]:
    """One batch: a call, and one retry with whatever it left unscored. Appends each Score to
    score.jsonl as its call returns, and a `refused` log line for each cluster still unscored.
    `model` and `prompt_version` default to the daily run's; the eval (E1a) passes its own."""
    name = f"score-{n}"
    known = {sid for sid, _ in previous}
    left = list(todo)
    got: list[Score] = []
    why = ""
    for attempt in (1, 2):
        request = build_request(left, previous, prompt, schema, model=model)
        wanted = {c.id for c in left}
        try:
            reply = meter.call(stage="score", prompt_version=prompt_version, reply_name=name, request=request)
            scores = parse_reply(reply, wanted, known, schema, name)
        except (MeterError, FileNotFoundError):
            raise  # the cost cap, a refused request or a missing recording stops the run
        except Exception as e:
            why = f"{type(e).__name__}: {e}"
            scores = []
        else:
            why = "not scored in the reply"
        _append(ctx, "score.jsonl", [s.model_dump(mode="json") for s in scores])
        got.extend(scores)
        scored = {s.cluster_id for s in scores}
        left = [c for c in left if c.id not in scored]
        if not left:
            break
        log.warning("score: %s attempt %d left %d of %d clusters unscored (%s)%s", name, attempt, len(left),
                    len(todo), why, "; retrying them once" if attempt == 1 else "; dropped")
    drops = [Drop(c.id, f"score call {name} failed twice: {why}") for c in left]
    _append(ctx, "log.jsonl", [d.as_json() for d in drops])
    return got


def run(ctx: RunContext, clusters: ClusterOutput, meter: Meter | None = None, *,
        model: str = llm.MODEL, prompt_version: str = PROMPT_VERSION) -> ScoreOutput:
    """Score every cluster (see the module docstring). `model` and `prompt_version` (the file
    `pipeline/prompts/<prompt_version>.md`) default to the daily run's; the eval (E1a) passes its own."""
    if not clusters.clusters:
        log.info("score: no clusters, no call")
        return ScoreOutput(scores=[])
    wanted = {c.id for c in clusters.clusters}
    done = _read_done(ctx, wanted)
    if done:
        log.info("score: reusing %d scores from score.jsonl", len(done))
    plan = [(n, [c for c in batch if c.id not in done]) for n, batch in enumerate(batches(clusters.clusters))]
    plan = [(n, todo) for n, todo in plan if todo]
    if plan:
        meter = meter or llm.make_meter(ctx)
        prompt = llm.load_prompt(prompt_version)
        schema = llm.load_schema("score_reply.schema.json")
        previous = yesterday(ctx)
        for n, todo in plan:
            for s in score_batch(ctx, meter, n, todo, previous, prompt, schema, model=model,
                                 prompt_version=prompt_version):
                done.setdefault(s.cluster_id, s)
    out = ScoreOutput(scores=[done[cid] for cid in sorted(done)])
    log.info("score: %d of %d clusters scored", len(out.scores), len(wanted))
    return out
