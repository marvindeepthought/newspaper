"""Stage 7, summarise: headline, summary and why-it-matters per kept story, from its tagged
source blocks, with yesterday's headlines as hidden context (issue P6; PRD sections 5.1 step 6,
5.2 "Continuing stories", 7; TDD section 4 "Edition file", section 6 stage 7, section 7).

How it works (this was the contract the tests were written from):

- **Inputs.** `run(ctx, selected, bodies, thin, meter=None)`. Only the stories in `thin.kept`
  are summarised, in `selected.stories` order (`ThinOutput.kept` is already in that order). Each
  is the `Selected` entry and the `Body` with its story id. A kept story with no `Body` is not
  sent: it is dropped with a `summary_failed` line (reason `no source text`). `meter` defaults
  to `llm.make_meter(ctx)`, made only when there is a call to send; tests pass their own.
- **One call per story**, reply name `summarise-<story id>` (pipeline/README.md, "Recorded
  replies"). Sent one at a time (at most 1 in flight, within the TDD's 2).
- **Request** (`build_request`). Model `llm.SUMMARISE_MODEL` (🆕 E4: Sonnet 5.5; cluster and score
  keep `llm.MODEL`, Haiku), `max_tokens` `MAX_TOKENS`, effort `EFFORT`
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
  Otherwise it raises `SummaryReplyError` (`SummaryLengthError` for a word limit) or `llm.ReplyError`.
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
  (offline, that replays the same recording, so a bad recording always ends in a drop).
  Every failure but a word limit or a copy retries with the original request, byte for byte. 🆕 A reply
  that parses but breaks a word limit (`SummaryLengthError`, which names every failing field)
  retries with the original request unchanged plus one more user message, a short note
  (`length_note`, under 60 words) giving each failing field, its counted words (`words`) and the
  allowed range; it holds field names, numbers and fixed words only, never reply or source text
  (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"; pipeline/README.md, "Summary
  length retry note"). 🆕 A reply that parses and copies a run of `datawriter.WINDOW_WORDS`
  (20) words verbatim from a fetched page (see "Verbatim-copy check") retries the same way with
  a copy note (`copy_note`) instead, or with both notes in one message when it also broke a word
  limit. After a
  second failure the story is skipped: one `log.jsonl` line `{"stage": "summarise", "id": <story
  id>, "topic": <Selected.topic>, "score": <Selected.score>, "kept": false, "decision":
  "summary_failed", "reason": "summarise call summarise-<id> failed twice: <why>"}`, and no
  `summary.jsonl` line (for a copy, `<why>` starts `verbatim copy in <fields>`). The reason
  never quotes source text. Meter errors (`MeterError`: the cost
  cap, a refused request, a bad cost file) and a missing recorded reply (`FileNotFoundError`)
  are not model failures: they are raised and stop the run.
- 🆕 **Verbatim-copy check** (go-live blocker, 18 Dec; pipeline/README.md, "Verbatim-copy
  retry"). The datawriter's layer 2 refuses a whole commit holding 20 copied page words, so
  summarise catches the copy first. `copy_windows` builds, once per run, the datawriter's page
  windows (`datawriter._windows_of` over each `from_rss` false `Body.sources[]` text of every
  body passed to `run`, each source on its own) minus its RSS windows (`from_rss` true sources,
  and the `title` and `description` of every item in `<out>/state/fetch.json` when it parses as
  `FetchOutput`; missing or unparseable adds none). `copied_fields` checks the reply's headline,
  summary and why as stored (a thin story's nulled why is not checked), each field on its own,
  whether or not it also broke a word limit. A copy is a failed attempt: retried once with the
  copy note (field names and fixed words only, at most 60 words; with the length note, at most 120),
  dropped on a second failure. Warnings and the drop reason name the fields, never the words.
  Reused `summary.jsonl` lines are not re-checked (the datawriter still checks them). The
  summary eval (E1b) and judge calibration (E3) call `run` with `copy_check=False`, so they see
  the model's replies as before (calibration keeps its own article-text guard).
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

import json
import logging
import re
from collections.abc import Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path

import jsonschema

from pipeline import llm, score
from pipeline.datawriter import WINDOW_WORDS, _windows_of
from pipeline.meter import Meter, MeterError
from pipeline.models import (
    Body,
    FetchOutput,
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
# Stories under 40 words never get here (thin check, P5). Locked 10 Dec (docs/decisions.md).
WHY_MIN_WORDS = 60


def reply_name(story_id: str) -> str:
    """The recorded-reply (and dumped-request) name of a story's call: `summarise-<story id>`."""
    return f"summarise-{story_id}"


