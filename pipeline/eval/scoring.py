"""The scoring eval: the owner's labels against the score stage, 3 reps (issue E1a; TDD section 12).

The CLI is `python -m pipeline.eval score` (pipeline/eval/__main__.py); the README section is
pipeline/README.md, "Scoring eval (E1a)". Unit tests: pipeline/tests/test_eval_scoring.py and
test_eval_scoring_readings.py. Known gaps: docs/known-limits.md, "Scoring eval".

Which labels (`--split`, default `heldout`)
------------------------------------------
`split.halves(split.load_labels(labels), split.load_heldout_ids(manifest))` gives `(dev, heldout)`;
the eval never splits on its own. `heldout` (the default) is the set the bars are defined on (TDD
section 12: "half are held out"; consistency is "each held-out story scored 3 times"; E4's criterion
22 is "on the held-out set"), so only a `heldout` result can be linked as a passing eval for a
prompt or model PR (G6); its result file has `"gate": true`. `dev` is for working on a prompt: the
same metrics and the same bar checks, `"gate": false`, never a pass for G6: a dev result's
`"pass": true` (and exit 0) says only that its bars held on the dev half, never that it is a passing
eval. A split with no scored `must` label (none in it, or all missing) makes the must-include bar
not measurable, which fails, on either split (bars.py).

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
  (default `pipeline.score.PROMPT_VERSION`), passed as the `model` and `prompt_version` keyword
  arguments of `score.run`/`score_batch`/`build_request`, which default to today's values, so the
  daily run is unchanged.

One `Meter` serves all reps, with `out_dir` = `<out>` (so `<out>/cost.jsonl` holds every call and
the $1 run cap covers the whole eval), the month cap over `<out>/../../` plus each
`--month-costs` folder (as O5), and the transport `RecordedTransport(<replies>/rep-<k>/)` per rep
or `AnthropicTransport()` live. The meter's caps are never raised here.

Decisions
---------
A story is **in** for a rep when its score is at least `pipeline.selection.THRESHOLD` (2;
Kirushanth's card, 18 Dec, "Filter low, rank for the 20") and `excluded` is false; **out**
otherwise, including a story the rep dropped (`refused`, so in production it would not be kept).
Labels `must` and `in` mean in; `out` means out. Selection's caps and floor are not applied: the
eval judges each story, not an edition.

Metrics (per rep k, over the n labels not missing)
--------------------------------------------------
- agreement: stories whose decision matches the label's in/out, of n.
- must-include recall: `must` labels decided in, of the `must` labels not missing.
- excluded leaks: stories whose id is in the excluded-ids file (`--excluded-ids`, below) decided
  in. Not measurable without that file.
- flip rate (across reps, not per rep): stories whose decision is not the same in all 3 reps, of n.
- keep-all baseline (`baseline_agreement`; Kirushanth's card, 18 Dec): per rep, over the same n,
  stories whose keep-all decision matches the label's in/out, where keep-all is in when the rep
  scored the story and `excluded` is false (threshold 0), out otherwise (a dropped story is out).
  The `baseline_margin_min_pct` bar (bars.py) compares agreement with it, rep by rep.

Reps: a bar must hold on **every** rep, so a result reports each rep's value and the bar is
checked on the worst (lowest agreement and recall, most leaks) (Kirushanth's card, 11 Dec;
docs/decisions.md).

Excluded leaks need ground truth the labels don't carry
-------------------------------------------------------
TDD's bar is "excluded topics (celebrity, crime, astrology) let through: 0", but labels.jsonl
says only out/in/must and the feed topic. `--excluded-ids <file>` (default
`config/testset/excluded_ids.json`, protected, the owner's, `{"version": 1, "ids": ["<label id>",
...]}`) names the labels that are about an excluded topic; each must be an `out` label (else
`EvalError`). Without the file the leaks bar is `not_measurable`, which fails. He tags the ids
and supplies the file (Kirushanth's card, 11 Dec; docs/decisions.md).

Result file
-----------
`write_result` writes `<results>/score-<split>-<model>-<prompt version>-<YYYYMMDDTHHMMZ of --now>.json`
(UTF-8, sorted keys, 2-space indent, trailing newline) and refuses to overwrite one. Format:

    {
      "version": 1, "kind": "score", "split": "heldout", "gate": true, "pass": false,
      "model": "claude-haiku-5-5", "prompt_version": "score_v2", "reps": 3,
      "now": "<ISO>", "git_sha": "<GITHUB_SHA or git rev-parse HEAD, else ''>",
      "labels_sha256": "...", "manifest_sha256": "...", "bars_sha256": "...",
      "excluded_ids_sha256": "<hex, or null without the file>",
      "counts": {"labels": 61, "scored": 59, "missing": 2,
                 "by_label": {"must": {"labels": 4, "missing": 0}, "in": {...}, "out": {...}}},
      "missing": [{"id": "<label id>", "reason": "gone"}, ...],
      "dropped": [{"rep": 2, "id": "<label id>"}, ...],
      "metrics": {"agreement": {"per_rep": [[52, 59], ...]}, "must_include": {"per_rep": [[4, 4], ...]},
                  "excluded_leaks": {"per_rep": [0, 0, 0], "measured": true}, "flips": [2, 59],
                  "baseline_agreement": {"per_rep": [[47, 59], ...]}},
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
(model reasons, no article text). dev-run uploads only `cost.jsonl` from it (`dev-cost-<n>`, for the
month cap): the reps' files name each held-out story's decision, so they stay in the job.

Exit codes (`run`)
------------------
0 every scoring bar passes; 8 the result is written and a bar fails; 2 the meter refused a call
(`CostCapError`), no result written; 3 bad input (labels, manifest, bars or excluded-ids file
broken, or an artifacts/out/results folder refused), nothing requested; 1 anything else. One line
on stdout: `pass <result path>`, `fail <result path>: <failing bar keys>`, or `error: ...`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pipeline import llm, score
from pipeline.assemble import allowed_hosts
from pipeline.eval import bars as bars_mod
from pipeline.eval import pages, split
from pipeline.eval.bars import BarResult, Bars, BarsError
from pipeline.eval.pages import Blurb
from pipeline.eval.split import LabelRow, SplitError
from pipeline.ids import story_id
from pipeline.meter import (
    RUN_CAP_USD,
    AnthropicTransport,
    CostCapError,
    Meter,
    MeterError,
    RecordedTransport,
    Transport,
    load_prices,
)
from pipeline.models import Cluster, ClusterOutput, FeedItem, RunContext, Score
from pipeline.selection import THRESHOLD
from pipeline.sources import load_sources

log = logging.getLogger("pipeline.eval.scoring")

IST = timezone(timedelta(hours=5, minutes=30))
LABELS: tuple[str, ...] = ("must", "in", "out")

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
    run_cap_usd: float = RUN_CAP_USD
    """🆕 E4: the eval's run cap, passed to each rep's `Meter`; `pick` sets `pick.RUN_CAP_USD["score"]` ($1,
    the meter's own), every other caller keeps the default."""


@dataclass(frozen=True)
class ScoringMetrics:
    """Exact counts behind every scoring metric. Per-rep tuples have `REPS` entries.

    `agreement` and `must_include` are `(hits, of)` per rep; `excluded_leaks` is a count per rep,
    or None when not measurable; `flips` is `(flipped, of)` across reps. `baseline_agreement` is
    the keep-all baseline's `(hits, of)` per rep ("Metrics"); `compute_metrics` always fills it, and
    None (the default, for older constructions) makes the margin bar not measurable.
    """

    agreement: tuple[tuple[int, int], ...]
    must_include: tuple[tuple[int, int], ...]
    excluded_leaks: tuple[int, ...] | None
    flips: tuple[int, int]
    baseline_agreement: tuple[tuple[int, int], ...] | None = None


def _all_rows(config: EvalConfig) -> tuple[list[LabelRow], list[LabelRow]]:
    """(every label row, the rows of `config.split`)."""
    rows = split.load_labels(config.labels_path)
    dev, held = split.halves(rows, split.load_heldout_ids(config.manifest_path))
    return rows, list(held if config.split == "heldout" else dev)


def select_rows(config: EvalConfig) -> list[LabelRow]:
    """The rows of `config.split`, by "Which labels"."""
    return _all_rows(config)[1]


def load_excluded_ids(path: Path, rows: Sequence[LabelRow]) -> frozenset[str] | None:
    """The excluded-topic label ids, or None when `path` doesn't exist. `EvalError` on a bad file
    or an id that is not an `out` label in `rows` (all labels, not only the split)."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise EvalError(f"{path}: not readable JSON ({type(e).__name__})") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise EvalError(f"{path}: expected {{\"version\": 1, \"ids\": [...]}}")
    ids = data.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise EvalError(f"{path}: ids is not a list of label ids")
    if len(set(ids)) != len(ids):
        raise EvalError(f"{path}: an id repeats")
    labels = {r.id: r.label for r in rows}
    for label_id in ids:
        if label_id not in labels:
            raise EvalError(f"{path}: {label_id} is not a label id")
        if labels[label_id] != "out":
            raise EvalError(f"{path}: {label_id} is labelled {labels[label_id]}, not out")
    return frozenset(ids)


def clusters_for(rows: Sequence[LabelRow], blurbs: Mapping[str, Blurb], now: datetime) -> ClusterOutput:
    """One single-item cluster per row whose blurb is ok, by "Model input"."""
    clusters = []
    for row in rows:
        b = blurbs.get(row.id)
        if b is None or not b.ok or not b.text:
            continue
        item = FeedItem(source=row.source, url=row.url, title=row.title, description=b.text, published_at=now)
        clusters.append(Cluster(id=story_id(row.url), items=[item]))
    return ClusterOutput(clusters=clusters)


def _rep_context(config: EvalConfig, k: int) -> RunContext:
    return RunContext(
        now=config.now, edition_date=config.now.astimezone(IST).date(), edition_version=1,
        feeds_dir=config.out_dir, editions_dir=None,
        replies_dir=None if config.replies_dir is None else config.replies_dir / f"rep-{k}",
        sources_file=config.sources_file, dump_dir=None if config.dump_dir is None else config.dump_dir / f"rep-{k}",
        out_dir=config.out_dir / f"rep-{k}", month_cost_dirs=config.month_cost_dirs,
    )


def run_reps(config: EvalConfig, clusters: ClusterOutput, meters: Sequence[Meter]) -> list[dict[str, Score]]:
    """`REPS` runs of `pipeline.score.run`, one per meter (same `out_dir`, one transport per rep),
    each into `<out>/rep-<k>/`. Returns, per rep, the scores by cluster id (dropped clusters absent)."""
    reps: list[dict[str, Score]] = []
    for k, meter in enumerate(meters, start=1):
        out = score.run(_rep_context(config, k), clusters, meter, model=config.model,
                        prompt_version=config.prompt_version)
        reps.append({s.cluster_id: s for s in out.scores})
        log.info("eval: rep %d scored %d of %d stories", k, len(out.scores), len(clusters.clusters))
    return reps


def decide(score: Score | None) -> bool:
    """In (True) or out, by "Decisions"."""
    return score is not None and score.score >= THRESHOLD and not score.excluded


def _keep_all(score: Score | None) -> bool:
    """The keep-all baseline's decision: in when scored and not excluded (threshold 0)."""
    return score is not None and not score.excluded


def _decisions(rows: Sequence[LabelRow], rep: Mapping[str, Score]) -> list[bool]:
    return [decide(rep.get(story_id(r.url))) for r in rows]


def compute_metrics(
    rows: Sequence[LabelRow], reps: Sequence[Mapping[str, Score]], excluded_ids: frozenset[str] | None
) -> ScoringMetrics:
    """The metrics over `rows` (the labels not missing) by "Metrics". Pure."""
    wanted = [r.label in ("must", "in") for r in rows]
    per_rep = [_decisions(rows, rep) for rep in reps]
    agreement = tuple((sum(d == w for d, w in zip(ds, wanted, strict=True)), len(rows)) for ds in per_rep)
    musts = [i for i, r in enumerate(rows) if r.label == "must"]
    must_include = tuple((sum(ds[i] for i in musts), len(musts)) for ds in per_rep)
    leaks: tuple[int, ...] | None = None
    if excluded_ids is not None:
        listed = [i for i, r in enumerate(rows) if r.id in excluded_ids]
        leaks = tuple(sum(ds[i] for i in listed) for ds in per_rep)
    flipped = sum(1 for i in range(len(rows)) if len({ds[i] for ds in per_rep}) > 1)
    baseline = tuple((sum(_keep_all(rep.get(story_id(r.url))) == w for r, w in zip(rows, wanted, strict=True)),
                      len(rows)) for rep in reps)
    return ScoringMetrics(agreement=agreement, must_include=must_include, excluded_leaks=leaks,
                          flips=(flipped, len(rows)), baseline_agreement=baseline)


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _git_sha() -> str:
    env = os.environ.get("GITHUB_SHA", "").strip()
    if env:
        return env
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _cost(out_dir: Path) -> dict[str, object]:
    totals: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                              "cache_creation_input_tokens": 0}
    usd, calls, estimated = 0.0, 0, 0
    path = out_dir / "cost.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            usd += float(row["usd"])
            calls += 1
            estimated += 1 if row.get("estimated") else 0
            for key in totals:
                totals[key] += int(row.get(key, 0))
    return {"usd": usd, "calls": calls, "estimated_calls": estimated, **totals}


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
    gone = dict(pages.missing(blurbs[r.id] for r in rows if r.id in blurbs))
    gone.update({r.id: "no_blurb" for r in rows if r.id not in blurbs})
    scored = [r for r in rows if r.id not in gone]
    by_label = {label: {"labels": sum(1 for r in rows if r.label == label),
                        "missing": sum(1 for r in rows if r.label == label and r.id in gone)} for label in LABELS}
    dropped = [{"rep": k, "id": r.id} for k, rep in enumerate(reps, start=1) for r in scored
               if story_id(r.url) not in rep]
    per_story: dict[str, object] | None = None
    if config.split == "dev":
        per_story = {}
        for r in scored:
            got = [rep.get(story_id(r.url)) for rep in reps]
            per_story[r.id] = {"label": r.label, "decisions": [decide(g) for g in got],
                               "scores": [None if g is None else g.score for g in got],
                               "excluded": [None if g is None else g.excluded for g in got]}
    leaks = metrics.excluded_leaks
    excluded_path = Path(config.excluded_ids_path)
    return {
        "version": RESULT_VERSION,
        "kind": "score",
        "split": config.split,
        "gate": config.split == "heldout",
        "pass": all(b.status == "pass" for b in bar_results if b.section == "scoring"),
        "model": config.model,
        "prompt_version": config.prompt_version,
        "reps": REPS,
        "now": config.now.isoformat(),
        "git_sha": _git_sha(),
        "labels_sha256": _sha256(config.labels_path),
        "manifest_sha256": _sha256(config.manifest_path),
        "bars_sha256": _sha256(config.bars_path),
        "excluded_ids_sha256": _sha256(excluded_path) if excluded_path.exists() else None,
        "counts": {"labels": len(rows), "scored": len(scored), "missing": len(rows) - len(scored),
                   "by_label": by_label},
        "missing": [{"id": i, "reason": gone[i]} for i in sorted(gone)],
        "dropped": dropped,
        "metrics": {
            "agreement": {"per_rep": [list(p) for p in metrics.agreement]},
            "must_include": {"per_rep": [list(p) for p in metrics.must_include]},
            "excluded_leaks": {"per_rep": None if leaks is None else list(leaks), "measured": leaks is not None},
            "flips": list(metrics.flips),
            "baseline_agreement": {"per_rep": None if metrics.baseline_agreement is None
                                   else [list(p) for p in metrics.baseline_agreement]},
        },
        "bars": [asdict(b) for b in bar_results],
        "cost": _cost(config.out_dir),
        "per_story": per_story,
    }


