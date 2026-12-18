"""E4 red tests: summary length retry feedback (Kirushanth's card, 17 Dec, "Tune on the dev half, then
rerun": "fix summary lengths").

Written from the card and the contract (pipeline/README.md, "Summary length retry note (E4)"; the
summarise stage's docstrings) only; never from an implementation.

Contract:
- When attempt 1's reply parses but breaks a word-count rule (headline over `HEADLINE_MAX_WORDS`,
  summary outside `SUMMARY_MIN_WORDS`..`SUMMARY_MAX_WORDS`, why over `WHY_MAX_WORDS` on a story that
  isn't thin), the retry (same reply name) repeats the original request unchanged and appends exactly
  one user message: a short note (at most `NOTE_MAX_WORDS` words here) naming each field that broke
  its rule, its counted words and the allowed range. The note holds no source text and no `<source>`
  block. The limits are unchanged (12 / 50 to 70 / 45).
- Every other failure (refusal, max_tokens, no text, not JSON, off the schema, an API error) retries
  with the original request, byte for byte, as today.
- Retry once, then drop with a `summary_failed` line, as today.

Uses the offline fake transport of test_summarise.py. Fixtures are synthetic words; no socket opens.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from pipeline import summarise
from pipeline.tests.test_summarise import (
    BAD_STEPS,
    MARK,
    SRC_VOCAB,
    VOCAB,
    A,
    FakeTransport,
    body,
    ctx,
    failed_lines,
    inputs,
    meter,
    reply,
    reply_data,
    story,
    words,
)

NOTE_MAX_WORDS = 60
LENGTH_KINDS = ("headline-13", "summary-49", "summary-71", "why-46")
OTHER_KINDS = sorted(set(BAD_STEPS) - set(LENGTH_KINDS))


def text_of(message: Mapping[str, Any]) -> str:
    content = message["content"]
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")


def two_calls(tmp_path: Path, first: Any, second: Any | None = None) -> tuple[FakeTransport, Any]:
    t = FakeTransport({f"summarise-{A}": [first, second if second is not None else reply()]})
    c = ctx(tmp_path)
    summarise.run(c, *inputs([story(A)], [body(A)]), meter=meter(c, t))
    assert [n for n, _ in t.sent] == [f"summarise-{A}"] * 2
    return t, c


def note_of(t: FakeTransport) -> str:
    first, retry = t.sent[0][1], t.sent[1][1]
    assert {k: v for k, v in retry.items() if k != "messages"} == {k: v for k, v in first.items() if k != "messages"}, \
        "the retry repeats the original request (model, system, max_tokens, output_config)"
    orig, again = first["messages"], retry["messages"]
    assert isinstance(orig, list) and isinstance(again, list)
    assert again[:len(orig)] == orig, "the original messages are repeated unchanged"
    assert len(again) == len(orig) + 1, "exactly one note is added"
    assert again[-1]["role"] == "user"
    return text_of(again[-1])


def has_number(text: str, n: int) -> bool:
    return re.search(rf"(?<![\d.]){n}(?![\d.])", text) is not None


def test_limits_stay_12_50_70_45() -> None:
    assert (summarise.HEADLINE_MAX_WORDS, summarise.SUMMARY_MIN_WORDS, summarise.SUMMARY_MAX_WORDS,
            summarise.WHY_MAX_WORDS) == (12, 50, 70, 45)


@pytest.mark.parametrize(("data", "field", "counted", "bounds"), [
    (reply_data(headline=words(13)), "headline", 13, (12,)),
    (reply_data(summary_text=words(49)), "summary", 49, (50, 70)),
    (reply_data(summary_text=words(71)), "summary", 71, (50, 70)),
    (reply_data(why=words(46)), "why", 46, (45,)),
], ids=["headline-13", "summary-49", "summary-71", "why-46"])
def test_length_retry_note_names_the_field_its_count_and_the_allowed_range(
        tmp_path: Path, data: dict[str, Any], field: str, counted: int, bounds: tuple[int, ...]) -> None:
    t, c = two_calls(tmp_path, reply(data))
    note = note_of(t)
    assert re.search(rf"\b{field}\b", note), f"the note names the field {field}"
    assert has_number(note, counted), f"the note gives the counted words ({counted})"
    for b in bounds:
        assert has_number(note, b), f"the note gives the allowed range ({bounds})"
    assert failed_lines(c) == [], "the retry's good reply is used"


@pytest.mark.parametrize("kind", LENGTH_KINDS)
def test_length_retry_note_is_short_and_holds_no_source_or_summary_text(tmp_path: Path, kind: str) -> None:
    t, _c = two_calls(tmp_path, BAD_STEPS[kind])
    note = note_of(t)
    assert 0 < len(note.split()) <= NOTE_MAX_WORDS
    assert MARK not in note
    assert not any(re.search(rf"\b{w}\b", note) for w in SRC_VOCAB), "source words in the note"
    assert "<source" not in note
    assert not any(re.search(rf"\b{w}\b", note) for w in VOCAB), "the failed reply's text in the note"


def test_length_retry_note_names_every_field_that_broke_its_rule(tmp_path: Path) -> None:
    t, _c = two_calls(tmp_path, reply(reply_data(headline=words(14), summary_text=words(72))))
    note = note_of(t)
    for field, counted in (("headline", 14), ("summary", 72)):
        assert re.search(rf"\b{field}\b", note), field
        assert has_number(note, counted), counted
    assert not has_number(note, 20), "why (20 words) kept its rule, so its count is not in the note"


def test_length_retry_failing_again_drops_the_story_as_today(tmp_path: Path) -> None:
    bad = reply(reply_data(summary_text=words(49)))
    t, c = two_calls(tmp_path, bad, bad)
    note_of(t)
    (line,) = failed_lines(c)
    assert line["reason"].startswith(f"summarise call summarise-{A} failed twice: ")
    assert MARK not in line["reason"]


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_other_failures_retry_with_the_original_request_unchanged(tmp_path: Path, kind: str) -> None:
    t, _c = two_calls(tmp_path, BAD_STEPS[kind])
    assert t.sent[1][1] == t.sent[0][1]
