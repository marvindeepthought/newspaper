"""Model pick and measured cost (issue E4; TDD sections 7 and 12; PRD criteria 22 and 23).

The full contract (flow, fallback rule, caps, result file, import, cost report, exit codes, tests)
is pipeline/README.md, "Model pick (E4)"; this docstring is its summary. Unit tests:
pipeline/tests/test_eval_pick.py and test_eval_pick_builder.py. Known gaps: docs/known-limits.md,
"Model pick, added by E4".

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
   - exit 8 and `result_fallback_ok(step, result)`: run the next model. That is `fallback_ok`
     (only model-dependent quality bars that `fail`), or 🆕 a `judged_summaries` shortfall that
     the model's own `summary_failed` stories would close (judged + summary_failed >= the bar;
     Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"). With any other failing bar
     (`not_measurable`, or `judged_summaries` short because pages are missing or summaries went
     unjudged), or no next model: the step has no pick; go on to the next step.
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
byte for byte into `eval/results/`. Its leak scan allows a held-out label or story id only as a whole
entry of a result's three id-list fields (`missing[].id`, `unjudged`, `from_blurb.story_ids`); a
held-out id anywhere else, or a held-out title or URL anywhere, is refused. `cost-report` writes
`docs/cost.md` from the committed pick file, its sub-results' cost and the committed real recording (`RECORDING`).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import logging
import math
import os
import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline import datawriter, ids, llm, meter, score, summarise
from pipeline.eval import faithfulness, judge, leak, scoring, split
from pipeline.eval.faithfulness import SummariesConfig
from pipeline.eval.scoring import (
    EXIT_BAD_INPUT,
    EXIT_BAR_FAILED,
    EXIT_COST_CAP,
    EXIT_ERROR,
    EXIT_PASS,
    EvalConfig,
    EvalError,
)
from pipeline.eval.split import LabelRow, SplitError

log = logging.getLogger("pipeline.eval.pick")

EXIT_NO_PICK = EXIT_BAR_FAILED
"""8: the pick file is written and a requested step has no pick (the same code as a failed bar)."""

__all__ = [
    "CANDIDATES", "RECORDING", "ROOM_USD", "RUN_CAP_USD", "STEPS", "WORST_CASE_STORIES",
    "MeasuredStage", "PickResult", "StepRun", "cost_report", "fallback_ok", "measured", "pick_path",
    "result_fallback_ok",
    "project_daily", "run_cost_report", "run_import", "run_pick",
]

CANDIDATES: tuple[str, ...] = ("claude-haiku-5-5", "claude-sonnet-5-5")
"""Cheapest first (config/prices.toml): a later model runs only when the earlier one fails. Read
at call time (`run_pick`), never copied at import."""

STEPS: tuple[str, ...] = ("score", "summaries")
"""The steps picked per model. Cluster stays Haiku 5.5 (TDD section 15 Locked line, all model steps; not in E4)."""

RUN_CAP_USD: Mapping[str, float] = {"score": 1.00, "summaries": 6.00}
"""Each sub-eval's run cap. `score` keeps the $1 cap. `summaries` $6.00 inside `pick` only (Kirushanth's
card, 11 Dec, "Yes, $6 cap and $10 dev limit"; Locked line in docs/decisions.md): about $3.1 (Haiku) to
$4.4 (Sonnet) [guess] plus the meter's last reservation (about $0.17 for an Opus judge call).
Plain `summaries` keeps $1."""

ROOM_USD = 0.35
"""'Under $1 with room' (issue E4): the projected worst-case day (`WORST_CASE_STORIES` summaries)
is at most this, so 31 such days ($10.85) leave about $4 of the $15 month cap for reruns and dev
runs. PROPOSAL for his card."""

WORST_CASE_STORIES = 20
"""A day's most summaries: the selection cap (PRD section 5.2)."""

RECORDING = Path("pipeline/tests/fixtures/recorded/real/2026-12-11")
"""The committed real recording (R1) whose replies' usage is the measured daily run."""

ROOT = Path(__file__).resolve().parents[2]
HELDOUT_LABELS = ROOT / split.LABELS_PATH
HELDOUT_MANIFEST = ROOT / split.MANIFEST_PATH
"""The committed labels and split `pick-import`'s leak scan reads (read at call time, so tests can
point them elsewhere)."""

RESULT_VERSION = 1
SECTIONS: Mapping[str, str] = {"score": "scoring", "summaries": "summaries"}
"""Each step's section of bars.yaml: the bars its result passes or fails on."""

QUALITY_BARS: Mapping[str, frozenset[str]] = {
    "score": frozenset({"agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct",
                        "baseline_margin_min_pct"}),
    "summaries": frozenset({"unsupported_numbers_max", "invented_facts_max"}),
}
"""The bars a stronger model could pass (`fallback_ok`). 🆕 `baseline_margin_min_pct` is one (Kirushanth's
card, 18 Dec, "Filter low, rank for the 20"). `judged_summaries` is not one: when pages are
missing, no model fixes it; 🆕 when the model's own `summary_failed` stories cause it, `result_fallback_ok`
lets the next model run."""

STAGE_ORDER: tuple[str, ...] = ("cluster", "score", "summarise", "judge")
IN_FLIGHT = 2
"""Calls in flight at once at most (TDD section 7): the meter's peak check adds this many reservations."""

MONTH_DAYS = 31
RERUNS = 2
PROD_CONSOLE_LIMIT_USD = 10.0
TDD_GUESSES: Mapping[str, str] = {
    "cluster": "~36K in, ~6K out, $0.007",
    "score": "~75K in, ~27K out, $0.021",
    "summarise": "~100K in, ~12K out, $0.016",
    "total": "$0.045",
}
"""TDD section 7's token guesses per daily-run step, shown beside the measured numbers."""
STAGE_MAX_TOKENS: Mapping[str, int] = {"score": score.MAX_TOKENS, "summarise": summarise.MAX_TOKENS}

