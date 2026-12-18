"""The summary faithfulness eval: code check plus the Opus 5.5 judge (issue E1b; TDD section 12).

The full contract (CLI, inputs, the code check's rules, the judge, metering, result file, bars,
exit codes, tests) is pipeline/README.md, "Summary faithfulness eval (E1b)"; this docstring is its
summary. Unit tests: pipeline/tests/test_eval_faithfulness.py and test_eval_faithfulness_builder.py.
Known gaps: docs/known-limits.md, "Summary faithfulness eval".

Flow (`run`)
------------
1. Rows: `split.halves(...)` for `--split` (default `heldout`), in label-id order; `--limit`
   keeps the first `n` usable ones (a label whose text is ok), so the rows after them are neither
   missing nor summarised; `counts.labels` is still the whole split.
2. Source text (`fetch_texts`): each label's page fetched once, with `pages.fetch_blurbs`' rules
   and code (host, robots.txt, one GET, statuses, `redirected`, `MAX_PAGES`); text
   `fulltext.extract_text`. Missing: any `pages.py` reason, `paywalled`, or `thin_source` (under
   `fulltext.THIN_WORDS` words). 🆕 A paywalled page falls back to its blurb
   (`pages.meta_description`, whole), `from_rss` true, as the daily run falls back to RSS text;
   `thin_source` under `fulltext.THIN_WORDS` words, `paywalled` with no blurb. Offline
   (`--replies`) pages only from `--pages`. Cached only in
   `<artifacts>/texts.jsonl` (`{"id", "status", "reason", "text", "from_rss"}`); never under `--out`, in the
   result, or in a log line or message. Online, the getter is `get` when given (builder tests),
   else `pipeline.fetch.httpx_final_getter()`, built only when a page must be requested.
3. Summaries: `story_for(row, text, from_rss=...)` gives the `Selected` and `Body`; production
   `summarise.summarise_story` with `ctx.out_dir` = `<out>` and the model and prompt under test
   (new keyword arguments, defaults unchanged). A summary that fails twice is missing,
   `summary_failed`. 🆕 It passes `copy_check=False` (E4): summarise's verbatim-copy retry is off
   here, so the eval scores the model's first usable reply as before (its fixtures and recorded
   sets predate the check). A reply production would retry as a copy is judged as it is.
4. `code_check` on every summary (one `checks.jsonl` line each, recomputed on restart).
5. `judge.judge_summary` on every summary (one `judge.jsonl` line each, reused on restart).

🆕 Before step 1, `check_resume` reads `<out>/cost.jsonl`: a `summarise` row of another model or
prompt version, or a `judge` row of another prompt version or a model other than `judge.MODEL`, is
bad input (exit 3), with nothing under `--out` touched and nothing requested.
6. `bars.check_summaries`, `build_result`, `write_result`; the exit code.

One `Meter` (`out_dir` = `<out>`): stage `summarise` for summaries, stage `judge` for the judge;
the $1 run cap (🆕 `SummariesConfig.run_cap_usd`, set only by E4's `pick`) covers the whole eval,
the month cap is `<out>/../../` plus `--month-costs`.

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
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from pipeline import fulltext, llm, summarise
from pipeline.assemble import allowed_hosts
from pipeline.eval import bars as bars_mod
from pipeline.eval import judge, pages, split
from pipeline.eval.bars import BarResult, Bars, BarsError
from pipeline.eval.judge import JudgeCounts, Verdict
from pipeline.eval.pages import PageGetter
from pipeline.eval.scoring import (
    EXIT_BAD_INPUT,
    EXIT_BAR_FAILED,
    EXIT_COST_CAP,
    EXIT_ERROR,
    EXIT_PASS,
    IST,
    EvalError,
    SplitName,
    _git_sha,
    _name_part,
    _sha256,
    check_folders,
)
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
from pipeline.models import (
    Body,
    FullTextOutput,
    RunContext,
    Selected,
    SelectOutput,
    Source,
    SourceText,
    Summary,
    ThinOutput,
    Topic,
)
from pipeline.sources import load_sources

log = logging.getLogger("pipeline.eval.faithfulness")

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
    run_cap_usd: float = RUN_CAP_USD
    """🆕 E4: the eval's run cap, passed to its `Meter`. Only `pick` sets it (`pick.RUN_CAP_USD["summaries"]`);
    plain `summaries` keeps the meter's $1."""


