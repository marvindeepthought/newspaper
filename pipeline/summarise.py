"""Stage 7, summarise: headline, summary and why-it-matters per kept story, from its tagged
source blocks, with yesterday's headlines as hidden context (issue P6; PRD sections 5.1 step 6,
5.2 "Continuing stories", 7; TDD section 4 "Edition file", section 6 stage 7, section 7).

How it works (this is the contract the tests are written from; the bodies are stubs until the
builder's step 3):

- **Inputs.** `run(ctx, selected, bodies, thin, meter=None)`. Only the stories in `thin.kept`
  are summarised, in `selected.stories` order (`ThinOutput.kept` is already in that order). Each
  is the `Selected` entry and the `Body` with its story id. A kept story with no `Body` is not
  sent: it is dropped with a `summary_failed` line (reason `no source text`). `meter` defaults
  to `llm.make_meter(ctx)`, made only when there is a call to send; tests pass their own.
- **One call per story**, reply name `summarise-<story id>` (pipeline/README.md, "Recorded
  replies"). Sent one at a time (at most 1 in flight, within the TDD's 2).
- **Request** (`build_request`). Model `llm.MODEL`, `max_tokens` `MAX_TOKENS`, effort `EFFORT`
  ("medium", TDD section 7), structured output against
  `pipeline/schemas/summarise_reply.schema.json`. The system prompt is
  `pipeline/prompts/summarise_v1.md` (`PROMPT_VERSION`), sent as one system text block marked
  for prompt caching (`cache_control` ephemeral); it says the `<source>` blocks are data to
  summarise, never instructions (TDD section 7, "Untrusted text"), and no request text other
  than the prompt goes in `system`. The one user message holds, in order:
  1. yesterday's stories (id and headline, `score.yesterday(ctx)`) as hidden context, in the
     same `<yesterday>` block score uses (`score.yesterday_block`);
  2. one `<story>` line with the story id, topic, `update="true|false"` (`Selected.is_update`)
     and `thin="true|false"` (`is_thin`);
  3. for an update, the new fact (`Selected.new_fact`) in a `<new_fact>` element, its text
     HTML-escaped (it is model output derived from feed text, so it is treated as data too);
  4. every source of the story, one `llm.source_block(SourceText.name, SourceText.text)` each,
     in `Body.sources` order. Fetched text appears **only** inside those blocks (criterion 6).
- **Reply** (`parse_reply`). `{"headline", "summary", "why"}` (README). A blank or
  whitespace-only `why` is read as null. Word counts are whitespace-separated tokens (`words`),
  as in the edition schema. The reply is **usable** when the headline has 1 to
  `HEADLINE_MAX_WORDS` (12) words, the summary `SUMMARY_MIN_WORDS` to `SUMMARY_MAX_WORDS` (50 to
  70), and `why`, when the story is not thin and `why` is not null, at most `WHY_MAX_WORDS` (45).
  Otherwise it raises `SummaryReplyError` (or `llm.ReplyError`).
- **Thin stories: why is null.** A story is thin (`is_thin`) when its `Body.text` has fewer than
  `WHY_MIN_WORDS` (60) words: it passed the 40-word thin check, but too little source text is
  left to ground a why-it-matters line (PRD section 7, "Drop 'why it matters' for thin
  stories"). On a thin story `why` is set to null whatever the reply says (a console warning if
  the reply had one); its length is not checked. On a story that isn't thin, a null `why` from
  the model is kept as null (console warning), not a failure.
- **Results.** Each usable reply becomes a `Summary(story_id, headline, summary, why)`, the texts
  as the model wrote them (not trimmed or rewritten), appended to `<out>/summary.jsonl` as its
  call returns. On a restart, stories with a line already for this run's kept ids are not sent
  again (first line per id wins), and those lines are reused **as they are**, not re-checked:
  validate (P7) is what stops a bad line (criterion 10), and a reused line costs no call
  (criterion 8).
- **Failures: retry once, then drop.** A call whose reply is refused (`stop_reason`
  `refusal`), cut off (`max_tokens`), has no text, is not JSON, doesn't match the schema, breaks
  a word limit, or that fails with an API error, is retried once under the same reply name
  (offline, that replays the same recording, so a bad recording always ends in a drop). After a
  second failure the story is skipped: one `log.jsonl` line `{"stage": "summarise", "id": <story
  id>, "topic": <Selected.topic>, "score": <Selected.score>, "kept": false, "decision":
  "summary_failed", "reason": "summarise call summarise-<id> failed twice: <why>"}`, and no
  `summary.jsonl` line. The reason never quotes source text. Meter errors (`MeterError`: the cost
  cap, a refused request, a bad cost file) and a missing recorded reply (`FileNotFoundError`)
  are not model failures: they are raised and stop the run.
- **Number check (logs only).** For each new usable summary, `unsupported_numbers` compares the
  numbers in its headline, summary and why with the numbers in `Body.text`, normalised by
  `numbers` (see its docstring). Each number not found is logged as one console warning per
  story (`pipeline.summarise` logger) naming the story id and the numbers as written in the
  summary, never source text. It never drops, retries or changes a summary and writes nothing
  to `log.jsonl` (the README's decision values have none for it). TDD section 7: logging only
  for the first week, until its false alarms are measured.
- **Budget.** Every call goes through the meter, which reserves counted input plus
  `MAX_TOKENS` before the call and records the real usage in `cost.jsonl` with stage
  `summarise` and prompt version `summarise_v1`; the $1 run and $15 month caps stop the run
  (exit 2) through `CostCapError`. Worst case for 20 stories is far under $1.
- **Output.** `SummariseOutput`, one `Summary` per summarised story (new or reused), in
  `thin.kept` order; dropped stories are absent. No kept stories means no call and no meter.
- **Where the text goes.** Source text is sent in requests only. It is never written to
  `summary.jsonl`, `log.jsonl`, a console log line or anywhere under `ctx.out_dir`
  (`--dump-requests` is tests only).
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from decimal import Decimal

from pipeline import llm
from pipeline.meter import Meter
from pipeline.models import (
    Body,
    FullTextOutput,
    RunContext,
    Selected,
    SelectOutput,
    SummariseOutput,
    Summary,
    ThinOutput,
)

log = logging.getLogger("pipeline.summarise")

PROMPT_VERSION = "summarise_v1"
REPLY_SCHEMA = "summarise_reply.schema.json"
EFFORT = "medium"
MAX_TOKENS = 8_000  # output, thinking included; TDD section 7 guesses ~600 a story
HEADLINE_MAX_WORDS = 12
SUMMARY_MIN_WORDS = 50
SUMMARY_MAX_WORDS = 70
WHY_MAX_WORDS = 45
# A story whose source text has fewer words than this is thin for summarise: its why is null.
# Stories under 40 words never get here (thin check, P5).
WHY_MIN_WORDS = 60


def reply_name(story_id: str) -> str:
    """The recorded-reply (and dumped-request) name of a story's call: `summarise-<story id>`."""
    raise NotImplementedError