_STAMP_RE = re.compile(r"[0-9]{8}T[0-9]{4}Z")
_SHA_RE = re.compile(r"[0-9a-f]{40}")
_IMPORT_DIRS = frozenset({"eval", "eval/results", "dev", "dev/runs"})
_RESULTS_REL = "eval/results"
USAGE_KEYS: tuple[str, ...] = ("input_tokens", "output_tokens", "cache_read_input_tokens",
                               "cache_creation_input_tokens")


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
        """Dollars a call; 0 for a stage with no call."""
        return self.usd / self.calls if self.calls else 0.0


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
    candidates: tuple[str, ...] = CANDIDATES
    stopped: Mapping[str, object] | None = None  # {"exit", "step", "model"} when a sub-eval stopped the pick
    judge: Mapping[str, str] = field(default_factory=lambda: judge_fields())


class PickError(ValueError):
    """Bad input to `pick`, `pick-import` or `cost-report`; the CLI exits `EXIT_BAD_INPUT`."""


# --- units ---------------------------------------------------------------------------------------------


def fallback_ok(step: str, failing: Sequence[tuple[str, str]]) -> bool:
    """True when a failed result's bars (`(key, status)` pairs of the step's own section that did
    not pass) are all quality bars with status `fail`, so a stronger model could pass them.
    `not_measurable` anywhere, or `judged_summaries` failing, is False: another model can't fix
    missing pages or a missing excluded-ids file."""
    quality = QUALITY_BARS.get(step)
    if quality is None or not failing:
        return False
    return all(status == "fail" and key in quality for key, status in failing)


def _failing(step: str, result: Mapping[str, Any]) -> list[tuple[str, str]]:
    """`(key, status)` of every bar of the step's own section that did not pass."""
    return [(str(b["key"]), str(b["status"])) for b in result["bars"]
            if b["section"] == SECTIONS[step] and b["status"] != "pass"]


def result_fallback_ok(step: str, result: Mapping[str, Any]) -> bool:
    """True when the next model should run after this failed result (what `run_pick` uses).

    🆕 A summaries result whose `judged_summaries` bar fails is model-fixable when `counts.judged`
    plus the `missing` entries with reason `summary_failed` reach that bar: the shortfall is the
    model's own output, so every failing summaries bar (`fail` or `not_measurable`) is too
    (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"). A shortfall that needs pages
    (thin_source, paywalled, fetch reasons) or unjudged summaries is not. Otherwise, and always
    for `score`, it is `fallback_ok(step, failing)` on the step's section."""
    failing = _failing(step, result)
    judged_bar = [b for b in result["bars"] if b["section"] == SECTIONS[step]
                  and b["key"] == "judged_summaries" and b["status"] == "fail"]
    if step != "summaries" or not judged_bar:
        return fallback_ok(step, failing)
    judged = int(result["counts"]["judged"])
    failed = sum(1 for m in result.get("missing", ()) if m.get("reason") == "summary_failed")
    return judged + failed >= float(judged_bar[0]["bar"])


def _when(now: object) -> datetime:
    if isinstance(now, datetime):
        when = now
    elif isinstance(now, str):
        try:
            when = datetime.fromisoformat(now)
        except ValueError:
            raise PickError(f"--now {now!r} is not an ISO time") from None
    else:
        raise PickError(f"--now {now!r} is not a time")
    if when.tzinfo is None:
        raise PickError(f"--now {now!r} has no offset")
    return when


def pick_path(results_dir: Path, now: object) -> Path:
    """`<results>/pick-<YYYYMMDDTHHMMZ>.json`, from `--now`'s UTC minute."""
    stamp = _when(now).astimezone(UTC).strftime("%Y%m%dT%H%MZ")
    return Path(results_dir) / f"pick-{stamp}.json"


def _stage_key(m: MeasuredStage) -> tuple[int, str, str]:
    order = STAGE_ORDER.index(m.stage) if m.stage in STAGE_ORDER else len(STAGE_ORDER)
    return order, m.stage, m.model