@dataclass(frozen=True)
class PageText:
    """One `texts.jsonl` line: a label's page text, or why it is missing."""

    id: str
    status: str  # "ok" or "missing"
    reason: str | None
    text: str | None
    from_rss: bool = False  # the text is a paywalled page's blurb, standing in for RSS text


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


STAGES: tuple[str, ...] = ("summarise", "judge")
"""The `cost.by_stage` keys, always both (a stage with no call shows 0 calls and $0)."""


def config_from(args: argparse.Namespace) -> SummariesConfig:
    """The parsed `summaries` arguments; `EvalError` on a bad `--now` or `--limit`."""
    try:
        now = datetime.fromisoformat(args.now)
    except ValueError:
        raise EvalError(f"--now {args.now!r} is not an ISO time") from None
    if now.tzinfo is None:
        raise EvalError(f"--now {args.now!r} has no offset")
    if args.limit is not None and args.limit < 1:
        raise EvalError(f"--limit {args.limit} is under 1")
    out = Path(args.out)
    artifacts = Path(args.artifacts) if args.artifacts else Path("artifacts") / "eval" / out.name
    return SummariesConfig(
        now=now, out_dir=out, split=args.split, model=args.model or llm.MODEL,
        prompt_version=args.prompt or summarise.PROMPT_VERSION,
        judge_prompt_version=args.judge_prompt or judge.PROMPT_VERSION,
        labels_path=Path(args.labels), manifest_path=Path(args.manifest), bars_path=Path(args.bars),
        results_dir=Path(args.results), artifacts_dir=artifacts, sources_file=Path(args.sources),
        limit=args.limit, replies_dir=Path(args.replies) if args.replies else None,
        pages_dir=Path(args.pages) if args.pages else None,
        dump_dir=Path(args.dump_requests) if args.dump_requests else None,
        month_cost_dirs=tuple(Path(d) for d in args.month_costs),
    )


# --- source text ------------------------------------------------------------------------------------


def _missing(label_id: str, reason: str) -> PageText:
    return PageText(id=label_id, status="missing", reason=reason, text=None)


def page_text(label_id: str, html: str) -> PageText:
    """One page's outcome from its HTML. A paywalled page falls back to its blurb
    (`pages.meta_description`, whole) as production falls back to RSS text: ok with `from_rss`
    true, `thin_source` under `fulltext.THIN_WORDS` words, `paywalled` with no blurb. A free page:
    `thin_source` under `fulltext.THIN_WORDS` words of `fulltext.extract_text`, else ok with that
    text. Pure."""
    if fulltext.paywalled(html):
        blurb = pages.meta_description(html)
        if not blurb:
            return _missing(label_id, "paywalled")
        if fulltext.word_count(blurb) < fulltext.THIN_WORDS:
            return _missing(label_id, "thin_source")
        return PageText(id=label_id, status="ok", reason=None, text=blurb, from_rss=True)
    text = fulltext.extract_text(html)
    if fulltext.word_count(text) < fulltext.THIN_WORDS:
        return _missing(label_id, "thin_source")
    return PageText(id=label_id, status="ok", reason=None, text=text)


