"""Model pick and measured cost (issue E4; TDD sections 7 and 12; PRD criteria 22 and 23).

Step-0 contract: every function here raises `NotImplementedError` until E4's step 3. The full
contract (flow, fallback rule, caps, result file, import, cost report, exit codes, tests) is
pipeline/README.md, "Model pick (E4)"; this docstring is its summary.

`pick` (dev-run only, target `e4`; one owner dispatch)
------------------------------------------------------
1. Pre-flight, before any page is fetched or any model is called (any failure is exit 3, nothing
   requested): every model in `CANDIDATES` has a price; the excluded-ids file exists
   (`scoring.load_excluded_ids` is not None); the judge is calibrated
   (`faithfulness.judge_calibrated`, E3's committed, passing result for exactly this judge); no
   result file the run would write already exists; `--steps` names only `STEPS`.
2. For each step in `STEPS` order (`score`, then `summaries`), for each model in `CANDIDATES`
   order (cheapest first): run that step's existing eval in-process on the held-out split
   (`scoring.run` / `faithfulness.run`) into `<out>/<step>-<model>/`, with its own `cost.jsonl`
   and so its own run cap (`RUN_CAP_USD[step]`); results go to `--results`.
   - exit 0 (every bar passes): that model is the step's pick; the next model is not run.
   - exit 8 with only `fallback_ok` failures (model-dependent quality bars that `fail`): run the
     next model. With any other failing bar (`not_measurable`, or `judged_summaries` short
     because pages are missing), or no next model: the step has no pick; go on to the next step.
   - exit 2, 3 or 1: stop the whole pick at once (no further request), write the pick file with
     what has run, return that exit code.
3. Write `eval/results/pick-<YYYYMMDDTHHMMZ>.json` (`PickResult`): ids, counts, hashes and
   numbers only.

Exit codes: 0 every step has a pick; 8 pick file written, a step has no pick (the thread stops;
the next step is his card); 2 a sub-eval hit its cost cap; 3 bad input, nothing requested; 1
anything else. One stdout line: `pick <path> score=<model|none> summaries=<model|none>` or
`error: ...`.

`pick-import` (agent's session) and `cost-report` (agent's session, pure)
-------------------------------------------------------------------------
`pick-import` checks the unzipped `dev-run-<n>` artifact he attaches and copies its result files
byte for byte into `eval/results/`. `cost-report` writes `docs/cost.md` from the committed pick
file, its sub-results' cost and the committed real recording (`RECORDING`).
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "CANDIDATES", "RECORDING", "ROOM_USD", "RUN_CAP_USD", "STEPS", "WORST_CASE_STORIES",
    "MeasuredStage", "PickResult", "StepRun", "cost_report", "fallback_ok", "measured", "pick_path",
    "project_daily", "run_cost_report", "run_import", "run_pick",
]

CANDIDATES: tuple[str, ...] = ("claude-haiku-5-5", "claude-sonnet-5-5")
"""Cheapest first (config/prices.toml): a later model runs only when the earlier one fails."""

STEPS: tuple[str, ...] = ("score", "summaries")
"""The steps picked per model. Cluster stays Haiku 5.5 (TDD section 15 Locked line, all model steps; not in E4)."""

RUN_CAP_USD: Mapping[str, float] = {"score": 1.00, "summaries": 6.00}
"""Each sub-eval's run cap. `score` keeps the $1 cap. `summaries` $6.00 inside `pick` only is a
PROPOSAL for his card (G5; no agent raises a cap): about $3.1 (Haiku) to $4.4 (Sonnet) [guess]
plus the meter's last reservation (about $0.17 for an Opus judge call). Plain `summaries` keeps $1."""

ROOM_USD = 0.35
"""'Under $1 with room' (issue E4): the projected worst-case day (`WORST_CASE_STORIES` summaries)
is at most this, so 31 such days ($10.85) leave about $4 of the $15 month cap for reruns and dev
runs. PROPOSAL for his card."""

WORST_CASE_STORIES = 20
"""A day's most summaries: the selection cap (PRD section 5.2)."""

RECORDING = Path("pipeline/tests/fixtures/recorded/real/2026-12-11")
"""The committed real recording (R1) whose replies' usage is the measured daily run."""


@dataclass(frozen=True)
class StepRun:
    """One sub-eval inside a pick: a step on one model."""

    step: str  # "score" or "summaries"
    model: str
    exit_code: int
    result: str | None  # the result file's name in --results, None when none was written
    result_sha256: str | None
    passed: bool
    failing: tuple[str, ...]  # bar keys that did not pass
    cost_usd: float


@dataclass(frozen=True)
class MeasuredStage:
    """Real usage of one stage on one model, summed from `cost.jsonl` rows or recorded replies."""

    stage: str  # "cluster", "score", "summarise" or "judge"
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    usd: float

    @property
    def usd_per_call(self) -> float:
        raise NotImplementedError("E4 step 3")


@dataclass(frozen=True)
class PickResult:
    """The pick file (pipeline/README.md, "Model pick (E4)", "The pick file")."""

    now: str
    git_sha: str
    judge_calibrated: bool
    runs: tuple[StepRun, ...]
    chosen: Mapping[str, str | None]  # step -> model, None when no candidate passed
    measured: tuple[MeasuredStage, ...]
    cost_usd: float


def fallback_ok(step: str, failing: Sequence[tuple[str, str]]) -> bool:
    """True when a failed result's bars (`(key, status)` pairs of the step's own section that did
    not pass) are all quality bars with status `fail`, so a stronger model could pass them.
    `not_measurable` anywhere, or `judged_summaries` failing, is False: another model can't fix
    missing pages or a missing excluded-ids file."""
    raise NotImplementedError("E4 step 3")


def pick_path(results_dir: Path, now: object) -> Path:
    """`<results>/pick-<YYYYMMDDTHHMMZ>.json`, from `--now`'s UTC minute."""
    raise NotImplementedError("E4 step 3")


def measured(cost_rows_dir: Path) -> tuple[MeasuredStage, ...]:
    """Every `cost.jsonl` under `cost_rows_dir`, summed per (stage, model)."""
    raise NotImplementedError("E4 step 3")


def project_daily(recording: Path, chosen: Mapping[str, str | None],
                  stages: Sequence[MeasuredStage], stories: int) -> Mapping[str, float]:
    """Projected cost of one daily run with `stories` summaries: cluster and the score call count
    from the recording; per-call cost of the chosen model from the eval's measured rows (the
    recording's own rows when the chosen model is the recording's). Keys `cluster`, `score`,
    `summarise`, `total`."""
    raise NotImplementedError("E4 step 3")


def cost_report(pick: PickResult, recording: Path) -> str:
    """The text of docs/cost.md (pipeline/README.md, "docs/cost.md"). Pure."""
    raise NotImplementedError("E4 step 3")


def run_pick(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval pick`; returns the exit code."""
    raise NotImplementedError("E4 step 3")


def run_import(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval pick-import`; returns the exit code."""
    raise NotImplementedError("E4 step 3")


def run_cost_report(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval cost-report`; returns the exit code."""
    raise NotImplementedError("E4 step 3")