def _num(value: object) -> float:
    """A cost row's number; ValueError on anything else (a bool included)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("a cost row's number is not a number")
    return float(value)


def _sum_rows(rows: Iterable[Mapping[str, object]]) -> tuple[MeasuredStage, ...]:
    acc: dict[tuple[str, str], dict[str, float]] = {}
    for row in rows:
        stage, model = row["stage"], row["model"]
        if not isinstance(stage, str) or not isinstance(model, str):
            raise ValueError("a cost row without a stage or model")
        a = acc.setdefault((stage, model), {"calls": 0, "usd": 0.0, **dict.fromkeys(USAGE_KEYS, 0)})
        a["calls"] += 1
        a["usd"] += _num(row["usd"])
        for key in USAGE_KEYS:
            a[key] += int(_num(row.get(key, 0)))
    stages = [MeasuredStage(stage=s, model=m, calls=int(a["calls"]), input_tokens=int(a["input_tokens"]),
                            output_tokens=int(a["output_tokens"]),
                            cache_read_input_tokens=int(a["cache_read_input_tokens"]),
                            cache_creation_input_tokens=int(a["cache_creation_input_tokens"]), usd=a["usd"])
              for (s, m), a in acc.items()]
    return tuple(sorted(stages, key=_stage_key))


def _cost_rows(root: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for path in sorted(Path(root).rglob("cost.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path} line {n}: not a cost row")
            rows.append(row)
    return rows


def measured(cost_rows_dir: Path) -> tuple[MeasuredStage, ...]:
    """Every `cost.jsonl` under `cost_rows_dir`, summed per (stage, model)."""
    return _sum_rows(_cost_rows(cost_rows_dir))


def _cost_usd(root: Path) -> float:
    return sum(_num(r["usd"]) for r in _cost_rows(root))


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def judge_fields() -> dict[str, str]:
    """The judge every summaries sub-eval uses (never changed by a pick): model, rubric, its SHA-256, effort."""
    path = judge.PROMPTS_DIR / f"{judge.PROMPT_VERSION}.md"
    return {"model": judge.MODEL, "prompt_version": judge.PROMPT_VERSION, "prompt_sha256": _sha256(path),
            "effort": judge.EFFORT}


# --- the recording (the measured daily run) ---------------------------------------------------------------


@dataclass(frozen=True)
class Recording:
    """A committed real recording, checked: its replies' usage adds up to its manifest's `cost_usd`."""

    run_id: str
    model: str
    edition_date: str
    cost_usd: float
    stages: tuple[MeasuredStage, ...]  # cluster, score, summarise (each one model)
    largest_input: Mapping[str, int]  # stage -> the most input-side tokens of one call


def load_recording(recording: Path) -> Recording:
    """Read and check a real recording set (R1's format). `PickError` when a file is missing or
    doesn't parse, or the replies' usage, priced with config/prices.toml, doesn't add up to the
    manifest's `cost_usd` (R1's import rule 5)."""
    from pipeline import recordings  # recordings imports the stages, which import llm

    folder = Path(recording)
    try:
        manifest = recordings.Manifest.model_validate_json((folder / "manifest.json").read_bytes())
        replies = sorted((folder / "replies").glob("*.json"))
        names = {p.name for p in replies}
        if names != set(manifest.replies):
            raise PickError(f"{folder}: the replies don't match manifest.json's list")
        prices = meter.load_prices(llm.PRICES_FILE)
        rows: list[dict[str, object]] = []
        largest: dict[str, int] = {}
        for path in replies:
            rec = recordings.RecordingFile.model_validate_json(path.read_bytes())
            usage = rec.response.usage.model_dump()
            stage = path.name.split("-", 1)[0]
            usd = meter.cost_usd(prices, rec.model, meter.Usage(**usage))
            rows.append({"stage": stage, "model": rec.model, "usd": usd, **usage})
            counted = usage["input_tokens"] + usage["cache_read_input_tokens"] + usage["cache_creation_input_tokens"]
            largest[stage] = max(largest.get(stage, 0), int(counted))
    except PickError:
        raise
    except (OSError, ValueError, meter.MeterError) as e:
        raise PickError(f"{folder}: not a readable recording ({type(e).__name__})") from None
    total = sum(_num(r["usd"]) for r in rows)
    if not math.isclose(total, manifest.cost_usd, rel_tol=1e-9, abs_tol=1e-9):
        raise PickError(f"{folder}: the replies' usage costs ${total:.9f}, not the manifest's cost_usd "
                        f"${manifest.cost_usd:.9f} (R1's rule 5)")
    return Recording(run_id=manifest.run_id, model=manifest.model, edition_date=manifest.edition_date.isoformat(),
                     cost_usd=manifest.cost_usd, stages=_sum_rows(rows), largest_input=largest)


def _stage(stages: Iterable[MeasuredStage], stage: str, model: str) -> MeasuredStage | None:
    found = [m for m in stages if m.stage == stage and m.model == model]
    return found[0] if found else None


def _project(rec: Recording, chosen: Mapping[str, str | None], stages: Sequence[MeasuredStage],
             stories: int) -> dict[str, float]:
    def need(found: MeasuredStage | None, what: str) -> MeasuredStage:
        if found is None or not found.calls:
            raise PickError(f"no measured {what} calls")
        return found

    cluster = sum(m.usd for m in rec.stages if m.stage == "cluster")
    out: dict[str, float] = {"cluster": cluster}
    for step, stage in (("score", "score"), ("summaries", "summarise")):
        model = chosen.get(step)
        if model is None:
            raise PickError(f"step {step} has no pick")
        recorded = need(next((m for m in rec.stages if m.stage == stage), None), f"recorded {stage}")
        own = _stage(rec.stages, stage, model)
        per_call = own.usd_per_call if own is not None else need(_stage(stages, stage, model),
                                                                   f"{stage} {model}").usd_per_call
        calls = recorded.calls if stage == "score" else stories
        out[stage] = own.usd if (own is not None and stage == "score") else calls * per_call
    out["total"] = out["cluster"] + out["score"] + out["summarise"]
    return out


def project_daily(recording: Path, chosen: Mapping[str, str | None],
                  stages: Sequence[MeasuredStage], stories: int) -> Mapping[str, float]:
    """Projected cost of one daily run with `stories` summaries: cluster and the score call count
    from the recording; per-call cost of the chosen model from the eval's measured rows (the
    recording's own rows when the chosen model is the recording's). Keys `cluster`, `score`,
    `summarise`, `total`."""
    return _project(load_recording(recording), chosen, stages, stories)


# --- docs/cost.md -------------------------------------------------------------------------------------------


def display(model: str) -> str:
    """`claude-haiku-5-5` -> `Claude Haiku 5.5` (any other id as given)."""
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)", model)
    return f"Claude {m.group(1).capitalize()} {m.group(2)}.{m.group(3)}" if m else model


def _n(value: int) -> str:
    return f"{value:,}"


def _peak_reservations(rec: Recording, chosen: Mapping[str, str | None]) -> float:
    """The `IN_FLIGHT` largest reservations a daily run on the chosen models makes: each stage's
    largest recorded input at its `MAX_TOKENS`, priced as the meter reserves (`worst_case_usd`)."""
    from pipeline import cluster  # imported here like the other stages

    prices = meter.load_prices(llm.PRICES_FILE)
    models = {"cluster": rec.model, "score": chosen.get("score") or rec.model,
              "summarise": chosen.get("summaries") or rec.model}
    max_tokens = {"cluster": cluster.MAX_TOKENS, **STAGE_MAX_TOKENS}
    each = sorted((meter.worst_case_usd(prices, models[s], rec.largest_input.get(s, 0), max_tokens[s])
                   for s in models), reverse=True)
    return sum(each[:IN_FLIGHT])


def cost_report(pick: PickResult, recording: Path, *, calibration: str | None = None) -> str:
    """The text of docs/cost.md (pipeline/README.md, "docs/cost.md"). Pure: reads only the committed
    recording and config/prices.toml. `calibration` names E3's calibration result file for the
    Locked line (the CLI finds it in `--results`). `PickError` when a step has no pick."""
    for step in STEPS:
        if pick.chosen.get(step) is None:
            raise PickError(f"step {step} has no pick: no measured cost to report")
    rec = load_recording(recording)
    pick_name = pick_path(Path(), pick.now).name
    shown = Path(recording).resolve()
    shown_name = shown.relative_to(ROOT).as_posix() if shown.is_relative_to(ROOT) else shown.name
    by_stage = {m.stage: m for m in rec.stages}
    lines: list[str] = [
        "# Measured cost (E4)",
        "",
        f"Written by `python -m pipeline.eval cost-report` from the pick file `{pick_name}`, its sub-results "
        f"and the committed real recording `{shown_name}`. Every number comes from a named "
        "file, priced with `config/prices.toml`; nothing here is a guess unless it says so.",
        "",
        "## 1. Measured daily run",
        "",
        f"The {rec.edition_date} recording (dev-run {rec.run_id}, {display(rec.model)}, "
        f"{by_stage['summarise'].calls if 'summarise' in by_stage else 0} summaries), per step from the "
        "replies' `usage`, beside TDD section 7's guesses.",
        "",
        "| Step | Calls | Input | Cache read | Cache write | Output | Measured | TDD §7 guess |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for stage in ("cluster", "score", "summarise"):
        m = by_stage.get(stage)
        if m is None:
            continue
        lines.append(f"| {stage.capitalize()} | {m.calls} | {_n(m.input_tokens)} | {_n(m.cache_read_input_tokens)} "
                     f"| {_n(m.cache_creation_input_tokens)} | {_n(m.output_tokens)} | ${m.usd:.4f} "
                     f"| {TDD_GUESSES[stage]} |")
    calls = sum(m.calls for m in rec.stages)
    lines += [f"| **Total** | {calls} | | | | | **${rec.cost_usd:.4f}** (manifest `cost_usd` {rec.cost_usd!r}) "
              f"| {TDD_GUESSES['total']} |", ""]

    lines += ["## 2. Measured per call, by model", "",
              f"From the pick's sub-evals (`{pick_name}`, `measured`): every `cost.jsonl` row, per stage and model.",
              "", "| Stage | Model | Calls | Input | Cache read | Cache write | Output | Measured | A call |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for m in sorted(pick.measured, key=_stage_key):
        lines.append(f"| {m.stage} | {m.model} | {m.calls} | {_n(m.input_tokens)} | "
                     f"{_n(m.cache_read_input_tokens)} | {_n(m.cache_creation_input_tokens)} | "
                     f"{_n(m.output_tokens)} | ${m.usd:.4f} | ${m.usd_per_call:.5f} |")
    lines += ["", "Runs of the pick:", ""]
    for r in pick.runs:
        verdict = "pass" if r.passed else ("fail: " + ", ".join(r.failing) if r.failing else f"exit {r.exit_code}")
        lines.append(f"- {r.step} on {r.model}: `{r.result}` ({verdict}), ${r.cost_usd:.4f}")
    lines.append("")

    recorded_count = by_stage["summarise"].calls if "summarise" in by_stage else 0
    day = _project(rec, pick.chosen, pick.measured, recorded_count)
    worst = _project(rec, pick.chosen, pick.measured, WORST_CASE_STORIES)
    lines += ["## 3. Projected daily run for the chosen models", "",
              f"Scoring on {display(str(pick.chosen['score']))}, summaries on "
              f"{display(str(pick.chosen['summaries']))}; cluster stays {display(rec.model)}. Cluster and the "
              "score call count come from the recording; each chosen model's cost a call comes from the "
              "recording when it made the recording, else from the pick's measured rows.", "",
              f"| Part | {recorded_count} stories (the recorded day) | {WORST_CASE_STORIES} stories (worst case) |",
              "| --- | --- | --- |"]
    for key in ("cluster", "score", "summarise", "total"):
        lines.append(f"| {key} | ${day[key]:.4f} | ${worst[key]:.4f} |")
    lines.append("")

    peak = worst["total"] + _peak_reservations(rec, pick.chosen)
    room = worst["total"] <= ROOM_USD
    lines += ["## 4. Under $1 with room", "",
              f"Bar: the worst-case day ({WORST_CASE_STORIES} summaries, the selection cap) is at most "
              f"${ROOM_USD:.2f} (`pick.ROOM_USD`; proposal on his card), so {MONTH_DAYS} such days "
              f"(${MONTH_DAYS * ROOM_USD:.2f}) leave room under the ${meter.MONTH_CAP_USD:.0f} month cap.", "",
              f"- Worst-case day: **${worst['total']:.3f}** (${worst['total']:.4f}): "
              f"{'passes' if room else 'FAILS'} (at most ${ROOM_USD:.2f}; run cap ${meter.RUN_CAP_USD:.2f}).",
              f"- Peak the meter checks (the worst-case day plus {IN_FLIGHT} in-flight reservations, TDD §7): "
              f"${peak:.4f}, {'under' if peak <= meter.RUN_CAP_USD else 'OVER'} the ${meter.RUN_CAP_USD:.2f} "
              "run cap.", ""]

    month = (MONTH_DAYS + RERUNS) * worst["total"]
    lines += ["## 5. Month projection", "",
              f"{MONTH_DAYS} worst-case days plus {RERUNS} reruns: {MONTH_DAYS + RERUNS} × ${worst['total']:.4f} = "
              f"**${month:.2f}**, against the meter's ${meter.MONTH_CAP_USD:.0f} month cap (prod and dev together) "
              f"and the Console limits (${PROD_CONSOLE_LIMIT_USD:.0f} prod; dev per his decision 2). This pick "
              f"spent ${pick.cost_usd:.4f} of dev money.", ""]

    calibrated = f"`{calibration}`" if calibration else "E3's committed calibration result"
    same = all(pick.chosen.get(s) == rec.model for s in STEPS)
    score_run = _chosen_run(pick, "score")
    sum_run = _chosen_run(pick, "summaries")
    if same:
        what = (f"cluster, score and summarise stay {display(rec.model)}")
    else:
        what = (f"cluster stays {display(rec.model)}, score on {display(str(pick.chosen['score']))}, summarise "
                f"on {display(str(pick.chosen['summaries']))} (supersedes TDD §15's \"Claude Haiku 5.5 for all "
                "model steps\")")
    lines += ["## 6. Locked line proposal", "",
              "Text for his card; it goes into docs/decisions.md only after his answer.", "",
              f"> 2026-12-1x, **Locked:** model per step after E4: {what} (score result `{score_run}`, "
              f"summaries result `{sum_run}`, pick `{pick_name}`, judge calibrated {calibrated}). Measured cost "
              f"of a daily run: ${day['total']:.3f} for {recorded_count} stories, ${worst['total']:.3f} projected "
              f"for {WORST_CASE_STORIES} (docs/cost.md), under the $1 run cap with room "
              f"(${ROOM_USD:.2f}). Supersedes TDD §7's token guesses.", ""]
    return "\n".join(lines)


def _chosen_run(pick: PickResult, step: str) -> str:
    model = pick.chosen.get(step)
    for r in pick.runs:
        if r.step == step and r.model == model and r.result:
            return r.result
    raise PickError(f"step {step}: the pick names no result for {model}")


# --- the pick file ----------------------------------------------------------------------------------------


def _run_dict(r: StepRun) -> dict[str, object]:
    return {"step": r.step, "model": r.model, "exit": r.exit_code, "result": r.result,
            "result_sha256": r.result_sha256, "pass": r.passed, "failing": list(r.failing), "cost_usd": r.cost_usd}


def _measured_dict(m: MeasuredStage) -> dict[str, object]:
    return {"stage": m.stage, "model": m.model, "calls": m.calls, "input_tokens": m.input_tokens,
            "output_tokens": m.output_tokens, "cache_read_input_tokens": m.cache_read_input_tokens,
            "cache_creation_input_tokens": m.cache_creation_input_tokens, "usd": m.usd}


def pick_dict(result: PickResult) -> dict[str, object]:
    """The pick file's content: ids, counts, hashes and numbers only."""
    return {
        "version": RESULT_VERSION, "kind": "pick", "now": result.now, "git_sha": result.git_sha, "split": "heldout",
        "candidates": list(result.candidates), "judge_calibrated": result.judge_calibrated,
        "judge": dict(result.judge), "runs": [_run_dict(r) for r in result.runs], "chosen": dict(result.chosen),
        "stopped": None if result.stopped is None else dict(result.stopped),
        "measured": [_measured_dict(m) for m in result.measured], "cost_usd": result.cost_usd,
    }