def _read_texts(path: Path) -> dict[str, PageText]:
    """The cached outcomes, first per id. A line that isn't a cache line raises ValueError
    (naming the line, never its text)."""
    cached: dict[str, PageText] = {}
    if not path.exists():
        return cached
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            label_id, status, reason, text = obj["id"], obj["status"], obj["reason"], obj["text"]
            rss = obj.get("from_rss", False)
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ValueError(f"{path} line {number}: not a cache line ({type(e).__name__})") from None
        if not isinstance(label_id, str) or not isinstance(rss, bool):
            raise ValueError(f"{path} line {number}: not a cache line")
        if status == "ok" and isinstance(text, str) and text and reason is None:
            cached.setdefault(label_id, PageText(id=label_id, status="ok", reason=None, text=text, from_rss=rss))
        elif status == "missing" and isinstance(reason, str) and reason and text is None:
            cached.setdefault(label_id, _missing(label_id, reason))
        else:
            raise ValueError(f"{path} line {number}: not a cache line")
    return cached


def fetch_texts(rows: Sequence[LabelRow], config: SummariesConfig, *,
                get: PageGetter | None = None) -> dict[str, PageText]:
    """Each row's page text by label id, fetched or read from the cache (see the module docstring).
    `get` is the page getter for online runs (builder tests pass a fake; default built lazily)."""
    hosts = allowed_hosts(load_sources(config.sources_file))
    artifacts = Path(config.artifacts_dir)
    cache = artifacts / TEXTS_FILE
    cached = _read_texts(cache)
    online = pages._Online(get)
    out: dict[str, PageText] = {}
    for row in sorted(rows, key=lambda r: r.id):
        if row.id in out:
            continue
        if row.id in cached:
            out[row.id] = cached[row.id]
            continue
        if pages._host(row.url) not in hosts:
            got = _missing(row.id, "host_not_allowed")
        elif config.pages_dir is not None:
            page = Path(config.pages_dir) / f"{row.id}.html"
            got = page_text(row.id, page.read_text(encoding="utf-8", errors="replace")) if page.is_file() \
                else _missing(row.id, "no_page_file")
        elif config.replies_dir is not None:
            got = _missing(row.id, "no_page_file")  # a recorded eval never fetches (also refused at input)
        else:
            html, reason = online.page(row)
            got = page_text(row.id, html) if html is not None else _missing(row.id, reason or "network")
        artifacts.mkdir(parents=True, exist_ok=True)
        with cache.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(got), ensure_ascii=False) + "\n")
        out[row.id] = got
    gone = sum(1 for t in out.values() if t.status != "ok")
    log.info("eval texts: %d of %d labels have source text (%d from the cache, %d page requests), %d missing",
             len(out) - gone, len(out), sum(1 for i in out if i in cached), online.requests, gone)
    return out


def story_for(row: LabelRow, text: str, *, from_rss: bool = False) -> tuple[Selected, Body]:
    """The `Selected` and `Body` that production summarise is given for one label. `from_rss`
    marks the text as a paywalled page's blurb, as production marks a story from RSS text."""
    sid = story_id(row.url)
    topic = cast(Topic, row.topic.capitalize())
    selected = Selected(cluster_id=sid, story_id=sid, topic=topic, score=0, is_update=False,
                        sources=[Source(name=row.source, url=row.url)])
    body = Body(story_id=sid, text=text, from_rss=from_rss,
                sources=[SourceText(name=row.source, url=row.url, text=text, from_rss=from_rss)])
    return selected, body


# --- the code check -----------------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def _strip_possessive(word: str) -> str:
    for tail in ("'s", "’s"):
        if word.endswith(tail) and len(word) > len(tail):
            return word[: -len(tail)]
    return word


def source_words(text: str) -> frozenset[str]:
    """The source's whole words, lower-cased: each word as written, without a trailing `'s`/`’s`,
    and each part of a hyphenated word (so "pune-based" supports "Pune"). Pure."""
    found: set[str] = set()
    for m in _WORD.finditer(text):
        word = m.group(0).lower()
        bare = _strip_possessive(word)
        found.update((word, bare, *bare.split("-")))
    return frozenset(found)