def words(text: str) -> int:
    """Whitespace-separated words in `text`, as the edition schema counts them."""
    return len(text.split())


def is_thin(body: Body) -> bool:
    """Whether the story is thin for summarise: `Body.text` under `WHY_MIN_WORDS` words."""
    return words(body.text) < WHY_MIN_WORDS


# --- request ------------------------------------------------------------------------------------


def story_line(story: Selected, body: Body) -> str:
    return (f'<story id="{escape(story.story_id, quote=True)}" topic="{escape(story.topic, quote=True)}" '
            f'update="{"true" if story.is_update else "false"}" thin="{"true" if is_thin(body) else "false"}" />')


def build_request(story: Selected, body: Body, previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                  schema: Mapping[str, object], *, model: str = llm.SUMMARISE_MODEL) -> dict[str, object]:
    """The request for one story (see the module docstring): `model`, `max_tokens`, `system` (the
    prompt, cached), `messages` (one user message), `output_config` (effort and JSON schema).
    `model` is for the summary eval (E1b); it defaults to the daily run's."""
    parts = [score.yesterday_block(previous), "Summarise this story.", story_line(story, body)]
    if story.is_update and story.new_fact is not None:
        # Model output derived from feed text: data, escaped like the source blocks.
        parts.append(f"<new_fact>{escape(story.new_fact)}</new_fact>")
    parts.append("\n".join(llm.source_block(s.name, s.text) for s in body.sources))
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        # The prompt is the stable prefix, marked for caching (TDD section 7).
        "system": [{"type": "text", "text": prompt.text, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [{"type": "text", "text": "\n\n".join(parts)}]}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": dict(schema)}},
    }


# --- reply --------------------------------------------------------------------------------------


class SummaryReplyError(Exception):
    """A summarise reply that can't be used: off the schema, or breaking a word limit."""


@dataclass(frozen=True)
class LengthProblem:
    """One field that broke its word-count rule: its name, its counted words and the allowed range."""

    field: str
    counted: int
    allowed: str  # "1 to 12", "50 to 70", "at most 45"

    def describe(self) -> str:
        return f"{self.field}: {self.counted} words, allowed {self.allowed} words"


class SummaryLengthError(SummaryReplyError):
    """A reply that parses and matches the schema but breaks one or more word-count rules. Carries
    every failing field (`problems`), so the retry's note can name them all, and the fields as they
    would be stored (`fields`: name to text, a nulled why left out), so the copy check still runs."""

    def __init__(self, problems: Sequence[LengthProblem], fields: Mapping[str, str] | None = None) -> None:
        self.problems = tuple(problems)
        self.fields = dict(fields or {})
        super().__init__("; ".join(p.describe() for p in self.problems))


def length_note(problems: Sequence[LengthProblem]) -> str:
    """The retry's short user note after a word-count failure: each failing field, its counted words
    and the allowed range. Field names, numbers and fixed words only: never reply or source text."""
    return ("Your reply broke a length rule. " + " ".join(p.describe() + "." for p in problems)
            + " Reply again in the same JSON format with every field within its limit.")


def copy_note(fields: Sequence[str]) -> str:
    """The retry's short user note after a verbatim copy: the fields that copied and fixed words
    only, never the copied words, source text or reply text."""
    return (f"Your reply copied a run of {WINDOW_WORDS} or more words verbatim from the source in: "
            f"{', '.join(fields)}. Paraphrase every field in your own words and reply again in the same "
            "JSON format.")


def with_note(request: Mapping[str, object], note: str) -> dict[str, object]:
    """`request` unchanged, plus one more user message holding `note` after its original messages."""
    messages = request["messages"]
    assert isinstance(messages, list)
    return {**request, "messages": [*messages, {"role": "user", "content": note}]}