def write_pick(result: PickResult, path: Path) -> Path:
    """Write the pick file (UTF-8, sorted keys, 2-space indent, trailing newline); never overwrites."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(json.dumps(pick_dict(result), indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    except FileExistsError:
        raise PickError(f"{path} exists; a result is never overwritten") from None
    return path


def _req(d: Mapping[str, object], key: str, kind: type | tuple[type, ...], where: str) -> Any:
    value = d.get(key)
    if not isinstance(value, kind) or (isinstance(value, bool) and kind in (int, float, (int, float))):
        raise PickError(f"{where}: {key} is missing or not {getattr(kind, '__name__', kind)}")
    return value


def load_pick(path: Path) -> PickResult:
    """A pick file read back (`cost-report`); `PickError` on anything that isn't a version-1 pick file."""
    from pipeline.eval.calibration import strict_json

    where = str(path)
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PickError(f"{where}: not a readable JSON pick file ({type(e).__name__})") from None
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("kind") != "pick":
        raise PickError(f"{where}: not a version-1 pick file")
    try:
        runs = tuple(StepRun(step=_req(r, "step", str, where), model=_req(r, "model", str, where),
                             exit_code=_req(r, "exit", int, where), result=r.get("result"),
                             result_sha256=r.get("result_sha256"), passed=_req(r, "pass", bool, where),
                             failing=tuple(_req(r, "failing", list, where)),
                             cost_usd=float(_req(r, "cost_usd", (int, float), where)))
                     for r in _req(data, "runs", list, where))
        stages = tuple(MeasuredStage(stage=_req(m, "stage", str, where), model=_req(m, "model", str, where),
                                     calls=_req(m, "calls", int, where),
                                     input_tokens=_req(m, "input_tokens", int, where),
                                     output_tokens=_req(m, "output_tokens", int, where),
                                     cache_read_input_tokens=_req(m, "cache_read_input_tokens", int, where),
                                     cache_creation_input_tokens=_req(m, "cache_creation_input_tokens", int, where),
                                     usd=float(_req(m, "usd", (int, float), where)))
                       for m in _req(data, "measured", list, where))
        chosen = _req(data, "chosen", dict, where)
        return PickResult(now=_req(data, "now", str, where), git_sha=_req(data, "git_sha", str, where),
                          judge_calibrated=_req(data, "judge_calibrated", bool, where), runs=runs,
                          chosen={str(k): (v if isinstance(v, str) else None) for k, v in chosen.items()},
                          measured=stages, cost_usd=float(_req(data, "cost_usd", (int, float), where)),
                          candidates=tuple(_req(data, "candidates", list, where)), stopped=data.get("stopped"),
                          judge=_req(data, "judge", dict, where))
    except (AttributeError, TypeError) as e:
        raise PickError(f"{where}: not a version-1 pick file ({type(e).__name__})") from None