def capitalised_words(text: str) -> list[str]:
    """The capitalised words of `text` (first letter upper case), trailing `'s`/`’s` removed, as
    written, in order. Pure."""
    out = []
    for m in _WORD.finditer(text):
        word = _strip_possessive(m.group(0))
        if word[:1].isupper():
            out.append(word)
    return out


def code_check(summary: Summary, body: Body) -> CodeCheck:
    """The code fact-check of one summary against its source text (see the module docstring)."""
    supported = source_words(body.text)
    seen: set[str] = set()
    names: list[str] = []
    dates: list[str] = []
    for text in (summary.headline, summary.summary, summary.why or ""):
        for word in capitalised_words(text):
            key = word.lower()
            if key in seen:
                continue
            seen.add(key)
            if key in supported:
                continue
            (dates if key in MONTHS or key in WEEKDAYS else names).append(word)
    return CodeCheck(story_id=summary.story_id,
                     unsupported_numbers=tuple(summarise.unsupported_numbers(summary, body.text)),
                     unsupported_names=tuple(names), unsupported_dates=tuple(dates))


def compute_metrics(checks: Sequence[CodeCheck], verdicts: Sequence[Verdict]) -> SummariesMetrics:
    """The counts behind every bar: code-check totals over every summary, judge totals over the
    judged ones. Pure."""
    return SummariesMetrics(
        summarised=len(checks),
        unsupported_numbers=sum(len(c.unsupported_numbers) for c in checks),
        summaries_with_unsupported_numbers=sum(1 for c in checks if c.unsupported_numbers),
        unsupported_names=sum(len(c.unsupported_names) for c in checks),
        unsupported_dates=sum(len(c.unsupported_dates) for c in checks),
        judge=judge.count(verdicts),
    )


# --- result ---------------------------------------------------------------------------------------------


def _cost(out_dir: Path) -> dict[str, object]:
    """Sums of `<out>/cost.jsonl`: overall, and `by_stage` (`calls`, `usd`) for every stage in `STAGES`."""
    totals: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                              "cache_creation_input_tokens": 0}
    usd, calls, estimated = 0.0, 0, 0
    by_stage: dict[str, dict[str, float | int]] = {stage: {"calls": 0, "usd": 0.0} for stage in STAGES}
    path = Path(out_dir) / "cost.jsonl"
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
            stage = by_stage.setdefault(str(row["stage"]), {"calls": 0, "usd": 0.0})
            stage["calls"] = int(stage["calls"]) + 1
            stage["usd"] = float(stage["usd"]) + float(row["usd"])
    return {"usd": usd, "calls": calls, "estimated_calls": estimated, **totals, "by_stage": by_stage}


def _metrics_dict(m: SummariesMetrics) -> dict[str, object]:
    return {
        "unsupported_numbers": m.unsupported_numbers,
        "unsupported_names": m.unsupported_names,
        "unsupported_dates": m.unsupported_dates,
        "summaries_with_unsupported_numbers": m.summaries_with_unsupported_numbers,
        "invented_facts": m.judge.invented_facts,
        "minor_issues": m.judge.minor_issues,
        "grades": {item: dict(g) for item, g in m.judge.grades.items()},
        "by_kind": {kind: dict(v) for kind, v in m.judge.by_kind.items()},
    }


def judge_prompt_path(config: SummariesConfig) -> Path:
    return judge.PROMPTS_DIR / f"{config.judge_prompt_version}.md"


def judge_calibrated(config: SummariesConfig) -> bool:
    """🆕 E3: True only when `config.results_dir` (default `eval/results/`, the committed results)
    holds a passing `calibration-*.json` result for exactly this judge: `judge.MODEL`, the judge
    prompt version, the SHA-256 of that rubric file's current bytes, and `judge.EFFORT`
    (`calibration.calibrated`), whose `grades_sha256` and `verdicts_sha256` match the committed
    grades and verdicts files at their default paths (from the working folder). Any change to one
    of the four makes it false again (G6)."""
    from pipeline.eval import calibration  # calibration imports this module

    path = judge_prompt_path(config)
    if not path.is_file():
        return False
    return calibration.calibrated(config.results_dir, model=judge.MODEL, prompt_version=config.judge_prompt_version,
                                  prompt_sha256=_sha256(path), effort=judge.EFFORT)


