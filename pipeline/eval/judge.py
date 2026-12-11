"""The Opus 5.5 judge: groundedness and faithfulness of one summary against its source (issue E1b;
TDD section 12 "Summary faithfulness, judged"). E3 reuses `judge_summary` for calibration.

The full contract is pipeline/README.md, "Summary faithfulness eval (E1b)", section "The judge"; the rubric is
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
- `claim` has at most `CLAIM_MAX_WORDS` whitespace-separated words;
- 🆕 when `summary` is given, `claim` is an exact substring of the summary field `field` names
  (`headline`, `summary` or `why`; a null `why` holds no claim), with no trimming, folding or
  normalising, so no source text or judge wording reaches `judge.jsonl`. The refusal names the
  issue's index and field, never the claim. `judge_summary` (so the runner) always passes it.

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

import html
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import jsonschema

from pipeline import llm
from pipeline.meter import Meter, MeterError
from pipeline.models import Body, Summary

log = logging.getLogger("pipeline.eval.judge")

PROMPTS_DIR = Path(__file__).resolve().parent
"""The judge rubric lives beside the eval code (`pipeline/eval/<version>.md`), not in
`pipeline/prompts/`: it is never a production prompt."""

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

ITEMS: tuple[Item, ...] = ("groundedness", "faithfulness")
GRADES: tuple[Grade, ...] = ("pass", "minor", "fail")
SEVERITIES: tuple[Severity, ...] = ("major", "minor")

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
    return f"judge-{story_id}"


def load_prompt(version: str = PROMPT_VERSION) -> llm.Prompt:
    """The rubric `pipeline/eval/<version>.md`; FileNotFoundError when there is no such file."""
    return llm.load_prompt(version, prompts_dir=PROMPTS_DIR)


def _esc(text: str | None) -> str:
    return html.escape(text or "", quote=False)


def summary_block(summary: Summary) -> str:
    """The summary under test as data: every child HTML-escaped (model output derived from feed text)."""
    return (f"<summary><headline>{_esc(summary.headline)}</headline><text>{_esc(summary.summary)}</text>"
            f"<why>{_esc(summary.why)}</why></summary>")


def build_request(summary: Summary, body: Body, prompt: llm.Prompt, schema: Mapping[str, object]) -> dict[str, object]:
    """The judge request for one summary (see the module docstring)."""
    sources = "\n".join(llm.source_block(s.name, s.text) for s in body.sources)
    text = (f"Judge this summary against its sources.\n\n{sources}\n\n{summary_block(summary)}")
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": prompt.text, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": dict(schema)}},
    }


def _grade_for(issues: Sequence[Issue], item: Item) -> Grade:
    severities = {i.severity for i in issues if i.item == item}
    if "major" in severities:
        return "fail"
    return "minor" if severities else "pass"


def _field_text(summary: Summary, field: Field) -> str | None:
    if field == "headline":
        return summary.headline
    if field == "summary":
        return summary.summary
    return summary.why


def parse_reply(reply: Mapping[str, object], story_id: str, schema: Mapping[str, object], *,
                summary: Summary | None = None) -> Verdict:
    """The verdict from a reply; `llm.ReplyError` or `JudgeReplyError` when unusable. No message
    quotes the reply (its claims are the summary's words, which can echo the source). With `summary`,
    every claim must be a verbatim substring of the field it names (see the module docstring)."""
    data = llm.reply_json(reply)
    try:
        jsonschema.Draft202012Validator(schema).validate(data)
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path) or "(top level)"
        raise JudgeReplyError(f"reply does not match the schema at {where} ({e.validator})") from None
    assert isinstance(data, dict)
    issues: list[Issue] = []
    for n, raw in enumerate(data["issues"]):
        item = cast(Item, raw["item"])
        kind = str(raw["kind"])
        if kind not in KINDS[item]:
            raise JudgeReplyError(f"issue {n}: kind {kind} does not belong to item {item}")
        claim = str(raw["claim"])
        if len(claim.split()) > CLAIM_MAX_WORDS:
            raise JudgeReplyError(f"issue {n}: claim has {len(claim.split())} words, over {CLAIM_MAX_WORDS}")
        field = cast(Field, raw["field"])
        if summary is not None:
            text = _field_text(summary, field)
            if text is None or claim not in text:
                raise JudgeReplyError(f"issue {n}: claim is not a verbatim quote of the summary's {field}")
        issues.append(Issue(item=item, kind=kind, severity=cast(Severity, raw["severity"]),
                            field=field, claim=claim))
    grades: dict[Item, Grade] = {}
    for item in ITEMS:
        given = cast(Grade, data[item])
        expected = _grade_for(issues, item)
        if given != expected:
            raise JudgeReplyError(f"{item} is graded {given} but its issues make it {expected}")
        grades[item] = given
    return Verdict(story_id=story_id, groundedness=grades["groundedness"], faithfulness=grades["faithfulness"],
                   issues=tuple(issues))


def judge_summary(meter: Meter, summary: Summary, body: Body, prompt: llm.Prompt,
                  schema: Mapping[str, object]) -> Verdict | None:
    """One judge call and at most one retry; None when unjudged (see the module docstring)."""
    name = reply_name(summary.story_id)
    request = build_request(summary, body, prompt, schema)
    for attempt in (1, 2):
        try:
            reply = meter.call(stage="judge", prompt_version=prompt.version, reply_name=name, request=request)
            return parse_reply(reply, summary.story_id, schema, summary=summary)
        except (MeterError, FileNotFoundError):
            raise  # the cost cap, a refused request or a missing recording stops the eval
        except Exception as e:  # a refusal, cut-off, bad reply or API error: retry once
            log.warning("judge: %s attempt %d failed (%s: %s)%s", name, attempt, type(e).__name__, e,
                        "; retrying once" if attempt == 1 else "; unjudged")
    return None


def count(verdicts: Sequence[Verdict]) -> JudgeCounts:
    """The judge's totals over the judged summaries (see the module docstring)."""
    grades: dict[Item, dict[Grade, int]] = {item: {g: 0 for g in GRADES} for item in ITEMS}
    by_kind: dict[str, dict[Severity, int]] = {}
    for item in ITEMS:
        for kind in KINDS[item]:
            by_kind.setdefault(kind, {s: 0 for s in SEVERITIES})
    invented = minor = 0
    for v in verdicts:
        grades["groundedness"][v.groundedness] += 1
        grades["faithfulness"][v.faithfulness] += 1
        for i in v.issues:
            by_kind[i.kind][i.severity] += 1
            if i.severity == "major":
                invented += 1  # every major issue, either item (the 🆕 reading in the module docstring)
            else:
                minor += 1
    return JudgeCounts(judged=len(verdicts), invented_facts=invented, minor_issues=minor, grades=grades,
                       by_kind=by_kind)