# --- pick ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    now: datetime
    out: Path
    results: Path
    steps: tuple[str, ...]
    candidates: tuple[str, ...]
    configs: Mapping[tuple[str, str], EvalConfig | SummariesConfig]
    judge_calibrated: bool
    path: Path


def parse_steps(text: str) -> tuple[str, ...]:
    """`--steps`: comma-separated names from `STEPS`, each once, returned in `STEPS` order."""
    names = [s.strip() for s in text.split(",")]
    if not text.strip() or any(not n for n in names):
        raise PickError(f"--steps {text!r}: name {' and '.join(STEPS)}, comma-separated")
    bad = [n for n in names if n not in STEPS]
    if bad:
        raise PickError(f"--steps names {', '.join(bad)}; only {', '.join(STEPS)} are picked")
    if len(set(names)) != len(names):
        raise PickError(f"--steps {text!r} names a step twice")
    return tuple(s for s in STEPS if s in names)


def _sub_config(args: argparse.Namespace, now: datetime, step: str, model: str) -> EvalConfig | SummariesConfig:
    out = Path(args.out)
    artifacts = Path(args.artifacts) if args.artifacts else Path("artifacts") / "eval" / out.name
    replies = Path(args.replies) / f"{step}-{model}" if args.replies else None
    common: dict[str, Any] = dict(
        now=now, out_dir=out / f"{step}-{model}", split="heldout", model=model, labels_path=Path(args.labels),
        manifest_path=Path(args.manifest), bars_path=Path(args.bars), results_dir=Path(args.results),
        artifacts_dir=artifacts / step, sources_file=Path(args.sources), replies_dir=replies,
        pages_dir=Path(args.pages) if args.pages else None,
        month_cost_dirs=tuple(Path(d) for d in args.month_costs), run_cap_usd=RUN_CAP_USD[step])
    if step == "score":
        return EvalConfig(prompt_version=score.PROMPT_VERSION, excluded_ids_path=Path(args.excluded_ids), **common)
    return SummariesConfig(prompt_version=summarise.PROMPT_VERSION, judge_prompt_version=judge.PROMPT_VERSION,
                           **common)


