"""Judge calibration: his 20 grades against the Opus 5.5 judge's (issue E3; TDD section 12).

Step-0 contract: every function here raises `NotImplementedError` until step 3. The full contract
(flow, bundle, desk, import, agreement rule, result file, exit codes, cost, the dev-run.yml change,
tests) is pipeline/README.md, "Judge calibration (E3)"; this docstring is its summary.

Commands (pipeline/eval/__main__.py)
------------------------------------
- `calibration-bundle` (`run_bundle`; dev-run only, target `calibration`): the dev half's rows on
  `HOSTS`, in label-id order; for each usable one, production `summarise.run` (`llm.MODEL`,
  `summarise.PROMPT_VERSION`), the article-text guard (any `datawriter.WINDOW_WORDS`-word window of
  the source in the summary drops the item, before the judge call), then `judge.judge_summary`;
  stops at `BUNDLE_COUNT` judged items. Writes `manifest.json`, `summaries.jsonl` and the stripped
  `verdicts.jsonl` (no `claim`) to `--bundle`; never source text. Meter run cap `RUN_CAP_USD`.
- `calibration-desk` (`run_desk`; agent's session): `load_bundle(..., need_verdicts=False)` (never
  opens `verdicts.jsonl`), re-fetches each item's page through `faithfulness.fetch_texts`, keeps an
  item only if `sha256(text) == text_sha256`, writes the seed (first `calibration_grades` kept items,
  `c01`..`c20`, with source text) only under `artifacts/` or outside the checkout. No seed key names
  a grade, verdict, issue, model or prompt.
- `calibration-import` (`run_import`): `load_bundle(..., need_verdicts=True)`, the seed and his
  answers checked; writes `GRADES_PATH` (his grades: ids, hash, two grades) and copies
  `verdicts.jsonl` byte for byte to `verdicts_path(...)`. Both new-only.
- `calibrate` (`run_calibrate`; pure): `agrees` per graded summary (both grades equal, on the full
  pass/minor/fail scale), `compute_metrics`, `bars.check_judge`, the result file
  `eval/results/calibration-<judge prompt>-<YYYYMMDDTHHMMZ>.json`.

Exit codes
----------
As E1a/E1b (`scoring.EXIT_*`): 0 pass / complete; 8 result or bundle written but a bar fails or the
set is short (the thread stops and reports; next is his card); 2 cost cap (bundle only); 3 bad
input, nothing requested or written; 1 anything else. One stdout line per command.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pipeline import meter
from pipeline.eval.bars import BarResult
from pipeline.eval.judge import Field, Grade, Item, Severity
from pipeline.eval.split import LabelRow

__all__ = [
    "BUNDLE_COUNT", "GRADES_PATH", "HOSTS", "RUN_CAP_USD", "VERDICTS_DIR", "Bundle", "BundleItem",
    "CalibrationMetrics", "DeskItem", "OwnerGrade", "StrippedVerdict", "agrees", "build_result",
    "calibrated", "compute_metrics", "load_bundle", "pick_rows", "result_path", "run_bundle",
    "run_calibrate", "run_desk", "run_import", "summary_sha256", "verdicts_path", "write_result",
]

HOSTS: tuple[str, ...] = ("www.thehindu.com", "www.livemint.com")
"""Article hosts the agent's session can fetch again for the desk (BBC and Ars pages it can't).
`--hosts` overrides it (tests use synthetic `.test` hosts)."""

BUNDLE_COUNT = 22
"""[choice] The desk's 20 (`judge.calibration_grades` in bars.yaml) plus 2 spares."""

RUN_CAP_USD: float = meter.RUN_CAP_USD
"""The meter's run cap for `calibration-bundle` only. About $1.12 [guess] is needed, over the $1
cap; raising it is his decision (G5; recommended $1.50). Until he decides it stays the $1 cap."""

GRADES_PATH = Path("config/testset/calibration_grades.jsonl")
"""His grades: protected (G4), changed only under his approved-by-owner label."""

VERDICTS_DIR = Path("pipeline/eval/calibration")
"""The judge's stripped verdicts, `verdicts-<judge prompt>.jsonl` (not protected; tied to the run's
printed SHA-256)."""

BUNDLE_FILES: tuple[str, ...] = ("manifest.json", "summaries.jsonl", "verdicts.jsonl")
RESULT_VERSION = 1
BUNDLE_VERSION = 1
SEED_VERSION = 1
RULE = "both_items_equal"

ResultKind = Literal["calibration"]


@dataclass(frozen=True)
class BundleItem:
    """One `manifest.json` item."""

    label_id: str
    story_id: str
    text_sha256: str
    text_words: int
    summary_sha256: str


@dataclass(frozen=True)
class StrippedIssue:
    item: Item
    kind: str
    severity: Severity
    field: Field


@dataclass(frozen=True)
class StrippedVerdict:
    """One `verdicts.jsonl` line: the judge's grades and issue labels, never a claim."""

    story_id: str
    summary_sha256: str
    judge_model: str
    judge_prompt_version: str
    judge_prompt_sha256: str
    judge_effort: str
    groundedness: Grade
    faithfulness: Grade
    issues: tuple[StrippedIssue, ...]


