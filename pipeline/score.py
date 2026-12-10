"""Stage 3, score: topic, score 0 to 10, excluded flag and a one-line reason per cluster
(issue P3; PRD sections 5.2 and 7; TDD section 6 stage 3, section 7).

Contract (the builder's stub; the test author writes tests from this and the issue):

- **Batches.** Clusters are sorted by cluster id and cut into batches of `BATCH_SIZE` (15);
  batch `n` (from 0) is one model call with reply name `score-<n>` (pipeline/README.md,
  "Recorded replies"). 30 clusters are 2 calls.
- **Request.** Model `llm.MODEL`, effort `EFFORT` ("low"), structured output against
  `pipeline/schemas/score_reply.schema.json`. The system prompt is
  `pipeline/prompts/score_v1.md` (the PRD section 7 rubric, verbatim), sent as one system text
  block marked for prompt caching (`cache_control` ephemeral), so the rubric is the cached
  prefix. The user message holds yesterday's stories (id and headline, from `yesterday`) as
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

from collections.abc import Mapping, Sequence

from pipeline import llm
from pipeline.meter import Meter
from pipeline.models import Cluster, ClusterOutput, RunContext, ScoreOutput

PROMPT_VERSION = "score_v1"
BATCH_SIZE = 15
EFFORT = "low"
MAX_TOKENS = 16_000  # output, thinking included
DESCRIPTION_CHARS = 200
# The rubric's bands, as PRD section 7 writes them; a reason names one of them.
BANDS = ("9 to 10", "7 to 8", "6", "3 to 5", "0 to 2")


def names_band(reason: str) -> bool:
    """Whether `reason` names one of the rubric's bands (`BANDS`) as a whole phrase."""
    raise NotImplementedError


def yesterday(ctx: RunContext) -> list[tuple[str, str]]:
    """(story id, headline) for each story in the highest version of the previous IST date's
    edition in `ctx.editions_dir` (`<date>.v<n>.json`). Empty when there is no such dir or file."""
    raise NotImplementedError


def batches(clusters: Sequence[Cluster]) -> list[list[Cluster]]:
    """Clusters sorted by id, in batches of BATCH_SIZE; batch n is reply `score-<n>`."""
    raise NotImplementedError


def build_request(batch: Sequence[Cluster], previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                  schema: Mapping[str, object]) -> dict[str, object]:
    """The request for one batch (see the module docstring)."""
    raise NotImplementedError


def run(ctx: RunContext, clusters: ClusterOutput, meter: Meter | None = None) -> ScoreOutput:
    """Score every cluster (see the module docstring)."""
    raise NotImplementedError