def _result_path(config: EvalConfig | SummariesConfig) -> Path:
    if isinstance(config, EvalConfig):
        return scoring.result_path(config)
    return faithfulness.result_path(config)


def preflight(args: argparse.Namespace) -> _Plan:
    """Every check before any page fetch or model call (README, "Pre-flight"); `PickError` or
    `EvalError` (exit 3) on the first failure. Reads only; writes nothing."""
    now = _when(args.now)
    steps = parse_steps(args.steps)
    candidates = tuple(CANDIDATES)  # read at call time
    if not candidates:
        raise PickError("pick.CANDIDATES is empty")
    try:
        priced = meter.load_prices(llm.PRICES_FILE).models
        rows = split.load_labels(Path(args.labels))
    except (meter.MeterError, SplitError, OSError, ValueError) as e:
        raise PickError(f"{type(e).__name__}: {e}") from None
    unpriced = [m for m in candidates if m not in priced]
    if unpriced:
        raise PickError(f"candidate {', '.join(unpriced)} has no price in config/prices.toml")
    if scoring.load_excluded_ids(Path(args.excluded_ids), rows) is None:
        raise PickError(f"--excluded-ids {args.excluded_ids} doesn't exist: the leaks bar would be not "
                        "measurable on every model")
    configs = {(step, model): _sub_config(args, now, step, model) for step in steps for model in candidates}
    judge_config = _sub_config(args, now, "summaries", candidates[0])
    assert isinstance(judge_config, SummariesConfig)
    calibrated = faithfulness.judge_calibrated(judge_config)
    if "summaries" in steps and not calibrated:
        raise PickError("the judge is not calibrated (no committed, passing E3 calibration result for "
                        f"{judge.MODEL}, {judge.PROMPT_VERSION} at its current bytes, effort {judge.EFFORT}); "
                        "criterion 23 needs a calibrated judge")
    path = pick_path(Path(args.results), now)
    for p in [path, *(_result_path(c) for c in configs.values())]:
        if p.exists():
            raise PickError(f"{p} exists; a result is never overwritten")
    for config in configs.values():  # every sub-eval's own input checks, nothing requested
        if isinstance(config, EvalConfig):
            scoring._load_inputs(config)
        else:
            faithfulness._load_inputs(config)
    return _Plan(now=now, out=Path(args.out), results=Path(args.results), steps=steps, candidates=candidates,
                 configs=configs, judge_calibrated=calibrated, path=path)


