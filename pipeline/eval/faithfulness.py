"""The summary faithfulness eval: code check plus the Opus 5.5 judge (issue E1b; TDD section 12).

Step-0 contract: every function raises NotImplementedError until E1b's step 3. The full contract
(CLI, inputs, the code check's rules, the judge, metering, result file, bars, exit codes, tests)
is pipeline/README.md, "Summary faithfulness eval (E1b)"; this docstring is its summary.

Flow (`run`)
------------
1. Rows: `split.halves(...)` for `--split` (default `heldout`), in label-id order; `--limit`
   keeps the first `n` usable ones.
2. Source text (`fetch_texts`): each label's page fetched once, with `pages.fetch_blurbs`' rules
   and code (host, robots.txt, one GET, statuses, `redirected`, `MAX_PAGES`); text
   `fulltext.extract_text`. Missing: any `pages.py` reason, `paywalled`, or `thin_source` (under
   `fulltext.THIN_WORDS` words). Offline (`--replies`) pages only from `--pages`. Cached only in
   `<artifacts>/texts.jsonl` (`{"id", "status", "reason", "text"}`); never under `--out`, in the
   result, or in a log line or message.
3. Summaries: `story_for(row, text)` gives the `Selected` and `Body`; production
   `summarise.summarise_story` with `ctx.out_dir` = `<out>` and the model and prompt under test
   (new keyword arguments, defaults unchanged). A summary that fails twice is missing,
   `summary_failed`.
4. `code_check` on every summary (one `checks.jsonl` line each, recomputed on restart).
5. `judge.judge_summary` on every summary (one `judge.jsonl` line each, reused on restart).
6. `bars.check_summaries`, `build_result`, `write_result`; the exit code.

One `Meter` (`out_dir` = `<out>`): stage `summarise` for summaries, stage `judge` for the judge;
the $1 run cap covers the whole eval, the month cap is `<out>/../../` plus `--month-costs`.

Code check (`code_check`, pure)
-------------------------------
- `unsupported_numbers`: `pipeline.summarise.unsupported_numbers(summary, body.text)`, unchanged.
  Barred (`unsupported_numbers_max`).
- Capitalised words (first letter upper case; letters with internal `'`, `’` or `-`; a trailing
  `'s`/`’s` removed) in headline, summary and why that don't appear, case-insensitively as a whole
  word, among the source's words: months (`January`..`December`, `Jan`..`Dec`, `Sept`) and
  weekdays go to `unsupported_dates`, the rest to `unsupported_names`. Flagged, not barred.
  Distinct per summary by lower-cased form, as written, in order of first appearance.

Exit codes
----------
`EXIT_PASS` 0 every summaries bar passes; `EXIT_BAR_FAILED` 8 result written, a bar fails;
`EXIT_COST_CAP` 2 cost cap, no result; `EXIT_BAD_INPUT` 3 bad input, nothing requested; `EXIT_ERROR`
1 anything else (a missing recorded reply included). One stdout line: `pass <path>`,
`fail <path>: <bar keys>` or `error: ...`.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pipeline.eval.judge import JudgeCounts
from pipeline.eval.scoring import (
    EXIT_BAD_INPUT,
    EXIT_BAR_FAILED,
    EXIT_COST_CAP,
    EXIT_ERROR,
    EXIT_PASS,
    EvalError,
    SplitName,
)
from pipeline.eval.split import LabelRow
from pipeline.models import Body, Selected, Summary

__all__ = [
    "EXIT_BAD_INPUT", "EXIT_BAR_FAILED", "EXIT_COST_CAP", "EXIT_ERROR", "EXIT_PASS", "EvalError",
    "CodeCheck", "PageText", "SummariesConfig", "SummariesMetrics", "build_result", "code_check",
    "config_from", "fetch_texts", "result_path", "run", "story_for", "write_result",
]

RESULT_VERSION = 1
TEXTS_FILE = "texts.jsonl"
"""The page-text cache, under `--artifacts` only (never committed or uploaded)."""

MONTHS: frozenset[str] = frozenset(
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec".split())
WEEKDAYS: frozenset[str] = frozenset("monday tuesday wednesday thursday friday saturday sunday".split())


@dataclass(frozen=True)
class SummariesConfig:
    """The `summaries` CLI arguments, resolved (pipeline/eval/__main__.py)."""

    now: datetime
    out_dir: Path
    split: SplitName
    model: str
    prompt_version: str
    judge_prompt_version: str
    labels_path: Path
    manifest_path: Path
    bars_path: Path
    results_dir: Path
    artifacts_dir: Path
    sources_file: Path
    limit: int | None = None
    replies_dir: Path | None = None
    pages_dir: Path | None = None
    dump_dir: Path | None = None
    month_cost_dirs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class PageText:
    """One `texts.jsonl` line: a label's page text, or why it is missing."""

    id: str
    status: str  # "ok" or "missing"
    reason: str | None
    text: str | None


@dataclass(frozen=True)
class CodeCheck:
    """One `checks.jsonl` line: the summary's words the source doesn't support."""

    story_id: str
    unsupported_numbers: tuple[str, ...]
    unsupported_names: tuple[str, ...]
    unsupported_dates: tuple[str, ...]


@dataclass(frozen=True)
class SummariesMetrics:
    """Exact counts behind every `summaries` bar (pipeline/README.md, "Result file")."""

    summarised: int
    unsupported_numbers: int
    summaries_with_unsupported_numbers: int
    unsupported_names: int
    unsupported_dates: int
    judge: JudgeCounts


def config_from(args: argparse.Namespace) -> SummariesConfig:
    """The parsed `summaries` arguments; `EvalError` on a bad `--now` or `--limit`."""
    raise NotImplementedError("E1b step 3")


def fetch_texts(rows: Sequence[LabelRow], config: SummariesConfig) -> dict[str, PageText]:
    """Each row's page text by label id, fetched or read from the cache (see the module docstring)."""
    raise NotImplementedError("E1b step 3")


def story_for(row: LabelRow, text: str) -> tuple[Selected, Body]:
    """The `Selected` and `Body` that production summarise is given for one label."""
    raise NotImplementedError("E1b step 3")


def code_check(summary: Summary, body: Body) -> CodeCheck:
    """The code fact-check of one summary against its source text (see the module docstring)."""
    raise NotImplementedError("E1b step 3")


def build_result(config: SummariesConfig, metrics: SummariesMetrics, bars: Sequence[object],
                 extra: Mapping[str, object]) -> dict[str, object]:
    """The result file's content (pipeline/README.md, "Result file"): ids, counts, hashes only."""
    raise NotImplementedError("E1b step 3")


def result_path(config: SummariesConfig) -> Path:
    """`<results>/summaries-<split>-<model>-<prompt>-<YYYYMMDDTHHMMZ of --now>.json`."""
    raise NotImplementedError("E1b step 3")


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """Write the result; refuses to overwrite an existing file."""
    raise NotImplementedError("E1b step 3")


def run(config: SummariesConfig) -> int:
    """The whole eval; returns the exit code and prints one line (see the module docstring)."""
    raise NotImplementedError("E1b step 3")