def _name_part(value: str, what: str) -> str:
    if not value or any(c in value for c in "/\\") or value.startswith(".") or any(c.isspace() for c in value):
        raise EvalError(f"{what} {value!r} can't name a result file")
    return value


def result_path(config: EvalConfig) -> Path:
    """`<results>/score-<split>-<model>-<prompt version>-<YYYYMMDDTHHMMZ>.json`, from `--now` in UTC."""
    stamp = config.now.astimezone(UTC).strftime("%Y%m%dT%H%MZ")
    model = _name_part(config.model, "model")
    prompt = _name_part(config.prompt_version, "prompt version")
    return Path(config.results_dir) / f"score-{config.split}-{model}-{prompt}-{stamp}.json"


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """Write `result` to `path` (format in "Result file"); refuse (`EvalError`) an existing file."""
    path = Path(path)
    if path.exists():
        raise EvalError(f"{path} exists; a result is never overwritten")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        raise EvalError(f"{path} exists; a result is never overwritten") from None
    return path


def check_folders(artifacts_dir: Path, out_dir: Path, results_dir: Path, replies_dir: Path | None,
                  pages_dir: Path | None) -> None:
    """Refuse an artifacts folder that could be committed or uploaded (pages.py, "Cache"), and
    `--replies` without `--pages`. Shared by `score` and `summaries` (E1b)."""
    art = Path(artifacts_dir).resolve()
    for name, other in (("--out", out_dir), ("--results", results_dir)):
        if art.is_relative_to(Path(other).resolve()):
            raise EvalError(f"--artifacts {artifacts_dir} is inside {name} {other}")
    cwd = Path.cwd().resolve()
    if art.is_relative_to(cwd) and not art.is_relative_to(cwd / "artifacts"):
        raise EvalError(f"--artifacts {artifacts_dir} is in the working tree outside artifacts/ "
                        "(only artifacts/ is git-ignored)")
    if replies_dir is not None and pages_dir is None:
        raise EvalError("--replies needs --pages: a recorded eval fetches no page")