def _run_sub(config: EvalConfig | SummariesConfig) -> int:
    """One sub-eval, in-process; its stdout line goes to the log so `pick` prints one line of its own."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = scoring.run(config) if isinstance(config, EvalConfig) else faithfulness.run(config)
    for line in buffer.getvalue().splitlines():
        log.info("pick: %s-%s: %s", "score" if isinstance(config, EvalConfig) else "summaries", config.model, line)
    return code


def _read_result(path: Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a result")
    return data


def run_pick(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval pick`; returns the exit code."""
    try:
        plan = preflight(args)
    except (PickError, EvalError) as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    runs: list[StepRun] = []
    chosen: dict[str, str | None] = dict.fromkeys(STEPS)
    stopped: dict[str, object] | None = None
    try:
        for step in plan.steps:
            for i, model in enumerate(plan.candidates):
                config = plan.configs[step, model]
                code = _run_sub(config)
                cost = _cost_usd(config.out_dir) if Path(config.out_dir).exists() else 0.0
                result_file = _result_path(config)
                if code not in (EXIT_PASS, EXIT_BAR_FAILED):
                    written = result_file if result_file.exists() else None
                    runs.append(StepRun(step, model, code, None if written is None else written.name,
                                        None if written is None else _sha256(written), False, (), cost))
                    stopped = {"exit": code, "step": step, "model": model}
                    break
                result = _read_result(result_file)
                failing = _failing(step, result)
                passed = code == EXIT_PASS and result.get("pass") is True and not failing
                runs.append(StepRun(step, model, code, result_file.name, _sha256(result_file), passed,
                                    tuple(k for k, _ in failing), cost))
                if passed:
                    chosen[step] = model
                    break
                fixable = result_fallback_ok(step, result)
                if not fixable or i == len(plan.candidates) - 1:
                    log.info("pick: %s has no pick (%s on %s: %s)", step, ", ".join(k for k, _ in failing), model,
                             "no other model can fix this" if not fixable else "last candidate")
                    break
                log.info("pick: %s fails %s on %s; trying the next model", step,
                         ", ".join(k for k, _ in failing), model)
            if stopped is not None:
                break
        result_obj = PickResult(
            now=plan.now.isoformat(), git_sha=scoring._git_sha(), judge_calibrated=plan.judge_calibrated,
            runs=tuple(runs), chosen=chosen, measured=measured(plan.out) if plan.out.exists() else (),
            cost_usd=_cost_usd(plan.out) if plan.out.exists() else 0.0, candidates=plan.candidates,
            stopped=stopped, judge=judge_fields())
        path = write_pick(result_obj, plan.path)
    except Exception as e:  # a result that can't be read back, a write refused, anything else
        log.exception("pick: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    if stopped is not None:
        print(f"error: {stopped['step']} on {stopped['model']} stopped the pick with exit {stopped['exit']}; "
              f"pick file {path}")
        stop_code = stopped["exit"]
        return stop_code if isinstance(stop_code, int) and stop_code in (EXIT_COST_CAP, EXIT_BAD_INPUT) else EXIT_ERROR
    names = " ".join(f"{s}={chosen[s] or 'none'}" for s in STEPS)
    print(f"pick {path} {names}")
    return EXIT_PASS if all(chosen[s] is not None for s in plan.steps) else EXIT_NO_PICK


# --- pick-import ------------------------------------------------------------------------------------------


def _artifact_files(root: Path) -> dict[str, bytes]:
    """Every file of the unzipped artifact by its path relative to `root`; `PickError` on a symlink,
    an unexpected folder or file, a file in `dev/runs/`, or one over datawriter's `MAX_FILE_BYTES`."""
    if root.is_symlink() or not root.is_dir():
        raise PickError(f"--artifact {root} is not a folder")
    files: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        for d in sorted(dirnames):
            rel = (here / d).relative_to(root).as_posix()
            if (here / d).is_symlink():
                raise PickError(f"{rel}: a symlink; refused")
            if rel not in _IMPORT_DIRS:
                raise PickError(f"{rel}/: the artifact may hold only {_RESULTS_REL}/*.json and an empty dev/runs/")
        for name in sorted(filenames):
            path = here / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise PickError(f"{rel}: a symlink; refused")
            if not path.is_file():
                raise PickError(f"{rel}: not a regular file")
            if Path(rel).parent.as_posix() != _RESULTS_REL or not name.endswith(".json"):
                raise PickError(f"{rel}: the artifact may hold only {_RESULTS_REL}/*.json and an empty dev/runs/")
            if path.lstat().st_size > datawriter.MAX_FILE_BYTES:
                raise PickError(f"{rel}: over {datawriter.MAX_FILE_BYTES} bytes")
            files[name] = path.read_bytes()
    return files


def _parse(name: str, data: bytes) -> dict[str, Any]:
    from pipeline.eval.calibration import strict_json

    try:
        value = strict_json(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise PickError(f"{name}: not strict JSON ({type(e).__name__})") from None
    if not isinstance(value, dict):
        raise PickError(f"{name}: not a JSON object")
    version = value.get("version")
    if version != RESULT_VERSION or isinstance(version, bool):
        raise PickError(f"{name}: not version {RESULT_VERSION}")
    kind = value.get("kind")
    if kind not in ("pick", "score", "summaries"):
        raise PickError(f"{name}: kind {kind!r} is not pick, score or summaries")
    if not name.startswith(f"{kind}-"):
        raise PickError(f"{name}: a {kind} file must be named {kind}-*.json")
    return value


def _is_ancestor(sha: str) -> bool:
    """True when `sha` is `HEAD` or an ancestor of it, in the working folder's checkout."""
    if not _SHA_RE.fullmatch(sha):
        return False
    try:
        done = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True,
                              timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _heldout_rows() -> tuple[LabelRow, ...]:
    try:
        rows = split.load_labels(HELDOUT_LABELS)
        _dev, held = split.halves(rows, split.load_heldout_ids(HELDOUT_MANIFEST))
    except (SplitError, OSError, ValueError) as e:
        raise PickError(f"the held-out labels can't be read for the leak scan ({type(e).__name__})") from None
    return tuple(held)


ID_LIST_PLACEHOLDER = "<held-out id>"
"""What an allowed held-out id is replaced by before the leak scan reads a result."""


def _heldout_ids(rows: Iterable[LabelRow]) -> frozenset[str]:
    """Every held-out label id and story id (`pipeline.ids.story_id` of its URL)."""
    out: set[str] = set()
    for row in rows:
        out.add(row.id)
        with contextlib.suppress(ValueError):
            out.add(ids.story_id(row.url))
    return frozenset(out)


def _without_listed_ids(result: Mapping[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    """A copy of a score or summaries result in which every entry of its three id-list fields
    (`missing[].id`, `unjudged`, `from_blurb.story_ids`) that is exactly a held-out label or story id
    is replaced by `ID_LIST_PLACEHOLDER` (README, "Held-out ids in id-list fields"). Anything else in
    those fields (a title, a URL, an id with more text) is left for the leak scan, as is every other field."""
    out: dict[str, Any] = json.loads(json.dumps(result))

    def keep(v: Any) -> Any:
        return ID_LIST_PLACEHOLDER if isinstance(v, str) and v in allowed else v

    missing = out.get("missing")
    if isinstance(missing, list):
        for entry in missing:
            if isinstance(entry, dict) and "id" in entry:
                entry["id"] = keep(entry["id"])
    unjudged = out.get("unjudged")
    if isinstance(unjudged, list):
        out["unjudged"] = [keep(v) for v in unjudged]
    blurb = out.get("from_blurb")
    if isinstance(blurb, dict) and isinstance(blurb.get("story_ids"), list):
        blurb["story_ids"] = [keep(v) for v in blurb["story_ids"]]
    return out


def check_artifact(artifact: Path, results: Path) -> dict[str, bytes]:
    """`pick-import`'s checks (README, "`pick-import`"); the files to copy by name. `PickError`
    names the file and the rule, never a line of it."""
    files = _artifact_files(Path(artifact))
    results = Path(results)
    # Files the checkout already holds byte for byte (E3's committed calibration result, which dev-run
    # uploads with eval/results/) are not part of the pick: they are left out, never copied.
    already = {n for n, b in files.items() if (results / n).is_file() and not (results / n).is_symlink()
               and (results / n).read_bytes() == b}
    picks = [n for n in files if n.startswith("pick-") and n not in already]
    if len(picks) != 1:
        raise PickError(f"{_RESULTS_REL}/: {len(picks)} pick-*.json files; exactly one is imported")
    [pick_name] = picks
    if not re.fullmatch(r"pick-" + _STAMP_RE.pattern + r"\.json", pick_name):
        raise PickError(f"{pick_name}: not named pick-<YYYYMMDDTHHMMZ>.json")
    pick = _parse(pick_name, files[pick_name])
    if pick["kind"] != "pick" or pick.get("split") != "heldout":
        raise PickError(f"{pick_name}: not a held-out pick file")
    sha = pick.get("git_sha")
    if not isinstance(sha, str) or not _is_ancestor(sha):
        raise PickError(f"{pick_name}: git_sha is not this checkout's HEAD or an ancestor of it")
    judge_info = pick.get("judge")
    if not isinstance(judge_info, dict):
        raise PickError(f"{pick_name}: no judge fields")
    named: dict[str, Mapping[str, Any]] = {}
    runs = pick.get("runs")
    if not isinstance(runs, list):
        raise PickError(f"{pick_name}: runs is not a list")
    for run in runs:
        if not isinstance(run, dict):
            raise PickError(f"{pick_name}: a run is not an object")
        name = run.get("result")
        if name is None:
            continue
        if not isinstance(name, str) or name not in files or name in already:
            raise PickError(f"{pick_name}: run {run.get('step')}/{run.get('model')} names a result that isn't "
                            "in the artifact")
        if hashlib.sha256(files[name]).hexdigest() != run.get("result_sha256"):
            raise PickError(f"{name}: SHA-256 differs from the pick file's result_sha256")
        named[name] = run
    extra = sorted(set(files) - already - set(named) - {pick_name})
    if extra:
        raise PickError(f"{extra[0]}: not named by the pick file; nothing else may be imported")
    summaries = False
    for name, run in sorted(named.items()):
        result = _parse(name, files[name])
        if result["kind"] != run.get("step") or result.get("model") != run.get("model"):
            raise PickError(f"{name}: kind or model differs from its run in the pick file")
        if result.get("split") != "heldout" or result.get("gate") is not True:
            raise PickError(f"{name}: not a held-out gate result (split heldout, gate true)")
        if result.get("git_sha") != sha:
            raise PickError(f"{name}: git_sha differs from the pick file's")
        if "per_story" not in result or result["per_story"] is not None:
            raise PickError(f"{name}: per_story is not null (a held-out result never names its stories)")
        if result["kind"] == "summaries":
            summaries = True
            if result.get("judge_calibrated") is not True:
                raise PickError(f"{name}: judge_calibrated is not true")
            want = {"judge_model": judge_info.get("model"), "judge_prompt_version": judge_info.get("prompt_version"),
                    "judge_prompt_sha256": judge_info.get("prompt_sha256")}
            if any(result.get(k) != v for k, v in want.items()):
                raise PickError(f"{name}: judge fields differ from the pick file's judge")
    if summaries and pick.get("judge_calibrated") is not True:
        raise PickError(f"{pick_name}: judge_calibrated is not true")
    if pick.get("per_story") is not None:
        raise PickError(f"{pick_name}: per_story is not null")
    rows = _heldout_rows()
    allowed = _heldout_ids(rows)
    take = {n: files[n] for n in [pick_name, *sorted(named)]}
    for name, data in take.items():
        text = data.decode("utf-8")
        if name != pick_name:
            # Held-out ids are allowed in a result's three id-list fields only; the pick file has none.
            scanned = _without_listed_ids(_parse(name, data), allowed)
            text = json.dumps(scanned, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        leaks = leak.scan_text(Path(_RESULTS_REL) / name, text, rows)
        if leaks:
            kinds = ", ".join(sorted({f"{x.kind} (line {x.line})" for x in leaks}))
            raise PickError(f"{name}: names a held-out story ({kinds}); refused")
    for name in take:
        if (results / name).exists() or (results / name).is_symlink():
            raise PickError(f"{results / name} exists; a result is never overwritten")
    return take


def run_import(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval pick-import`; returns the exit code."""
    results = Path(args.results)
    try:
        take = check_artifact(Path(args.artifact), results)
        results.mkdir(parents=True, exist_ok=True)
        for name, data in take.items():
            with (results / name).open("xb") as f:
                f.write(data)
    except PickError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except FileExistsError as e:
        print(f"error: {e.filename} exists; a result is never overwritten")
        return EXIT_BAD_INPUT
    except OSError as e:
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    print(f"imported {len(take)} files to {results}: {', '.join(take)}")
    return EXIT_PASS


# --- cost-report ------------------------------------------------------------------------------------------


def _calibration_file(results: Path, judge_info: Mapping[str, str]) -> str | None:
    """The newest passing `calibration-*.json` in `results` for the pick's judge, by name; None when none."""
    from pipeline.eval.calibration import strict_json

    found = None
    for path in sorted(Path(results).glob("calibration-*.json")):
        try:
            data = strict_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict) and data.get("kind") == "calibration" and data.get("pass") is True
                and data.get("judge_model") == judge_info.get("model")
                and data.get("judge_prompt_sha256") == judge_info.get("prompt_sha256")):
            found = path.name
    return found


def run_cost_report(args: argparse.Namespace) -> int:
    """`python -m pipeline.eval cost-report`; returns the exit code."""
    out = Path(args.out)
    try:
        if out.exists() or out.is_symlink():
            raise PickError(f"{out} exists; the report is never overwritten")
        pick = load_pick(Path(args.pick))
        results = Path(args.results)
        for run in pick.runs:
            if run.result is None:
                continue
            path = results / run.result
            if not path.is_file() or _sha256(path) != run.result_sha256:
                raise PickError(f"{path}: missing, or its SHA-256 differs from the pick file's")
        text = cost_report(pick, Path(args.recording), calibration=_calibration_file(results, pick.judge))
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as f:
            f.write(text)
    except PickError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except FileExistsError:
        print(f"error: {out} exists; the report is never overwritten")
        return EXIT_BAD_INPUT
    except OSError as e:
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    print(f"cost-report {out}")
    return EXIT_PASS