@dataclass(frozen=True)
class BundleSummary:
    """One `summaries.jsonl` line (model output)."""

    story_id: str
    headline: str
    summary: str
    why: str | None


@dataclass(frozen=True)
class Bundle:
    """A checked bundle. `verdicts` is None when loaded with `need_verdicts=False` (the desk)."""

    manifest: Mapping[str, object]
    manifest_sha256: str
    items: tuple[BundleItem, ...]
    summaries: Mapping[str, BundleSummary]
    verdicts: Mapping[str, StrippedVerdict] | None


@dataclass(frozen=True)
class DeskItem:
    """One seed item (`c01`..`c20`): everything the desk shows, and nothing about the judge."""

    item: str
    label_id: str
    story_id: str
    summary_sha256: str
    source_name: str
    source_url: str
    title: str
    source_text: str
    headline: str
    summary: str
    why: str | None


@dataclass(frozen=True)
class OwnerGrade:
    """One `calibration_grades.jsonl` line: his two grades for one summary."""

    story_id: str
    label_id: str
    summary_sha256: str
    groundedness: Grade
    faithfulness: Grade


@dataclass(frozen=True)
class CalibrationMetrics:
    """Exact counts behind the `judge` bars and the information-only tables."""

    graded: int
    agreed: int
    verdicts: int
    per_item_agreed: Mapping[Item, int]
    tables: Mapping[Item, Mapping[Grade, Mapping[Grade, int]]]  # his grade -> judge's grade -> n
    owner_grades: Mapping[Item, Mapping[Grade, int]]
    judge_grades: Mapping[Item, Mapping[Grade, int]]
    lenient_agreed: int
    disagreements: tuple[tuple[str, tuple[Item, ...]], ...]  # (story id, items that differ)


def pick_rows(dev_rows: Sequence[LabelRow], heldout_ids: frozenset[str],
              hosts: Sequence[str]) -> tuple[LabelRow, ...]:
    """The candidate rows: dev rows (never one in `heldout_ids`) whose URL host is in `hosts`,
    in label-id order."""
    raise NotImplementedError("E3 step 3")


def summary_sha256(headline: str, summary: str, why: str | None) -> str:
    """SHA-256 of `json.dumps({"headline", "summary", "why"}, sort_keys=True,
    separators=(",", ":"), ensure_ascii=False)` in UTF-8."""
    raise NotImplementedError("E3 step 3")


def load_bundle(path: Path, *, need_verdicts: bool, labels_path: Path, manifest_path: Path) -> Bundle:
    """Check an unzipped bundle by the rules in pipeline/README.md ("calibration-desk" step 1, and
    "calibration-import"); `scoring.EvalError` naming the file and rule, never quoting a summary.
    With `need_verdicts=False`, `verdicts.jsonl` is never opened."""
    raise NotImplementedError("E3 step 3")


def agrees(owner: OwnerGrade, verdict: StrippedVerdict) -> bool:
    """True when both grades are equal: groundedness == groundedness and faithfulness ==
    faithfulness, on the full pass/minor/fail scale."""
    raise NotImplementedError("E3 step 3")


def compute_metrics(grades: Sequence[OwnerGrade], verdicts: Mapping[str, StrippedVerdict]) -> CalibrationMetrics:
    """Agreement over the graded summaries only (a verdict with no grade is ignored)."""
    raise NotImplementedError("E3 step 3")


def calibrated(results_dir: Path, *, model: str, prompt_version: str, prompt_sha256: str, effort: str) -> bool:
    """True when `results_dir` holds a `kind: calibration` result with `pass: true` for exactly this
    judge (model, rubric version, rubric SHA-256, effort). Read by `faithfulness.build_result`."""
    raise NotImplementedError("E3 step 3")


def verdicts_path(judge_prompt_version: str) -> Path:
    """`VERDICTS_DIR / f"verdicts-{judge_prompt_version}.jsonl"`."""
    raise NotImplementedError("E3 step 3")


def result_path(results_dir: Path, judge_prompt_version: str, now_utc_minute: str) -> Path:
    """`<results>/calibration-<judge prompt>-<YYYYMMDDTHHMMZ>.json`."""
    raise NotImplementedError("E3 step 3")


def build_result(metrics: CalibrationMetrics, bars: Sequence[BarResult],
                 extra: Mapping[str, object]) -> dict[str, object]:
    """The result dict (pipeline/README.md, "Result file"): ids, grades, counts, hashes only."""
    raise NotImplementedError("E3 step 3")


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """UTF-8, sorted keys, 2-space indent; never overwrites (`scoring.EvalError`)."""
    raise NotImplementedError("E3 step 3")


def run_bundle(args: argparse.Namespace) -> int:
    """`calibration-bundle`; returns the exit code and prints one line."""
    raise NotImplementedError("E3 step 3")


def run_desk(args: argparse.Namespace) -> int:
    """`calibration-desk`; returns the exit code and prints one line."""
    raise NotImplementedError("E3 step 3")


def run_import(args: argparse.Namespace) -> int:
    """`calibration-import`; returns the exit code and prints one line."""
    raise NotImplementedError("E3 step 3")


def run_calibrate(args: argparse.Namespace) -> int:
    """`calibrate`; returns the exit code and prints one line."""
    raise NotImplementedError("E3 step 3")