def _check_folders(config: EvalConfig) -> None:
    check_folders(config.artifacts_dir, config.out_dir, config.results_dir, config.replies_dir, config.pages_dir)


@dataclass(frozen=True)
class _Inputs:
    all_rows: list[LabelRow]
    rows: list[LabelRow]
    bars: Bars
    excluded_ids: frozenset[str] | None
    hosts: frozenset[str]
    path: Path


def _load_inputs(config: EvalConfig) -> _Inputs:
    """Everything checked before any request; `EvalError` (exit 3) on any bad input."""
    _check_folders(config)
    try:
        all_rows, rows = _all_rows(config)
        bars = bars_mod.load_bars(config.bars_path)
        hosts = allowed_hosts(load_sources(config.sources_file))
        llm.load_prompt(config.prompt_version)
        if config.model not in load_prices(llm.PRICES_FILE).models:
            raise EvalError(f"model {config.model!r} has no price in config/prices.toml")
    except (SplitError, BarsError, MeterError) as e:
        raise EvalError(str(e)) from None
    except (OSError, ValueError) as e:
        if isinstance(e, EvalError):
            raise
        raise EvalError(f"{type(e).__name__}: {e}") from None
    excluded = load_excluded_ids(config.excluded_ids_path, all_rows)
    path = result_path(config)
    if path.exists():
        raise EvalError(f"{path} exists; a result is never overwritten")
    return _Inputs(all_rows, rows, bars, excluded, hosts, path)


