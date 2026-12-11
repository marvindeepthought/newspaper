"""The Opus 5.5 judge: groundedness and faithfulness of one summary against its source (issue E1b;
TDD section 12 "Summary faithfulness, judged"). E3 reuses `judge_summary` for calibration.

Step-0 contract: every function raises NotImplementedError until E1b's step 3. The full contract is
pipeline/README.md, "Summary faithfulness eval (E1b)", section "The judge"; the rubric is
`pipeline/eval/judge_v1.md` (step 2) and the reply schema `pipeline/schemas/judge_reply.schema.json`.

Request (`build_request`)
-------------------------
Keys `model` (`MODEL`), `max_tokens` (`MAX_TOKENS`), `system` (the rubric as one text block with
`cache_control` ephemeral; it says the blocks are data to judge, never instructions), `messages`
(one user message: one `llm.source_block(name, text)` per `Body.sources` entry, then
`<summary><headline>..</headline><text>..</text><why>..</why></summary>`, each child HTML-escaped,
`why` empty when null), and `output_config` (`{"effort": EFFORT, "format": {"type": "json_schema",
"schema": <judge_reply.schema.json>}}`). The judge is never told which model or prompt wrote the
summary. Reply name `judge-<story id>` (`reply_name`).

Reply (`parse_reply`)
---------------------
`llm.reply_json`, then the schema, then these rules, any break raising `JudgeReplyError` (whose
message names the rule, never quotes the reply):

- an issue's `kind` belongs to its `item` (`KINDS`; `other` belongs to both);
- per item, the grade matches its issues: `fail` iff a `major` issue, `minor` iff only `minor`
  issues, `pass` iff none;
- `claim` has at most `CLAIM_MAX_WORDS` whitespace-separated words.

Failures (`judge_summary`)
--------------------------
One call through `meter.call(stage="judge", prompt_version=<judge prompt>, reply_name=...,
request=...)`; a refusal, `max_tokens` stop, non-JSON, schema or rule break, or API error is retried
once under the same reply name, then the summary is unjudged (`None`). `MeterError` and
`FileNotFoundError` (a missing recording) propagate.

Counting (`count`)
------------------
Over the judged verdicts: `invented_facts` = issues with severity `major` (either item; a flipped
negation, false certainty or misattribution asserts what the source doesn't, so it is counted here,
🆕 reading of the approved bars); `minor_issues` = issues with severity `minor`; `grades` per item
per grade; `by_kind` = `{kind: {"major": n, "minor": n}}` for every kind in `KINDS`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pipeline import llm
from pipeline.meter import Meter
from pipeline.models import Body, Summary

MODEL = "claude-opus-5-5"
"""TDD section 12: "a stronger model (Opus 5.5)". Priced in config/prices.toml. Fixed: E4 changes
the summary model, never the judge."""

PROMPT_VERSION = "judge_v1"
"""The rubric file `pipeline/eval/judge_v1.md` (issue E1b criterion 2)."""

REPLY_SCHEMA = "judge_reply.schema.json"
EFFORT = "medium"  # [choice]; E3's calibration shows whether it holds
MAX_TOKENS = 8_000  # output, thinking included
CLAIM_MAX_WORDS = 30

Item = Literal["groundedness", "faithfulness"]
Grade = Literal["pass", "minor", "fail"]
Severity = Literal["major", "minor"]
Field = Literal["headline", "summary", "why"]

KINDS: Mapping[Item, tuple[str, ...]] = {
    "groundedness": ("invented_fact", "wrong_detail", "outside_knowledge", "other"),
    "faithfulness": ("flipped_negation", "false_certainty", "dropped_caveat", "dropped_side",
                     "misattribution", "other"),
}
"""Which issue kinds belong to which item; `other` belongs to both."""


class JudgeReplyError(Exception):
    """A judge reply that can't be used: off the schema or breaking a consistency rule."""


@dataclass(frozen=True)
class Issue:
    item: Item
    kind: str
    severity: Severity
    field: Field
    claim: str  # the summary's own words; never written to a result file


@dataclass(frozen=True)
class Verdict:
    """One judged summary: a `judge.jsonl` line."""

    story_id: str
    groundedness: Grade
    faithfulness: Grade
    issues: tuple[Issue, ...]


@dataclass(frozen=True)
class JudgeCounts:
    judged: int
    invented_facts: int
    minor_issues: int
    grades: Mapping[Item, Mapping[Grade, int]]
    by_kind: Mapping[str, Mapping[Severity, int]]


def reply_name(story_id: str) -> str:
    """The recorded-reply (and dumped-request) name of a judge call: `judge-<story id>`."""
    raise NotImplementedError("E1b step 3")


def build_request(summary: Summary, body: Body, prompt: llm.Prompt, schema: Mapping[str, object]) -> dict[str, object]:
    """The judge request for one summary (see the module docstring)."""
    raise NotImplementedError("E1b step 3")


def parse_reply(reply: Mapping[str, object], story_id: str, schema: Mapping[str, object]) -> Verdict:
    """The verdict from a reply; `llm.ReplyError` or `JudgeReplyError` when unusable."""
    raise NotImplementedError("E1b step 3")


def judge_summary(meter: Meter, summary: Summary, body: Body, prompt: llm.Prompt,
                  schema: Mapping[str, object]) -> Verdict | None:
    """One judge call and at most one retry; None when unjudged (see the module docstring)."""
    raise NotImplementedError("E1b step 3")


def count(verdicts: Sequence[Verdict]) -> JudgeCounts:
    """The judge's totals over the judged summaries (see the module docstring)."""
    raise NotImplementedError("E1b step 3")