def build_result(config: SummariesConfig, metrics: SummariesMetrics, bars: Sequence[object],
                 extra: Mapping[str, object]) -> dict[str, object]:
    """The result file's content (pipeline/README.md, "Result file"): ids, counts, hashes only.

    `bars` are the `BarResult`s of `bars.check_summaries`; `extra` holds `counts`, `missing`,
    `unjudged` and `per_story`, as built by `run`. Reads `<out>/cost.jsonl` and hashes the inputs."""
    results = [cast(BarResult, b) for b in bars]
    return {
        "version": RESULT_VERSION,
        "kind": "summaries",
        "split": config.split,
        "gate": config.split == "heldout",
        "pass": all(b.status == "pass" for b in results if b.section == "summaries"),
        "model": config.model,
        "prompt_version": config.prompt_version,
        "judge_model": judge.MODEL,
        "judge_prompt_version": config.judge_prompt_version,
        "judge_calibrated": judge_calibrated(config),
        "limit": config.limit,
        "now": config.now.isoformat(),
        "git_sha": _git_sha(),
        "labels_sha256": _sha256(config.labels_path),
        "manifest_sha256": _sha256(config.manifest_path),
        "bars_sha256": _sha256(config.bars_path),
        "judge_prompt_sha256": _sha256(judge_prompt_path(config)),
        "counts": extra["counts"],
        "missing": extra["missing"],
        "unjudged": extra["unjudged"],
        "from_blurb": extra.get("from_blurb", {"summarised": 0, "judged": 0, "story_ids": []}),
        "metrics": _metrics_dict(metrics),
        "bars": [asdict(b) for b in results],
        "cost": _cost(config.out_dir),
        "per_story": extra.get("per_story"),
    }


def result_path(config: SummariesConfig) -> Path:
    """`<results>/summaries-<split>-<model>-<prompt>-<YYYYMMDDTHHMMZ of --now>.json`."""
    stamp = config.now.astimezone(UTC).strftime("%Y%m%dT%H%MZ")
    model = _name_part(config.model, "model")
    prompt = _name_part(config.prompt_version, "prompt version")
    return Path(config.results_dir) / f"summaries-{config.split}-{model}-{prompt}-{stamp}.json"


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """Write the result; refuses to overwrite an existing file."""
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


# --- the run --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Inputs:
    rows: list[LabelRow]
    bars: Bars
    prompt: llm.Prompt
    judge_prompt: llm.Prompt
    judge_schema: dict[str, object]
    path: Path


def check_resume(config: SummariesConfig) -> None:
    """Refuse (`EvalError`, exit 3) an `--out` whose `cost.jsonl` records calls of another summary model,
    summary prompt or judge prompt (or another judge model), so two runs' lines are never mixed. Reads only."""
    path = Path(config.out_dir) / "cost.jsonl"
    if not path.exists():
        return
    expected = {"summarise": {"model": config.model, "prompt_version": config.prompt_version},
                "judge": {"model": judge.MODEL, "prompt_version": config.judge_prompt_version}}
    what = {("summarise", "model"): "summary model", ("summarise", "prompt_version"): "summary prompt",
            ("judge", "model"): "judge model", ("judge", "prompt_version"): "judge prompt"}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            raise EvalError(f"{path} line {n} is not JSON; use a new --out") from None
        stage = row.get("stage") if isinstance(row, dict) else None
        if stage not in expected:
            continue
        for key, want in expected[stage].items():
            if row.get(key) != want:
                raise EvalError(f"--out {config.out_dir} holds an earlier run with another {what[stage, key]} "
                                f"({row.get(key)!r}, not {want!r}); use a new --out")