def _meters(config: EvalConfig) -> list[Meter]:
    prices = load_prices(llm.PRICES_FILE)
    live: Transport | None = None
    meters = []
    for k in range(1, REPS + 1):
        transport: Transport
        if config.replies_dir is not None:
            dump = None if config.dump_dir is None else config.dump_dir / f"rep-{k}"
            transport = RecordedTransport(config.replies_dir / f"rep-{k}", dump)
        else:
            live = live or AnthropicTransport()
            transport = live
        meters.append(Meter(out_dir=config.out_dir, prices=prices, transport=transport,
                            clock=lambda: datetime.now(UTC), run_cap=config.run_cap_usd,
                            extra_cost_roots=config.month_cost_dirs))
    return meters


def run(config: EvalConfig) -> int:
    """The whole eval: check folders, load labels/manifest/bars/excluded ids, fetch blurbs
    (pages.py), score `REPS` times, compute metrics, check bars, write the result. Returns the exit
    code ("Exit codes") and prints its one stdout line."""
    try:
        inputs = _load_inputs(config)
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    try:
        blurbs = pages.fetch_blurbs(inputs.rows, inputs.hosts, Path(config.artifacts_dir),
                                    pages_dir=config.pages_dir)
        clusters = clusters_for(inputs.rows, blurbs, config.now)
        reps = run_reps(config, clusters, _meters(config))
        scored = [r for r in inputs.rows if r.id in blurbs and blurbs[r.id].ok]
        metrics = compute_metrics(scored, reps, inputs.excluded_ids)
        results = bars_mod.check_scoring(inputs.bars, metrics)
        result = build_result(config, inputs.rows, blurbs, reps, metrics, inputs.bars, results)
        path = write_result(result, inputs.path)
    except CostCapError as e:
        print(f"error: {e}")
        return EXIT_COST_CAP
    except Exception as e:  # a missing recording, a meter or transport error, anything else
        log.exception("eval: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    failing = [b.key for b in results if b.section == "scoring" and b.status != "pass"]
    if failing:
        print(f"fail {path}: {', '.join(failing)}")
        return EXIT_BAR_FAILED
    print(f"pass {path}")
    return EXIT_PASS