def parse_reply(reply: Mapping[str, object], story_id: str, thin: bool, schema: Mapping[str, object]) -> Summary:
    """The story's Summary from a reply. Blank `why` is null; on a thin story `why` is null.
    Raises `llm.ReplyError` (refusal, max_tokens, no text, not JSON) or `SummaryReplyError`
    (schema or word limits)."""
    data = llm.reply_json(reply)
    try:
        jsonschema.Draft202012Validator(schema).validate(data)
    except jsonschema.ValidationError as e:
        # The path and the rule only: the message could quote the reply, which could quote the source.
        where = "/".join(str(p) for p in e.absolute_path) or "(top level)"
        raise SummaryReplyError(f"reply does not match the schema at {where} ({e.validator})") from e
    assert isinstance(data, dict)
    headline, summary, why = str(data["headline"]), str(data["summary"]), data["why"]
    if isinstance(why, str) and not why.strip():
        why = None
    had_why = why is not None
    if thin:
        why = None
    problems: list[LengthProblem] = []
    n = words(headline)
    if not 1 <= n <= HEADLINE_MAX_WORDS:
        problems.append(LengthProblem("headline", n, f"1 to {HEADLINE_MAX_WORDS}"))
    n = words(summary)
    if not SUMMARY_MIN_WORDS <= n <= SUMMARY_MAX_WORDS:
        problems.append(LengthProblem("summary", n, f"{SUMMARY_MIN_WORDS} to {SUMMARY_MAX_WORDS}"))
    if why is not None and (n := words(str(why))) > WHY_MAX_WORDS:
        problems.append(LengthProblem("why", n, f"at most {WHY_MAX_WORDS}"))
    if problems:
        stored = {"headline": headline, "summary": summary}
        if why is not None:
            stored["why"] = str(why)
        raise SummaryLengthError(problems, stored)
    if thin and had_why:
        log.warning("summarise: %s is thin (under %d words of source text); its why is dropped",
                    story_id, WHY_MIN_WORDS)
    elif not thin and why is None:
        log.warning("summarise: %s: the reply has no why; kept as null", story_id)
    return Summary(story_id=story_id, headline=headline, summary=summary,
                   why=None if why is None else str(why))


# --- verbatim-copy check ----------------------------------------------------------------------------

Window = tuple[str, ...]


def copy_windows(bodies: FullTextOutput, fetch_path: Path | None = None) -> frozenset[Window]:
    """The datawriter's page windows minus its RSS windows, for this run (module docstring,
    "Verbatim-copy check"). `fetch_path` is the run's `state/fetch.json`; a missing or unparseable
    file adds no RSS windows."""
    page: set[Window] = set()
    rss: set[Window] = set()
    for body in bodies.bodies:
        for source in body.sources:
            if source.from_rss:
                rss |= _windows_of(source.text)
            else:
                page |= _windows_of(source.text)
    if fetch_path is not None:
        try:
            fetched = FetchOutput.model_validate_json(fetch_path.read_bytes())
        except (OSError, ValueError):
            fetched = None
        if fetched is not None:
            for item in fetched.items:
                rss |= _windows_of(item.title)
                rss |= _windows_of(item.description)
    return frozenset(page - rss)


def copied_fields(fields: Mapping[str, str], windows: Set[Window]) -> list[str]:
    """The names of the fields (in `fields` order) holding a window in `windows`. Never the words."""
    if not windows:
        return []
    out = []
    for name, text in fields.items():
        tokens = text.split()
        if any(tuple(tokens[i:i + WINDOW_WORDS]) in windows for i in range(len(tokens) - WINDOW_WORDS + 1)):
            out.append(name)
    return out


def _stored_fields(summary: Summary) -> dict[str, str]:
    fields = {"headline": summary.headline, "summary": summary.summary}
    if summary.why is not None:
        fields["why"] = summary.why
    return fields


# --- number check -------------------------------------------------------------------------------

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
SCALES = {"thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "million": 10**6, "crore": 10**7, "crores": 10**7,
          "billion": 10**9, "trillion": 10**12}
NUMBER_WORDS = set(UNITS) | set(TENS) | set(SCALES) | {"hundred"}

# Western grouping first (1,500,000), then Indian (1,00,000), then plain digits; an optional decimal part.
_DIGITS = r"(?:\d{1,3}(?:,\d{3})+(?!,?\d)|\d{1,3}(?:,\d{2})*,\d{3}(?!,?\d)|\d+)(?:\.\d+)?(?!\d)"
_TOKEN = re.compile(rf"(?P<num>(?<![\d.]){_DIGITS})|(?P<word>[^\W\d_]+(?:-[^\W\d_]+)*)")


@dataclass(frozen=True)
class _Token:
    kind: str  # "num", "unit", "tens", "hundred", "scale", "and", "other"
    value: Decimal
    start: int
    end: int