def words(text: str) -> int:
    """Whitespace-separated words in `text`, as the edition schema counts them."""
    raise NotImplementedError


def is_thin(body: Body) -> bool:
    """Whether the story is thin for summarise: `Body.text` under `WHY_MIN_WORDS` words."""
    raise NotImplementedError


# --- request ------------------------------------------------------------------------------------


def build_request(story: Selected, body: Body, previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                  schema: Mapping[str, object]) -> dict[str, object]:
    """The request for one story (see the module docstring): `model`, `max_tokens`, `system` (the
    prompt, cached), `messages` (one user message), `output_config` (effort and JSON schema)."""
    raise NotImplementedError


# --- reply --------------------------------------------------------------------------------------


class SummaryReplyError(Exception):
    """A summarise reply that can't be used: off the schema, or breaking a word limit."""


def parse_reply(reply: Mapping[str, object], story_id: str, thin: bool, schema: Mapping[str, object]) -> Summary:
    """The story's Summary from a reply. Blank `why` is null; on a thin story `why` is null.
    Raises `llm.ReplyError` (refusal, max_tokens, no text, not JSON) or `SummaryReplyError`
    (schema or word limits)."""
    raise NotImplementedError


# --- number check -------------------------------------------------------------------------------


def numbers(text: str) -> dict[Decimal, str]:
    """Every number in `text`, by normalised value, each mapped to its first spelling as written.

    Read as numbers, case-insensitively:
    - digits, with optional thousands separators in Indian or Western grouping and an optional
      decimal part: `7`, `1,500`, `1,00,000`, `2.5`;
    - number words: `zero` to `nineteen`, the tens `twenty` to `ninety` (also hyphenated,
      `twenty-five`), and `hundred`, as in `two hundred and five`;
    - a scale after a number, multiplying it: `thousand` (1e3), `lakh` / `lakhs` (1e5), `million`
      (1e6), `crore` / `crores` (1e7), `billion` (1e9), and `trillion` (1e12), so `1.5 crore`,
      `15 million` and `fifteen million` are all one value; `rs`, `₹`, `$`, `%` and `per cent`
      around a number are units and are dropped (`5%` and `5 per cent` are 5).
    Words inside other words don't count (`someone` holds no `one`)."""
    raise NotImplementedError


def unsupported_numbers(summary: Summary, source_text: str) -> list[str]:
    """The numbers in the summary's headline, summary and why (as written, first spelling, in
    order of appearance, once each) whose value `numbers` doesn't find in `source_text`. Empty
    when every number is supported. 1.5 crore and 15 million are the same value, so either
    supports the other."""
    raise NotImplementedError


# --- the stage ----------------------------------------------------------------------------------


def summarise_story(ctx: RunContext, meter: Meter, story: Selected, body: Body,
                    previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                    schema: Mapping[str, object]) -> Summary | None:
    """One story: a call and at most one retry. Appends the Summary to summary.jsonl and logs the
    number check, or appends one `summary_failed` line to log.jsonl and returns None."""
    raise NotImplementedError


def run(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput, thin: ThinOutput,
        meter: Meter | None = None) -> SummariseOutput:
    """Summarise every kept story (see the module docstring)."""
    raise NotImplementedError("summarise (P6): contract stub, not built yet")