def _load_inputs(config: SummariesConfig) -> _Inputs:
    """Everything checked before any request; `EvalError` (exit 3) on any bad input."""
    check_folders(config.artifacts_dir, config.out_dir, config.results_dir, config.replies_dir, config.pages_dir)
    if config.limit is not None and config.limit < 1:
        raise EvalError(f"--limit {config.limit} is under 1")
    try:
        labels = split.load_labels(config.labels_path)
        dev, held = split.halves(labels, split.load_heldout_ids(config.manifest_path))
        rows = sorted(held if config.split == "heldout" else dev, key=lambda r: r.id)
        bars = bars_mod.load_bars(config.bars_path)
        allowed_hosts(load_sources(config.sources_file))
        prompt = llm.load_prompt(config.prompt_version)
        judge_prompt = judge.load_prompt(config.judge_prompt_version)
        judge_schema = llm.load_schema(judge.REPLY_SCHEMA)
        priced = load_prices(llm.PRICES_FILE).models
        for model in (config.model, judge.MODEL):
            if model not in priced:
                raise EvalError(f"model {model!r} has no price in config/prices.toml")
        check_resume(config)
    except (SplitError, BarsError, MeterError) as e:
        raise EvalError(str(e)) from None
    except (OSError, ValueError) as e:
        if isinstance(e, EvalError):
            raise
        raise EvalError(f"{type(e).__name__}: {e}") from None
    path = result_path(config)
    if path.exists():
        raise EvalError(f"{path} exists; a result is never overwritten")
    return _Inputs(rows, bars, prompt, judge_prompt, judge_schema, path)


def _meter(config: SummariesConfig) -> Meter:
    transport: Transport
    if config.replies_dir is not None:
        transport = RecordedTransport(Path(config.replies_dir), config.dump_dir)
    else:
        transport = AnthropicTransport()
    return Meter(out_dir=config.out_dir, prices=load_prices(llm.PRICES_FILE), transport=transport,
                 clock=lambda: datetime.now(UTC), run_cap=config.run_cap_usd,
                 extra_cost_roots=config.month_cost_dirs)


def _context(config: SummariesConfig) -> RunContext:
    return RunContext(
        now=config.now, edition_date=config.now.astimezone(IST).date(), edition_version=1,
        feeds_dir=config.out_dir, editions_dir=None, replies_dir=config.replies_dir,
        sources_file=config.sources_file, dump_dir=config.dump_dir, out_dir=config.out_dir,
        month_cost_dirs=config.month_cost_dirs,
    )


def _verdict_line(v: Verdict) -> dict[str, object]:
    return {"story_id": v.story_id, "groundedness": v.groundedness, "faithfulness": v.faithfulness,
            "issues": [asdict(i) for i in v.issues]}


def read_verdicts(path: Path) -> dict[str, Verdict]:
    """`judge.jsonl`'s verdicts, first line per story id (the resume state)."""
    done: dict[str, Verdict] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        issues = tuple(judge.Issue(item=i["item"], kind=i["kind"], severity=i["severity"], field=i["field"],
                                   claim=i["claim"]) for i in obj["issues"])
        done.setdefault(obj["story_id"], Verdict(story_id=obj["story_id"], groundedness=obj["groundedness"],
                                                 faithfulness=obj["faithfulness"], issues=issues))
    return done