def _tokens(text: str) -> Iterator[_Token]:
    for m in _TOKEN.finditer(text):
        if m.group("num"):
            yield _Token("num", Decimal(m.group("num").replace(",", "")), m.start(), m.end())
            continue
        word = m.group("word")
        parts = word.lower().split("-")
        if len(parts) > 1 and not all(p in NUMBER_WORDS for p in parts):
            yield _Token("other", Decimal(0), m.start(), m.end())  # "one-sided" is no number
            continue
        pos = m.start()
        for part in parts:
            end = pos + len(part)
            if part in UNITS:
                yield _Token("unit", Decimal(UNITS[part]), pos, end)
            elif part in TENS:
                yield _Token("tens", Decimal(TENS[part]), pos, end)
            elif part == "hundred":
                yield _Token("hundred", Decimal(100), pos, end)
            elif part in SCALES:
                yield _Token("scale", Decimal(SCALES[part]), pos, end)
            elif part == "and":
                yield _Token("and", Decimal(0), pos, end)
            else:
                yield _Token("other", Decimal(0), pos, end)
            pos = end + 1


def _adjacent(text: str, a: _Token, b: _Token) -> bool:
    gap = text[a.end:b.start]
    return gap == "-" or (gap != "" and not gap.strip())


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
    toks = list(_tokens(text))
    out: dict[Decimal, str] = {}
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.kind == "num":
            value, j = t.value, i + 1
            while j < len(toks) and toks[j].kind == "scale" and _adjacent(text, toks[j - 1], toks[j]):
                value *= toks[j].value
                j += 1
        elif t.kind in ("unit", "tens"):
            value, j = _words_value(text, toks, i)
        else:
            i += 1
            continue
        out.setdefault(value, text[t.start:toks[j - 1].end])
        i = j
    return out


def _words_value(text: str, toks: Sequence[_Token], i: int) -> tuple[Decimal, int]:
    """The value of the number-word phrase starting at toks[i], and the index after it."""
    total, current = Decimal(0), toks[i].value
    last = toks[i].kind
    j = i + 1
    while j < len(toks) and _adjacent(text, toks[j - 1], toks[j]):
        t = toks[j]
        if t.kind == "and" and last in ("hundred", "scale") and j + 1 < len(toks) \
                and toks[j + 1].kind in ("unit", "tens") and _adjacent(text, t, toks[j + 1]):
            j += 1
            continue
        if t.kind == "unit" and (last == "tens" and 1 <= t.value <= 9 or last in ("hundred", "scale", "and")):
            current += t.value
        elif t.kind == "tens" and last in ("hundred", "scale", "and"):
            current += t.value
        elif t.kind == "hundred" and last in ("unit", "tens"):
            current *= 100
        elif t.kind == "scale" and last in ("unit", "tens", "hundred"):
            total += current * t.value
            current = Decimal(0)
        elif t.kind == "scale" and last == "scale":
            total *= t.value
        else:
            break
        last = t.kind
        j += 1
    return total + current, j


def unsupported_numbers(summary: Summary, source_text: str) -> list[str]:
    """The numbers in the summary's headline, summary and why (as written, first spelling, in
    order of appearance, once each) whose value `numbers` doesn't find in `source_text`. Empty
    when every number is supported. 1.5 crore and 15 million are the same value, so either
    supports the other."""
    supported = set(numbers(source_text))
    seen: set[Decimal] = set()
    out: list[str] = []
    for text in (summary.headline, summary.summary, summary.why or ""):
        for value, spelling in numbers(text).items():
            if value not in supported and value not in seen:
                out.append(spelling)
            seen.add(value)
    return out


# --- the stage ----------------------------------------------------------------------------------


def _append(ctx: RunContext, name: str, row: Mapping[str, object]) -> None:
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    with (ctx.out_dir / name).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _drop(ctx: RunContext, story: Selected, reason: str) -> None:
    _append(ctx, "log.jsonl", {"stage": "summarise", "id": story.story_id, "topic": story.topic,
                               "score": story.score, "kept": False, "decision": "summary_failed",
                               "reason": reason})


def _read_done(ctx: RunContext, wanted: set[str]) -> dict[str, Summary]:
    """Lines already in summary.jsonl for this run's kept stories (the resume state), first per id."""
    path = ctx.out_dir / "summary.jsonl"
    done: dict[str, Summary] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = Summary.model_validate_json(line)
            if s.story_id in wanted:
                done.setdefault(s.story_id, s)
    return done


