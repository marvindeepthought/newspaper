"""The scoring eval: the owner's labels against the score stage, 3 reps (issue E1a; TDD section 12).

Step-0 contract: every body raises NotImplementedError until E1a's step 3. The CLI is
`python -m pipeline.eval score` (pipeline/eval/__main__.py); the README section is
pipeline/README.md, "Scoring eval (E1a)".

Which labels (`--split`, default `heldout`)
------------------------------------------
`split.halves(split.load_labels(labels), split.load_heldout_ids(manifest))` gives `(dev, heldout)`;
the eval never splits on its own. `heldout` (the default) is the set the bars are defined on (TDD
section 12: "half are held out"; consistency is "each held-out story scored 3 times"; E4's criterion
22 is "on the held-out set"), so only a `heldout` result can be linked as a passing eval for a
prompt or model PR (G6); its result file has `"gate": true`. `dev` is for working on a prompt: the
same metrics, `"gate": false`, never a pass for G6.

Model input
-----------
Each label whose blurb was found (pipeline/eval/pages.py) becomes one single-item `Cluster`:
id `pipeline.ids.story_id(row.url)` (its first 12 characters are the label id), one `FeedItem`
with `source` = `row.source` (the feed name), `url` = `row.url`, `title` = `row.title`,
`description` = the blurb, `published_at` = `--now`. Missing labels (pages.py) are not sent.

Each rep is one `pipeline.score.run(ctx, ClusterOutput(...), meter)` with exactly the production
code path (batches of 15 sorted by cluster id, the same request, the same reply checks, one retry,
`refused` drops), with:

- `ctx.out_dir` = `<out>/rep-<k>/` (k = 1, 2, 3), so each rep has its own `score.jsonl` and
  `log.jsonl` and a restarted eval resumes each rep where it stopped;
- `ctx.replies_dir` = `<replies>/rep-<k>/` when `--replies` is given (recorded, offline; reply
  files `score-<n>.json` as pipeline/README.md "Recorded replies"), else live through the meter;
- `ctx.editions_dir` None: no yesterday, so `continues`/`new_fact` are not exercised;
- the model and prompt version from `--model` (default `pipeline.llm.MODEL`) and `--prompt`
  (default `pipeline.score.PROMPT_VERSION`). Step 3 adds `model` and `prompt_version` keyword
  arguments to `score.run`/`score_batch`/`build_request`, defaulting to today's values, so the
  daily run is unchanged.

One `Meter` serves all reps, with `out_dir` = `<out>` (so `<out>/cost.jsonl` holds every call and
the $1 run cap covers the whole eval), the month cap over `<out>/../../` plus each
`--month-costs` folder (as O5), and the transport `RecordedTransport(<replies>/rep-<k>/)` per rep
or `AnthropicTransport()` live. The meter's caps are never raised here.

Decisions
---------
A story is **in** for a rep when its score is at least `pipeline.selection.THRESHOLD` (6) and
`excluded` is false; **out** otherwise, including a story the rep dropped (`refused`, so in
production it would not be kept). Labels `must` and `in` mean in; `out` means out. Selection's caps
and floor are not applied: the eval judges each story, not an edition.

Metrics (per rep k, over the n labels not missing)
--------------------------------------------------
- agreement: stories whose decision matches the label's in/out, of n.
- must-include recall: `must` labels decided in, of the `must` labels not missing.
- excluded leaks: stories whose id is in the excluded-ids file (`--excluded-ids`, below) decided
  in. Not measurable without that file.
- flip rate (across reps, not per rep): stories whose decision is not the same in all 3 reps, of n.

Reps: a bar must hold on **every** rep, so a result reports each rep's value and the bar is
checked on the worst (lowest agreement and recall, most leaks). \\[Reading of TDD section 12 made in
E1a's contract; the owner may prefer the majority vote across reps. Flagged in the PR.]

Excluded leaks need ground truth the labels don't carry
-------------------------------------------------------
TDD's bar is "excluded topics (celebrity, crime, astrology) let through: 0", but labels.jsonl
says only out/in/must and the feed topic. `--excluded-ids <file>` (default
`config/testset/excluded_ids.json`, protected, the owner's, `{"version": 1, "ids": ["<label id>",
...]}`) names the labels that are about an excluded topic; each must be an `out` label (else
`EvalError`). Without the file the leaks bar is `not_measurable`, which fails. Whether the owner
supplies that file (and which topics count: TDD's three, or also the prompt's wider sports
exclusions) is his call (owner card from E1a).

Result file
-----------
`write_result` writes `<results>/score-<split>-<model>-<prompt version>-<YYYYMMDDTHHMMZ of --now>.json`
(UTF-8, sorted keys, 2-space indent, trailing newline) and refuses to overwrite one. Format:

    {
      "version": 1, "kind": "score", "split": "heldout", "gate": true, "pass": false,
      "model": "claude-haiku-5-5", "prompt_version": "score_v1", "reps": 3,
      "now": "<ISO>", "git_sha": "<GITHUB_SHA or git rev-parse HEAD, else ''>",
      "labels_sha256": "...", "manifest_sha256": "...", "bars_sha256": "...",
      "excluded_ids_sha256": "<hex, or null without the file>",
      "counts": {"labels": 61, "scored": 59, "missing": 2,
                 "by_label": {"must": {"labels": 4, "missing": 0}, "in": {...}, "out": {...}}},
      "missing": [{"id": "<label id>", "reason": "gone"}, ...],
      "dropped": [{"rep": 2, "id": "<label id>"}, ...],
      "metrics": {"agreement": {"per_rep": [[52, 59], ...]}, "must_include": {"per_rep": [[4, 4], ...]},
                  "excluded_leaks": {"per_rep": [0, 0, 0], "measured": true}, "flips": [2, 59]},
      "bars": [<one BarResult as a dict per bar in bars.yaml, every section>],
      "cost": {"usd": 0.0123, "calls": 15, "estimated_calls": 0, "input_tokens": 0,
               "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
      "per_story": null
    }

`pass` is true only when every scoring bar passes. `per_story` (each label id with its label and
per-rep decision and score) is filled only for `split` `dev`; for `heldout` it is null, so a
held-out result never shows which stories a prompt got wrong (that would let prompt work tune on
the held-out half). Ids, counts, hashes and numbers only: never a title, URL, blurb or model reason.
`cost` sums `<out>/cost.jsonl`. `<out>/` keeps the reps' `score.jsonl`/`log.jsonl` and `cost.jsonl`
(dev-run uploads them; they hold model reasons, no article text).

Exit codes (`run`)
------------------
0 every scoring bar passes; 8 the result is written and a bar fails; 2 the meter refused a call
(`CostCapError`), no result written; 3 bad input (labels, manifest, bars or excluded-ids file
broken, or an artifacts/out/results folder refused), nothing requested; 1 anything else. One line
on stdout: `pass <result path>`, `fail <result path>: <failing bar keys>`, or `error: ...`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pipeline.eval.bars import BarResult, Bars
from pipeline.eval.pages import Blurb
from pipeline.eval.split import LabelRow
from pipeline.meter import Meter
from pipeline.models import ClusterOutput, Score

SplitName = Literal["heldout", "dev"]

REPS = 3
EXCLUDED_IDS_PATH = Path("config/testset/excluded_ids.json")
RESULTS_DIR = Path("eval/results")
RESULT_VERSION = 1

EXIT_PASS = 0
EXIT_ERROR = 1
EXIT_COST_CAP = 2
EXIT_BAD_INPUT = 3
EXIT_BAR_FAILED = 8


class EvalError(ValueError):
    """Bad eval input; the CLI exits `EXIT_BAD_INPUT`."""


@dataclass(frozen=True)
class EvalConfig:
    """The CLI arguments, resolved (pipeline/eval/__main__.py)."""

    now: datetime
    out_dir: Path
    split: SplitName
    model: str
    prompt_version: str
    labels_path: Path
    manifest_path: Path
    bars_path: Path
    excluded_ids_path: Path
    results_dir: Path
    artifacts_dir: Path
    sources_file: Path
    replies_dir: Path | None = None
    pages_dir: Path | None = None
    dump_dir: Path | None = None
    month_cost_dirs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ScoringMetrics:
    """Exact counts behind every scoring metric. Per-rep tuples have `REPS` entries.

    `agreement` and `must_include` are `(hits, of)` per rep; `excluded_leaks` is a count per rep,
    or None when not measurable; `flips` is `(flipped, of)` across reps.
    """

    agreement: tuple[tuple[int, int], ...]
    must_include: tuple[tuple[int, int], ...]
    excluded_leaks: tuple[int, ...] | None
    flips: tuple[int, int]


def select_rows(config: EvalConfig) -> list[LabelRow]:
    """The rows of `config.split`, by "Which labels"."""
    raise NotImplementedError("E1a step 3")


def load_excluded_ids(path: Path, rows: Sequence[LabelRow]) -> frozenset[str] | None:
    """The excluded-topic label ids, or None when `path` doesn't exist. `EvalError` on a bad file
    or an id that is not an `out` label in `rows` (all labels, not only the split)."""
    raise NotImplementedError("E1a step 3")


def clusters_for(rows: Sequence[LabelRow], blurbs: Mapping[str, Blurb], now: datetime) -> ClusterOutput:
    """One single-item cluster per row whose blurb is ok, by "Model input"."""
    raise NotImplementedError("E1a step 3")


def run_reps(config: EvalConfig, clusters: ClusterOutput, meters: Sequence[Meter]) -> list[dict[str, Score]]:
    """`REPS` runs of `pipeline.score.run`, one per meter (same `out_dir`, one transport per rep),
    each into `<out>/rep-<k>/`. Returns, per rep, the scores by cluster id (dropped clusters absent)."""
    raise NotImplementedError("E1a step 3")


def decide(score: Score | None) -> bool:
    """In (True) or out, by "Decisions"."""
    raise NotImplementedError("E1a step 3")


def compute_metrics(
    rows: Sequence[LabelRow], reps: Sequence[Mapping[str, Score]], excluded_ids: frozenset[str] | None
) -> ScoringMetrics:
    """The metrics over `rows` (the labels not missing) by "Metrics". Pure."""
    raise NotImplementedError("E1a step 3")


def build_result(
    config: EvalConfig,
    rows: Sequence[LabelRow],
    blurbs: Mapping[str, Blurb],
    reps: Sequence[Mapping[str, Score]],
    metrics: ScoringMetrics,
    bars: Bars,
    bar_results: Sequence[BarResult],
) -> dict[str, object]:
    """The result dict, by "Result file". Reads `<out>/cost.jsonl` for `cost` and hashes the
    input files; holds no title, URL, blurb or model reason."""
    raise NotImplementedError("E1a step 3")


def result_path(config: EvalConfig) -> Path:
    """`<results>/score-<split>-<model>-<prompt version>-<YYYYMMDDTHHMMZ>.json`, from `--now` in UTC."""
    raise NotImplementedError("E1a step 3")


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """Write `result` to `path` (format in "Result file"); refuse (`EvalError`) an existing file."""
    raise NotImplementedError("E1a step 3")


def run(config: EvalConfig) -> int:
    """The whole eval: check folders, load labels/manifest/bars/excluded ids, fetch blurbs
    (pages.py), score `REPS` times, compute metrics, check bars, write the result. Returns the exit
    code ("Exit codes") and prints its one stdout line."""
    raise NotImplementedError("E1a step 3")