def _append(path: Path, row: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _per_story(row: LabelRow, check: CodeCheck, verdict: Verdict | None) -> dict[str, object]:
    """One dev story's detail: counts, grades and issue labels; never a claim or any text."""
    return {
        "label_id": row.id,
        "unsupported_numbers": len(check.unsupported_numbers),
        "unsupported_names": len(check.unsupported_names),
        "unsupported_dates": len(check.unsupported_dates),
        "groundedness": None if verdict is None else verdict.groundedness,
        "faithfulness": None if verdict is None else verdict.faithfulness,
        "issues": [] if verdict is None else [
            {"item": i.item, "kind": i.kind, "severity": i.severity, "field": i.field} for i in verdict.issues],
    }


def run(config: SummariesConfig) -> int:
    """The whole eval; returns the exit code and prints one line (see the module docstring)."""
    try:
        inputs = _load_inputs(config)
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    try:
        texts = fetch_texts(inputs.rows, config)
        usable = [r for r in inputs.rows if texts[r.id].status == "ok"]
        if config.limit is not None:
            usable = usable[:config.limit]
        missing = {r.id: str(texts[r.id].reason) for r in inputs.rows if texts[r.id].status != "ok"}
        meter = _meter(config)
        ctx = _context(config)
        judge_file = Path(config.out_dir) / "judge.jsonl"
        done = read_verdicts(judge_file)
        checks: list[CodeCheck] = []
        verdicts: list[Verdict] = []
        unjudged: list[str] = []
        per_story: dict[str, object] = {}
        blurb_ids: list[str] = []
        blurb_judged = 0
        for row in usable:
            text = texts[row.id].text
            assert text is not None
            selected, body = story_for(row, text, from_rss=texts[row.id].from_rss)
            sid = selected.story_id
            out = summarise.run(ctx, SelectOutput(stories=[selected]), FullTextOutput(bodies=[body]),
                                ThinOutput(kept=[sid], thin=[]), meter, model=config.model,
                                prompt_version=config.prompt_version, copy_check=False)
            if not out.summaries:
                missing[row.id] = "summary_failed"
                continue
            summary = out.summaries[0]
            check = code_check(summary, body)
            checks.append(check)
            verdict = done.get(sid)
            if verdict is None:
                verdict = judge.judge_summary(meter, summary, body, inputs.judge_prompt, inputs.judge_schema)
                if verdict is not None:
                    _append(judge_file, _verdict_line(verdict))
                    done[sid] = verdict
            if verdict is None:
                unjudged.append(sid)
            else:
                verdicts.append(verdict)
            if body.from_rss:
                blurb_ids.append(sid)
                blurb_judged += verdict is not None
            if config.split == "dev":
                per_story[sid] = _per_story(row, check, verdict)
        # Pure, so recomputed in full on every run (a restart rewrites it).
        Path(config.out_dir).mkdir(parents=True, exist_ok=True)
        (Path(config.out_dir) / "checks.jsonl").write_text(
            "".join(json.dumps(asdict(c)) + "\n" for c in checks), encoding="utf-8")
        metrics = compute_metrics(checks, verdicts)
        results = bars_mod.check_summaries(inputs.bars, metrics)
        extra = {
            "counts": {"labels": len(inputs.rows), "missing": len(missing), "summarised": len(checks),
                       "judged": len(verdicts), "unjudged": len(unjudged)},
            "missing": [{"id": i, "reason": missing[i]} for i in sorted(missing)],
            "unjudged": unjudged,
            "from_blurb": {"summarised": len(blurb_ids), "judged": blurb_judged, "story_ids": blurb_ids},
            "per_story": per_story if config.split == "dev" else None,
        }
        result = build_result(config, metrics, results, extra)
        path = write_result(result, inputs.path)
    except CostCapError as e:
        print(f"error: {e}")
        return EXIT_COST_CAP
    except Exception as e:  # a missing recording, a meter or transport error, anything else
        log.exception("eval: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    failing = [b.key for b in results if b.section == "summaries" and b.status != "pass"]
    log.info("eval: %d summarised, %d judged, %d unjudged, %d missing", len(checks), len(verdicts),
             len(unjudged), len(missing))
    if failing:
        print(f"fail {path}: {', '.join(failing)}")
        return EXIT_BAR_FAILED
    print(f"pass {path}")
    return EXIT_PASS