def summarise_story(ctx: RunContext, meter: Meter, story: Selected, body: Body,
                    previous: Sequence[tuple[str, str]], prompt: llm.Prompt,
                    schema: Mapping[str, object], *, model: str = llm.SUMMARISE_MODEL,
                    prompt_version: str = PROMPT_VERSION,
                    windows: Set[Window] | None = None) -> Summary | None:
    """One story: a call and at most one retry. Appends the Summary to summary.jsonl and logs the
    number check, or appends one `summary_failed` line to log.jsonl and returns None. `model` and
    `prompt_version` default to the daily run's; the summary eval (E1b) passes its own. `windows`
    (`copy_windows`) turns on the verbatim-copy check; `run` always passes them."""
    name = reply_name(story.story_id)
    thin = is_thin(body)
    request = build_request(story, body, previous, prompt, schema, model=model)
    send: Mapping[str, object] = request
    why = ""
    for attempt in (1, 2):
        try:
            reply = meter.call(stage="summarise", prompt_version=prompt_version, reply_name=name, request=send)
            got = parse_reply(reply, story.story_id, thin, schema)
        except (MeterError, FileNotFoundError):
            raise  # the cost cap, a refused request or a missing recording stops the run
        except SummaryLengthError as e:
            copied = copied_fields(e.fields, windows or frozenset())
            why = f"{type(e).__name__}: {e}"
            notes = [length_note(e.problems)]
            if copied:
                why = f"verbatim copy in {', '.join(copied)}; {why}"
                notes.append(copy_note(copied))
            log.warning("summarise: %s attempt %d failed (%s)%s", name, attempt, why,
                        "; retrying once with a note" if attempt == 1 else "; story dropped")
            send = with_note(request, " ".join(notes))
            continue
        except Exception as e:
            send = request
            why = f"{type(e).__name__}: {e}"
            log.warning("summarise: %s attempt %d failed (%s)%s", name, attempt, why,
                        "; retrying once" if attempt == 1 else "; story dropped")
            continue
        copied = copied_fields(_stored_fields(got), windows or frozenset())
        if copied:
            # Names the fields only: the copied words are article text and logs are public.
            why = f"verbatim copy in {', '.join(copied)}"
            log.warning("summarise: %s attempt %d failed (%s)%s", name, attempt, why,
                        "; retrying once with a copy note" if attempt == 1 else "; story dropped")
            send = with_note(request, copy_note(copied))
            continue
        _append(ctx, "summary.jsonl", got.model_dump(mode="json"))
        missing = unsupported_numbers(got, body.text)
        if missing:
            # Logging only for the first week (TDD section 7); names the summary's numbers, never source text.
            log.warning("summarise: %s: numbers not found in its source text: %s", story.story_id, missing)
        return got
    _drop(ctx, story, f"summarise call {name} failed twice: {why}")
    return None


def run(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput, thin: ThinOutput,
        meter: Meter | None = None, *, model: str = llm.SUMMARISE_MODEL,
        prompt_version: str = PROMPT_VERSION, copy_check: bool = True) -> SummariseOutput:
    """Summarise every kept story (see the module docstring). `model` and `prompt_version` (the
    file `pipeline/prompts/<prompt_version>.md`) default to the daily run's; the summary eval (E1b)
    passes its own, and the evals pass `copy_check=False` (module docstring, "Verbatim-copy check")."""
    stories = {s.story_id: s for s in selected.stories}
    by_id = {b.story_id: b for b in bodies.bodies}
    kept = [sid for sid in thin.kept if sid in stories]
    if len(kept) != len(thin.kept):
        log.warning("summarise: %d kept ids are not selected stories; ignored", len(thin.kept) - len(kept))
    done = _read_done(ctx, set(kept))
    if done:
        log.info("summarise: reusing %d summaries from summary.jsonl", len(done))
    plan: list[tuple[Selected, Body]] = []
    for sid in kept:
        if sid in done:
            continue
        if sid not in by_id:
            log.warning("summarise: %s has no source text; dropped", sid)
            _drop(ctx, stories[sid], "no source text")
            continue
        plan.append((stories[sid], by_id[sid]))
    if plan:
        meter = meter or llm.make_meter(ctx)
        prompt = llm.load_prompt(prompt_version)
        schema = llm.load_schema(REPLY_SCHEMA)
        previous = score.yesterday(ctx)
        windows = copy_windows(bodies, ctx.out_dir / "state" / "fetch.json") if copy_check else None
        for story, body in plan:  # one at a time: at most 1 call in flight
            got = summarise_story(ctx, meter, story, body, previous, prompt, schema, model=model,
                                  prompt_version=prompt_version, windows=windows)
            if got is not None:
                done[story.story_id] = got
    out = SummariseOutput(summaries=[done[sid] for sid in kept if sid in done])
    log.info("summarise: %d of %d kept stories summarised", len(out.summaries), len(kept))
    return out
