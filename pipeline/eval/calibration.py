"""Judge calibration: his 20 grades against the Opus 5.5 judge's (issue E3; TDD section 12).

The full contract (flow, bundle, desk, import, agreement rule, result file, exit codes, cost, the
dev-run.yml change, tests) is pipeline/README.md, "Judge calibration (E3)"; this docstring is its
summary. His four decisions (card, 11 Dec, "Yes, all four"; docs/decisions.md): `RUN_CAP_USD` $1.50
for `calibration-bundle` only; agreement = major issues only (`agrees`, rule `major_issues_match`: for
both items, judge `fail` iff his `fail`; his card, 13 Dec, "Judge gates major issues only", superseding
both grades equal, still counted as `exact_agreed` by `agrees_exactly`); his grades at `GRADES_PATH`
(protected); `HOSTS` every dev-half article host (The Hindu, Mint, BBC, Ars; card 11 Dec, "Yes, both
fixes", superseding Hindu and Mint only), a hard limit read at call time (`--hosts` may only
narrow it; `load_bundle` refuses any item or manifest host off it). A paywalled page is summarised
and judged from its blurb (`faithfulness.page_text`); the manifest lists those items in `from_blurb`.
Unit tests: pipeline/tests/test_eval_calibration.py
and test_eval_calibration_builder.py. Known gaps: docs/known-limits.md, "Judge calibration".

Commands (pipeline/eval/__main__.py)
------------------------------------
- `calibration-bundle` (`run_bundle`; dev-run only, target `calibration`): the dev half's rows on
  `HOSTS`, in label-id order; for each usable one, production `summarise.run` (`llm.MODEL`,
  `summarise.PROMPT_VERSION`; 🆕 `copy_check=False`, E4, so a copy reaches this guard as before),
  the article-text guard (any `datawriter.WINDOW_WORDS`-word window of the source in the summary
  drops the item, before the judge call), then `judge.judge_summary`;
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
- `calibrate` (`run_calibrate`; pure): `agrees` per graded summary (for both items, judge `fail`
  iff his `fail`), `compute_metrics`, `bars.check_judge`, the result file
  `eval/results/calibration-<judge prompt>-<YYYYMMDDTHHMMZ>.json`.

Exit codes
----------
As E1a/E1b (`scoring.EXIT_*`): 0 pass / complete; 8 result or bundle written but a bar fails or the
set is short (the thread stops and reports; next is his card); 2 cost cap (bundle only); 3 bad
input, nothing requested or written; 1 anything else. One stdout line per command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pipeline import datawriter, llm, meter, summarise
from pipeline.assemble import allowed_hosts
from pipeline.eval import bars as bars_mod
from pipeline.eval import faithfulness, judge, leak, pages, split
from pipeline.eval.bars import BarResult, Bars, BarsError
from pipeline.eval.judge import GRADES, ITEMS, KINDS, SEVERITIES, Field, Grade, Item, Severity
from pipeline.eval.scoring import (
    EXIT_BAD_INPUT,
    EXIT_BAR_FAILED,
    EXIT_COST_CAP,
    EXIT_ERROR,
    EXIT_PASS,
    EvalError,
    _git_sha,
    _name_part,
    check_folders,
)
from pipeline.eval.split import LabelRow, SplitError
from pipeline.ids import story_id as story_id_of
from pipeline.meter import AnthropicTransport, CostCapError, Meter, MeterError, RecordedTransport, Transport
from pipeline.models import FullTextOutput, SelectOutput, Summary, ThinOutput
from pipeline.sources import load_sources

log = logging.getLogger("pipeline.eval.calibration")

__all__ = [
    "BUNDLE_COUNT", "GRADES_PATH", "HOSTS", "RUN_CAP_USD", "VERDICTS_DIR", "Bundle", "BundleItem",
    "CalibrationMetrics", "DeskItem", "OwnerGrade", "StrippedVerdict", "agrees", "agrees_exactly", "build_result",
    "calibrated", "compute_metrics", "load_bundle", "pick_rows", "result_path", "run_bundle",
    "run_calibrate", "run_desk", "run_import", "summary_sha256", "verdicts_path", "write_result",
]

HOSTS: tuple[str, ...] = ("www.thehindu.com", "www.livemint.com", "www.bbc.co.uk", "arstechnica.com")
"""Every dev-half article host (Locked 11 Dec, "Yes, both fixes"): a hard limit read at call time.
`--hosts` may only narrow it (tests patch it to synthetic `.test` hosts). A BBC or Ars page the
desk can't fetch again is skipped there for a spare."""

BUNDLE_COUNT = 22
"""[choice] The desk's 20 (`judge.calibration_grades` in bars.yaml) plus 2 spares."""

RUN_CAP_USD: float = 1.50
"""The meter's run cap for `calibration-bundle` only: $1.50 (his card, 11 Dec, "Yes, all four";
docs/decisions.md). About $1.12 [guess] is needed, over the $1 cap the daily run, `score` and
`summaries` keep (`meter.RUN_CAP_USD`); the month cap ($15) is unchanged."""

GRADES_PATH = Path("config/testset/calibration_grades.jsonl")
"""His grades: protected (G4), changed only under his approved-by-owner label (his card, 11 Dec)."""

VERDICTS_DIR = Path("pipeline/eval/calibration")
"""The judge's stripped verdicts, `verdicts-<judge prompt>.jsonl` (not protected; tied to the run's
printed SHA-256)."""

BUNDLE_FILES: tuple[str, ...] = ("manifest.json", "summaries.jsonl", "verdicts.jsonl")
RESULT_VERSION = 1
BUNDLE_VERSION = 1
SEED_VERSION = 1
RULE = "major_issues_match"
"""🆕 The agreement rule (Kirushanth's card, 13 Dec, "Judge gates major issues only"); a result
written under any other rule (the old `both_items_equal`) never calibrates the judge."""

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
    per_item_agreed: Mapping[Item, int]  # that item's fail against not-fail, as `agrees`
    tables: Mapping[Item, Mapping[Grade, Mapping[Grade, int]]]  # his grade -> judge's grade -> n
    owner_grades: Mapping[Item, Mapping[Grade, int]]
    judge_grades: Mapping[Item, Mapping[Grade, int]]
    lenient_agreed: int
    exact_agreed: int  # both items equal on the full scale (`agrees_exactly`, the superseded rule)
    disagreements: tuple[tuple[str, tuple[Item, ...]], ...]  # (story id, items whose fail differs)


FIELDS: tuple[Field, ...] = ("headline", "summary", "why")
VERDICT_KEYS: frozenset[str] = frozenset({
    "story_id", "summary_sha256", "judge_model", "judge_prompt_version", "judge_prompt_sha256", "judge_effort",
    "groundedness", "faithfulness", "issues"})
ISSUE_KEYS: frozenset[str] = frozenset({"item", "kind", "severity", "field"})
JUDGE_FIELDS: tuple[str, ...] = ("judge_model", "judge_prompt_version", "judge_prompt_sha256", "judge_effort")
ITEM_KEYS: frozenset[str] = frozenset({"label_id", "story_id", "text_sha256", "text_words", "summary_sha256"})
SUMMARY_KEYS: frozenset[str] = frozenset({"story_id", "headline", "summary", "why"})
GRADE_KEYS: frozenset[str] = frozenset({"story_id", "label_id", "summary_sha256", "groundedness", "faithfulness"})
SEED_ITEM_KEYS: frozenset[str] = frozenset({
    "item", "label_id", "story_id", "summary_sha256", "source_name", "source_url", "title", "source_text",
    "headline", "summary", "why"})
MANIFEST_KEYS: frozenset[str] = frozenset({
    "version", "kind", "complete", "now", "git_sha", "summary_model", "summary_prompt_version",
    "summary_prompt_sha256", "judge_model", "judge_prompt_version", "judge_prompt_sha256", "judge_effort",
    "judge_max_tokens", "labels_sha256", "manifest_sha256", "hosts", "count", "items", "missing", "unjudged",
    "dropped_article_text", "verdicts_sha256", "cost", "from_blurb"})
REPO_ROOT = Path(__file__).resolve().parents[2]
"""The checkout this code runs from: the desk seed (article text) is never written inside it,
except under its git-ignored `artifacts/`."""


# --- small pure units ---------------------------------------------------------------------------------


def pick_rows(dev_rows: Sequence[LabelRow], heldout_ids: frozenset[str],
              hosts: Sequence[str]) -> tuple[LabelRow, ...]:
    """The candidate rows: dev rows (never one in `heldout_ids`) whose URL host is in `hosts`,
    in label-id order."""
    wanted = set(hosts)
    return tuple(sorted((r for r in dev_rows if r.id not in heldout_ids and pages._host(r.url) in wanted),
                        key=lambda r: r.id))


def summary_sha256(headline: str, summary: str, why: str | None) -> str:
    """SHA-256 of `json.dumps({"headline", "summary", "why"}, sort_keys=True,
    separators=(",", ":"), ensure_ascii=False)` in UTF-8."""
    text = json.dumps({"headline": headline, "summary": summary, "why": why}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha_bytes(Path(path).read_bytes())


def _no_repeats(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"key {key!r} repeats")
        out[key] = value
    return out


def _no_constant(name: str) -> object:
    raise ValueError(f"{name} is not JSON")


def strict_json(text: str) -> object:
    """`json.loads` refusing repeated keys and NaN/Infinity (ValueError)."""
    return json.loads(text, object_pairs_hook=_no_repeats, parse_constant=_no_constant)


def _obj(text: str, where: str) -> dict[str, object]:
    """One strict JSON object; `EvalError` naming `where` (never quoting the text)."""
    try:
        value = strict_json(text)
    except ValueError as e:
        msg = str(e) if "repeats" in str(e) else type(e).__name__
        raise EvalError(f"{where}: not a JSON object ({msg})") from None
    if not isinstance(value, dict):
        raise EvalError(f"{where}: not a JSON object")
    return value


def _jsonl(path: Path, data: bytes | None = None) -> list[dict[str, object]]:
    """Every non-blank line of a JSONL file as a strict JSON object."""
    raw = Path(path).read_bytes() if data is None else data
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise EvalError(f"{path}: not UTF-8") from None
    return [_obj(line, f"{path} line {n}") for n, line in enumerate(text.splitlines(), start=1) if line.strip()]


def _str(obj: Mapping[str, object], key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value:
        raise EvalError(f"{where}: {key} is not a non-empty string")
    return value


def _grade(value: object, where: str) -> Grade:
    if value not in GRADES:
        raise EvalError(f"{where}: grade is not one of pass, minor, fail")
    return value


def _keys(obj: Mapping[str, object], want: frozenset[str], where: str) -> None:
    if set(obj) != want:
        extra, missing = sorted(set(obj) - want), sorted(want - set(obj))
        raise EvalError(f"{where}: keys differ from the contract (extra {extra}, missing {missing})")


def _grade_for(issues: Sequence[StrippedIssue], item: Item) -> Grade:
    severities = {i.severity for i in issues if i.item == item}
    if "major" in severities:
        return "fail"
    return "minor" if severities else "pass"


def parse_verdict(obj: Mapping[str, object], where: str) -> StrippedVerdict:
    """One stripped verdict line, checked by `judge.parse_reply`'s kind and grade rules; `EvalError`."""
    _keys(obj, VERDICT_KEYS, where)
    raw_issues = obj["issues"]
    if not isinstance(raw_issues, list):
        raise EvalError(f"{where}: issues is not a list")
    issues: list[StrippedIssue] = []
    for n, raw in enumerate(raw_issues):
        at = f"{where} issue {n}"
        if not isinstance(raw, dict):
            raise EvalError(f"{at}: not an object")
        _keys(raw, ISSUE_KEYS, at)
        item, kind, severity, field = raw["item"], raw["kind"], raw["severity"], raw["field"]
        if item not in ITEMS:
            raise EvalError(f"{at}: item is not groundedness or faithfulness")
        if kind not in KINDS[cast(Item, item)]:
            raise EvalError(f"{at}: kind does not belong to its item")
        if severity not in SEVERITIES:
            raise EvalError(f"{at}: severity is not major or minor")
        if field not in FIELDS:
            raise EvalError(f"{at}: field is not headline, summary or why")
        issues.append(StrippedIssue(item=cast(Item, item), kind=str(kind), severity=cast(Severity, severity),
                                    field=cast(Field, field)))
    grades = {item: _grade(obj[item], f"{where} {item}") for item in ITEMS}
    for item in ITEMS:
        if grades[item] != _grade_for(issues, item):
            raise EvalError(f"{where}: {item} grade does not match its issues")
    return StrippedVerdict(
        story_id=_str(obj, "story_id", where), summary_sha256=_str(obj, "summary_sha256", where),
        judge_model=_str(obj, "judge_model", where), judge_prompt_version=_str(obj, "judge_prompt_version", where),
        judge_prompt_sha256=_str(obj, "judge_prompt_sha256", where), judge_effort=_str(obj, "judge_effort", where),
        groundedness=grades["groundedness"], faithfulness=grades["faithfulness"], issues=tuple(issues))


def _verdict_dict(v: StrippedVerdict) -> dict[str, object]:
    return {"story_id": v.story_id, "summary_sha256": v.summary_sha256, "judge_model": v.judge_model,
            "judge_prompt_version": v.judge_prompt_version, "judge_prompt_sha256": v.judge_prompt_sha256,
            "judge_effort": v.judge_effort, "groundedness": v.groundedness, "faithfulness": v.faithfulness,
            "issues": [asdict(i) for i in v.issues]}


def _line(obj: Mapping[str, object]) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n"


def _parse_now(value: str) -> datetime:
    try:
        now = datetime.fromisoformat(value)
    except ValueError:
        raise EvalError(f"--now {value!r} is not an ISO time") from None
    if now.tzinfo is None:
        raise EvalError(f"--now {value!r} has no offset")
    return now


# --- the bundle checks --------------------------------------------------------------------------------


def _bundle_files(path: Path, need_verdicts: bool) -> None:
    """Only the three files, no symlinks, each a regular file under `datawriter.MAX_FILE_BYTES`.
    Uses `lstat` only, so `verdicts.jsonl` is never opened here."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise EvalError(f"{path}: the bundle is not a folder")
    names = sorted(os.listdir(path))
    for name in names:
        if name not in BUNDLE_FILES:
            raise EvalError(f"{path}: holds {name!r}, not one of the bundle's three files")
        st = os.lstat(path / name)
        if stat.S_ISLNK(st.st_mode):
            raise EvalError(f"{path / name}: is a symlink")
        if not stat.S_ISREG(st.st_mode):
            raise EvalError(f"{path / name}: is not a regular file")
        if st.st_size > datawriter.MAX_FILE_BYTES:
            raise EvalError(f"{path / name}: over {datawriter.MAX_FILE_BYTES} bytes")
    required = BUNDLE_FILES if need_verdicts else BUNDLE_FILES[:2]
    for name in required:
        if name not in names:
            raise EvalError(f"{path}: {name} is missing")


def _prompt_sha(prompts_dir: Path, version: str, what: str) -> str:
    _name_part(version, what)
    path = Path(prompts_dir) / f"{version}.md"
    if not path.is_file():
        raise EvalError(f"{what} {version!r} has no file {path}")
    return _sha_file(path)


def load_bundle(path: Path, *, need_verdicts: bool, labels_path: Path, manifest_path: Path) -> Bundle:
    """Check an unzipped bundle by the rules in pipeline/README.md ("calibration-desk" step 1, and
    "calibration-import"); `scoring.EvalError` naming the file and rule, never quoting a summary.
    With `need_verdicts=False`, `verdicts.jsonl` is never opened."""
    path = Path(path)
    _bundle_files(path, need_verdicts)
    mpath = path / "manifest.json"
    mbytes = mpath.read_bytes()
    try:
        mtext = mbytes.decode("utf-8")
    except UnicodeDecodeError:
        raise EvalError(f"{mpath}: not UTF-8") from None
    m = _obj(mtext, str(mpath))
    _keys(m, MANIFEST_KEYS, str(mpath))
    if m["version"] != BUNDLE_VERSION or m["kind"] != "calibration-bundle":
        raise EvalError(f"{mpath}: not a version {BUNDLE_VERSION} calibration bundle")
    if m["complete"] is not True:
        raise EvalError(f"{mpath}: the bundle is not complete")
    for key in ("summary_prompt_version", "summary_prompt_sha256", *JUDGE_FIELDS, "verdicts_sha256"):
        _str(m, key, str(mpath))
    if m["summary_prompt_sha256"] != _prompt_sha(llm.PROMPTS_DIR, str(m["summary_prompt_version"]),
                                                 "summary prompt"):
        raise EvalError(f"{mpath}: summary_prompt_sha256 is not the current summary prompt's")
    if m["judge_prompt_sha256"] != _prompt_sha(judge.PROMPTS_DIR, str(m["judge_prompt_version"]), "judge prompt"):
        raise EvalError(f"{mpath}: judge_prompt_sha256 is not the current judge rubric's")
    locked = frozenset(HOSTS)  # read at call time: a hard limit, never widened
    m_hosts = m["hosts"]
    if not isinstance(m_hosts, list) or not all(isinstance(h, str) for h in m_hosts):
        raise EvalError(f"{mpath}: hosts is not a list of host names")
    if any(h not in locked for h in m_hosts):
        raise EvalError(f"{mpath}: hosts leave the Locked calibration hosts ({', '.join(HOSTS)})")
    raw_items = m["items"]
    if not isinstance(raw_items, list) or not raw_items:
        raise EvalError(f"{mpath}: items is not a non-empty list")
    try:
        labels = split.load_labels(labels_path)
        dev, held = split.halves(labels, split.load_heldout_ids(manifest_path))
    except (SplitError, OSError) as e:
        raise EvalError(f"labels or held-out manifest: {e}") from None
    dev_by_id = {r.id: r for r in dev}
    held_ids = {r.id for r in held}
    items: list[BundleItem] = []
    seen: set[str] = set()
    for n, raw in enumerate(raw_items):
        where = f"{mpath} item {n}"
        if not isinstance(raw, dict):
            raise EvalError(f"{where}: not an object")
        _keys(raw, ITEM_KEYS, where)
        label_id = _str(raw, "label_id", where)
        if label_id in held_ids:
            raise EvalError(f"{where}: label {label_id} is held out; a calibration bundle is dev half only")
        row = dev_by_id.get(label_id)
        if row is None:
            raise EvalError(f"{where}: label {label_id} is not in the labels' dev half")
        sid = _str(raw, "story_id", where)
        if sid != story_id_of(row.url):
            raise EvalError(f"{where}: story_id is not the story id of its label's URL")
        if pages._host(row.url) not in locked:
            raise EvalError(f"{where}: story {sid} is off the Locked calibration hosts ({', '.join(HOSTS)})")
        if sid in seen:
            raise EvalError(f"{where}: story_id repeats")
        seen.add(sid)
        words = raw["text_words"]
        if not isinstance(words, int) or isinstance(words, bool) or words < 0:
            raise EvalError(f"{where}: text_words is not a count")
        items.append(BundleItem(label_id=label_id, story_id=sid, text_sha256=_str(raw, "text_sha256", where),
                                text_words=words, summary_sha256=_str(raw, "summary_sha256", where)))
    spath = path / "summaries.jsonl"
    sbytes = spath.read_bytes()
    lines = _jsonl(spath, sbytes)
    if len(lines) != len(items):
        raise EvalError(f"{spath}: {len(lines)} lines for {len(items)} items")
    summaries: dict[str, BundleSummary] = {}
    for n, (line, item) in enumerate(zip(lines, items, strict=True), start=1):
        where = f"{spath} line {n}"
        _keys(line, SUMMARY_KEYS, where)
        if line["story_id"] != item.story_id:
            raise EvalError(f"{where}: not the item in that place (summaries are in item order)")
        h, s, w = line["headline"], line["summary"], line["why"]
        if not isinstance(h, str) or not isinstance(s, str) or not (w is None or isinstance(w, str)):
            raise EvalError(f"{where}: headline, summary or why is not text")
        if summary_sha256(h, s, w) != item.summary_sha256:
            raise EvalError(f"{where}: the summary does not hash to its item's summary_sha256")
        summaries[item.story_id] = BundleSummary(story_id=item.story_id, headline=h, summary=s, why=w)
    leaks = leak.scan_text(Path("summaries.jsonl"), sbytes.decode("utf-8"), held)
    if leaks:
        raise EvalError(f"{spath}: names held-out labels ({', '.join(sorted({x.label_id for x in leaks}))})")
    verdicts: dict[str, StrippedVerdict] | None = None
    if need_verdicts:
        vpath = path / "verdicts.jsonl"
        vbytes = vpath.read_bytes()
        if _sha_bytes(vbytes) != m["verdicts_sha256"]:
            raise EvalError(f"{vpath}: its SHA-256 is not the manifest's verdicts_sha256")
        vlines = _jsonl(vpath, vbytes)
        if len(vlines) != len(items):
            raise EvalError(f"{vpath}: {len(vlines)} lines for {len(items)} items")
        verdicts = {}
        for n, (vline, item) in enumerate(zip(vlines, items, strict=True), start=1):
            where = f"{vpath} line {n}"
            v = parse_verdict(vline, where)
            if v.story_id != item.story_id or v.summary_sha256 != item.summary_sha256:
                raise EvalError(f"{where}: not the item in that place, or another summary_sha256")
            for key in JUDGE_FIELDS:
                if getattr(v, key) != m[key]:
                    raise EvalError(f"{where}: {key} differs from the manifest's")
            verdicts[v.story_id] = v
    from_blurb = m["from_blurb"]
    item_ids = [it.story_id for it in items]
    if not isinstance(from_blurb, list) or not all(isinstance(x, str) for x in from_blurb):
        raise EvalError(f"{mpath}: from_blurb is not a list of story ids")
    if from_blurb != [sid for sid in item_ids if sid in set(from_blurb)] or len(set(from_blurb)) != len(from_blurb):
        raise EvalError(f"{mpath}: from_blurb is not a list of the bundle's item story ids, in item order")
    return Bundle(manifest=m, manifest_sha256=_sha_bytes(mbytes), items=tuple(items), summaries=summaries,
                  verdicts=verdicts)


# --- agreement ------------------------------------------------------------------------------------------


def _major_match(his: Grade, its: Grade) -> bool:
    return (his == "fail") == (its == "fail")


def agrees(owner: OwnerGrade, verdict: StrippedVerdict) -> bool:
    """🆕 Rule `major_issues_match` (Kirushanth's card, 13 Dec, "Judge gates major issues only"):
    true when, for both items, the judge grades `fail` if and only if he does. `pass` against
    `minor` is agreement; `fail` against `pass` or `minor` is not."""
    return all(_major_match(_grade_of(owner, item), _grade_of(verdict, item)) for item in ITEMS)


def agrees_exactly(owner: OwnerGrade, verdict: StrippedVerdict) -> bool:
    """The superseded rule (`both_items_equal`, his card, 11 Dec), kept for information as
    `exact_agreed`: both grades equal on the full pass/minor/fail scale."""
    return owner.groundedness == verdict.groundedness and owner.faithfulness == verdict.faithfulness


def _grade_of(x: OwnerGrade | StrippedVerdict, item: Item) -> Grade:
    return x.groundedness if item == "groundedness" else x.faithfulness


def compute_metrics(grades: Sequence[OwnerGrade], verdicts: Mapping[str, StrippedVerdict]) -> CalibrationMetrics:
    """Agreement over the graded summaries only (a verdict with no grade is ignored)."""
    tables: dict[Item, dict[Grade, dict[Grade, int]]] = {
        item: {g: {h: 0 for h in GRADES} for g in GRADES} for item in ITEMS}
    owner: dict[Item, dict[Grade, int]] = {item: {g: 0 for g in GRADES} for item in ITEMS}
    judged: dict[Item, dict[Grade, int]] = {item: {g: 0 for g in GRADES} for item in ITEMS}
    per_item: dict[Item, int] = {item: 0 for item in ITEMS}
    agreed = lenient = exact = 0
    disagreements: list[tuple[str, tuple[Item, ...]]] = []
    for g in grades:
        v = verdicts[g.story_id]
        differ: list[Item] = []
        loose = True
        for item in ITEMS:
            his, its = _grade_of(g, item), _grade_of(v, item)
            tables[item][his][its] += 1
            owner[item][his] += 1
            judged[item][its] += 1
            if _major_match(his, its):
                per_item[item] += 1
            else:
                differ.append(item)
            loose = loose and ((his == "pass") == (its == "pass"))
        if agrees(g, v):
            agreed += 1
        else:
            disagreements.append((g.story_id, tuple(differ)))
        lenient += 1 if loose else 0
        exact += 1 if agrees_exactly(g, v) else 0
    return CalibrationMetrics(graded=len(grades), agreed=agreed, verdicts=len(verdicts), per_item_agreed=per_item,
                              tables=tables, owner_grades=owner, judge_grades=judged, lenient_agreed=lenient,
                              exact_agreed=exact,
                              disagreements=tuple(disagreements))


# --- what a pass unlocks ----------------------------------------------------------------------------------


def _sha_or_none(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        return _sha_file(path)
    except OSError:
        return None


def calibrated(results_dir: Path, *, model: str, prompt_version: str, prompt_sha256: str, effort: str,
               grades: Path | str = GRADES_PATH, verdicts: Path | str | None = None) -> bool:
    """True when `results_dir` holds a `kind: calibration` result with `pass: true` for exactly this
    judge (model, rubric version, rubric SHA-256, effort), whose `grades_sha256` and
    `verdicts_sha256` equal the SHA-256 of `grades` (default `GRADES_PATH`) and `verdicts`
    (default `verdicts_path(prompt_version)`), relative paths read from the working folder. A
    missing or unreadable file is false, never an error. Read by `faithfulness.build_result`.
    (`grades` and `verdicts` also take `str`, so a `**dict[str, str]` of the four judge fields
    type-checks beside them.)

    Only `calibration-*.json` files are read; one that doesn't parse, or isn't a version-1
    `RULE` (`major_issues_match`) calibration result, is ignored (it never makes the judge calibrated)."""
    folder = Path(results_dir)
    if not folder.is_dir():
        return False
    try:
        verdicts_file = verdicts_path(prompt_version) if verdicts is None else Path(verdicts)
    except EvalError:
        return False
    grades_sha, verdicts_sha = _sha_or_none(Path(grades)), _sha_or_none(verdicts_file)
    if grades_sha is None or verdicts_sha is None:
        return False
    want = {"judge_model": model, "judge_prompt_version": prompt_version, "judge_prompt_sha256": prompt_sha256,
            "judge_effort": effort, "grades_sha256": grades_sha, "verdicts_sha256": verdicts_sha}
    for path in sorted(folder.glob("calibration-*.json")):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = strict_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if (data.get("version") == RESULT_VERSION and data.get("kind") == "calibration"
                and data.get("rule") == RULE and data.get("pass") is True
                and all(data.get(k) == v for k, v in want.items())):
            return True
    return False


# --- result -------------------------------------------------------------------------------------------------


def verdicts_path(judge_prompt_version: str) -> Path:
    """`VERDICTS_DIR / f"verdicts-{judge_prompt_version}.jsonl"`."""
    return VERDICTS_DIR / f"verdicts-{_name_part(judge_prompt_version, 'judge prompt version')}.jsonl"


def result_path(results_dir: Path, judge_prompt_version: str, now_utc_minute: str) -> Path:
    """`<results>/calibration-<judge prompt>-<YYYYMMDDTHHMMZ>.json`."""
    prompt = _name_part(judge_prompt_version, "judge prompt version")
    return Path(results_dir) / f"calibration-{prompt}-{_name_part(now_utc_minute, 'time stamp')}.json"


def _metrics_dict(m: CalibrationMetrics) -> dict[str, object]:
    return {
        "per_item": {item: {"agreed": m.per_item_agreed[item],
                            "table": {g: dict(row) for g, row in m.tables[item].items()}} for item in ITEMS},
        "owner_grades": {item: dict(m.owner_grades[item]) for item in ITEMS},
        "judge_grades": {item: dict(m.judge_grades[item]) for item in ITEMS},
        "lenient_agreed": m.lenient_agreed,
        "exact_agreed": m.exact_agreed,
    }


def build_result(metrics: CalibrationMetrics, bars: Sequence[BarResult],
                 extra: Mapping[str, object]) -> dict[str, object]:
    """The result dict (pipeline/README.md, "Result file"): ids, grades, counts, hashes only.

    `extra` holds the header: `judge_model`, `judge_prompt_version`, `judge_prompt_sha256`,
    `judge_effort`, `now`, `git_sha`, `grades_sha256`, `verdicts_sha256`, `bars_sha256`."""
    results = list(bars)
    return {
        "version": RESULT_VERSION,
        "kind": "calibration",
        "pass": all(b.status == "pass" for b in results if b.section == "judge"),
        "rule": RULE,
        **{key: extra[key] for key in ("judge_model", "judge_prompt_version", "judge_prompt_sha256", "judge_effort",
                                       "now", "git_sha", "grades_sha256", "verdicts_sha256", "bars_sha256")},
        "counts": {"graded": metrics.graded, "agreed": metrics.agreed, "disagreed": metrics.graded - metrics.agreed,
                   "verdicts": metrics.verdicts},
        "metrics": _metrics_dict(metrics),
        "disagreements": [{"story_id": sid, "items": list(items)} for sid, items in metrics.disagreements],
        "bars": [asdict(b) for b in results],
    }


def write_result(result: Mapping[str, object], path: Path) -> Path:
    """UTF-8, sorted keys, 2-space indent; never overwrites (`scoring.EvalError`)."""
    return faithfulness.write_result(result, path)


# --- calibration-bundle -------------------------------------------------------------------------------------


def _bundle_config(args: argparse.Namespace, now: datetime) -> faithfulness.SummariesConfig:
    out = Path(args.out)
    artifacts = Path(args.artifacts) if args.artifacts else Path("artifacts") / "eval" / out.name
    return faithfulness.SummariesConfig(
        now=now, out_dir=out, split="dev", model=llm.MODEL, prompt_version=summarise.PROMPT_VERSION,
        judge_prompt_version=judge.PROMPT_VERSION, labels_path=Path(args.labels),
        manifest_path=Path(args.manifest), bars_path=Path(args.bars), results_dir=Path(args.bundle),
        artifacts_dir=artifacts, sources_file=Path(args.sources),
        replies_dir=Path(args.replies) if args.replies else None,
        pages_dir=Path(args.pages) if args.pages else None,
        dump_dir=Path(args.dump_requests) if args.dump_requests else None,
        month_cost_dirs=tuple(Path(d) for d in args.month_costs),
    )


@dataclass(frozen=True)
class _BundleInputs:
    config: faithfulness.SummariesConfig
    bundle_dir: Path
    rows: tuple[LabelRow, ...]
    hosts: tuple[str, ...]
    count: int
    need: int
    prompt: llm.Prompt
    judge_prompt: llm.Prompt
    judge_schema: dict[str, object]


def _bundle_inputs(args: argparse.Namespace) -> _BundleInputs:
    """Everything checked before any request; `EvalError` (exit 3) on any bad input."""
    now = _parse_now(args.now)
    config = _bundle_config(args, now)
    bundle_dir = Path(args.bundle)
    if bundle_dir.exists() and (bundle_dir.is_symlink() or not bundle_dir.is_dir() or any(bundle_dir.iterdir())):
        raise EvalError(f"--bundle {bundle_dir} exists and is not an empty folder")
    out, bundle = config.out_dir.resolve(), bundle_dir.resolve()
    if out.is_relative_to(bundle) or bundle.is_relative_to(out):
        raise EvalError(f"--bundle {bundle_dir} and --out {config.out_dir} overlap")
    check_folders(config.artifacts_dir, config.out_dir, bundle_dir, config.replies_dir, config.pages_dir)
    try:
        bars = bars_mod.load_bars(config.bars_path)
        need = bars.values["judge"]["calibration_grades"]
        count = BUNDLE_COUNT if args.count is None else int(args.count)
        if count < need:
            raise EvalError(f"--count {count} is under calibration_grades ({need})")
        allowed = allowed_hosts(load_sources(config.sources_file))
        hosts = HOSTS if args.hosts is None else tuple(h.strip() for h in str(args.hosts).split(","))
        if not hosts or any(not h for h in hosts):
            raise EvalError("--hosts has an empty entry")
        unknown = [h for h in hosts if h not in allowed]
        if unknown:
            raise EvalError(f"--hosts {', '.join(unknown)}: not an article host of the feed list")
        outside = [h for h in hosts if h not in HOSTS]
        if outside:
            raise EvalError(f"--hosts {', '.join(outside)}: outside the Locked calibration hosts "
                            f"({', '.join(HOSTS)}); --hosts may only narrow them")
        labels = split.load_labels(config.labels_path)
        heldout_ids = split.load_heldout_ids(config.manifest_path)
        dev, _held = split.halves(labels, heldout_ids)
        rows = pick_rows(dev, heldout_ids, hosts)
        prompt = llm.load_prompt(config.prompt_version)
        judge_prompt = judge.load_prompt(config.judge_prompt_version)
        judge_schema = llm.load_schema(judge.REPLY_SCHEMA)
        priced = meter.load_prices(llm.PRICES_FILE).models
        for model in (config.model, judge.MODEL):
            if model not in priced:
                raise EvalError(f"model {model!r} has no price in config/prices.toml")
        faithfulness.check_resume(config)
    except (SplitError, BarsError, MeterError) as e:
        raise EvalError(str(e)) from None
    except (OSError, ValueError) as e:
        if isinstance(e, EvalError):
            raise
        raise EvalError(f"{type(e).__name__}: {e}") from None
    return _BundleInputs(config=config, bundle_dir=bundle_dir, rows=rows, hosts=hosts, count=count, need=need,
                         prompt=prompt, judge_prompt=judge_prompt, judge_schema=judge_schema)


def _meter(config: faithfulness.SummariesConfig) -> Meter:
    """E1b's meter with this command's run cap (`RUN_CAP_USD`); the month cap is unchanged."""
    transport: Transport
    if config.replies_dir is not None:
        transport = RecordedTransport(Path(config.replies_dir), config.dump_dir)
    else:
        transport = AnthropicTransport()
    return Meter(out_dir=config.out_dir, prices=meter.load_prices(llm.PRICES_FILE), transport=transport,
                 clock=lambda: datetime.now(UTC), run_cap=RUN_CAP_USD, extra_cost_roots=config.month_cost_dirs)


def copies_source(summary: Summary, source: str) -> bool:
    """The article-text guard: True when any string of the summary holds a
    `datawriter.WINDOW_WORDS`-word window of the source text (the R1 and data-branch rule)."""
    page = datawriter._windows_of(source)
    return any(datawriter._windows_of(text) & page for text in (summary.headline, summary.summary, summary.why or ""))


def _strip(v: judge.Verdict, ssha: str, judge_prompt_sha: str) -> StrippedVerdict:
    return StrippedVerdict(
        story_id=v.story_id, summary_sha256=ssha, judge_model=judge.MODEL, judge_prompt_version=judge.PROMPT_VERSION,
        judge_prompt_sha256=judge_prompt_sha, judge_effort=judge.EFFORT, groundedness=v.groundedness,
        faithfulness=v.faithfulness,
        issues=tuple(StrippedIssue(item=i.item, kind=i.kind, severity=i.severity, field=i.field) for i in v.issues))


def _collect(inputs: _BundleInputs) -> dict[str, object]:
    """Summarise, guard and judge rows in order until `count` are judged. Model output and hashes only."""
    config = inputs.config
    texts = faithfulness.fetch_texts(inputs.rows, config)
    m = _meter(config)
    ctx = faithfulness._context(config)
    judge_file = Path(config.out_dir) / "judge.jsonl"
    done = faithfulness.read_verdicts(judge_file)
    judge_sha = _sha_file(faithfulness.judge_prompt_path(config))
    items: list[BundleItem] = []
    summaries: list[dict[str, object]] = []
    verdicts: list[StrippedVerdict] = []
    missing: list[dict[str, str]] = []
    unjudged: list[str] = []
    dropped: list[str] = []
    from_blurb: list[str] = []
    for row in inputs.rows:
        if len(items) >= inputs.count:
            break
        page = texts[row.id]
        if page.status != "ok" or page.text is None:
            missing.append({"id": row.id, "reason": str(page.reason)})
            continue
        selected, body = faithfulness.story_for(row, page.text, from_rss=page.from_rss)
        sid = selected.story_id
        out = summarise.run(ctx, SelectOutput(stories=[selected]), FullTextOutput(bodies=[body]),
                            ThinOutput(kept=[sid], thin=[]), m, model=config.model,
                            prompt_version=config.prompt_version, copy_check=False)
        if not out.summaries:
            missing.append({"id": row.id, "reason": "summary_failed"})
            continue
        summary = out.summaries[0]
        if copies_source(summary, page.text):
            log.warning("calibration-bundle: %s: the summary copies %d words of its source; dropped before the judge",
                        sid, datawriter.WINDOW_WORDS)
            dropped.append(sid)
            continue
        verdict = done.get(sid)
        if verdict is None:
            verdict = judge.judge_summary(m, summary, body, inputs.judge_prompt, inputs.judge_schema)
            if verdict is not None:
                faithfulness._append(judge_file, faithfulness._verdict_line(verdict))
                done[sid] = verdict
        if verdict is None:
            unjudged.append(sid)
            continue
        ssha = summary_sha256(summary.headline, summary.summary, summary.why)
        items.append(BundleItem(label_id=row.id, story_id=sid, text_sha256=_sha_bytes(page.text.encode("utf-8")),
                                text_words=len(page.text.split()), summary_sha256=ssha))
        summaries.append({"story_id": sid, "headline": summary.headline, "summary": summary.summary,
                          "why": summary.why})
        verdicts.append(_strip(verdict, ssha, judge_sha))
        if page.from_rss:
            from_blurb.append(sid)
    return {"items": items, "summaries": summaries, "verdicts": verdicts, "missing": missing, "unjudged": unjudged,
            "dropped": dropped, "judge_sha": judge_sha, "from_blurb": from_blurb}


def _write_bundle(inputs: _BundleInputs, got: Mapping[str, object]) -> int:
    """The three files; returns the item count. `manifest.json` is written last."""
    config = inputs.config
    items = cast("list[BundleItem]", got["items"])
    verdict_bytes = "".join(_line(_verdict_dict(v)) for v in cast("list[StrippedVerdict]", got["verdicts"])).encode()
    summary_bytes = "".join(_line(s) for s in cast("list[dict[str, object]]", got["summaries"])).encode()
    manifest = {
        "version": BUNDLE_VERSION, "kind": "calibration-bundle", "complete": len(items) >= inputs.need,
        "now": config.now.isoformat(), "git_sha": _git_sha(),
        "summary_model": config.model, "summary_prompt_version": config.prompt_version,
        "summary_prompt_sha256": _sha_file(llm.PROMPTS_DIR / f"{config.prompt_version}.md"),
        "judge_model": judge.MODEL, "judge_prompt_version": config.judge_prompt_version,
        "judge_prompt_sha256": got["judge_sha"], "judge_effort": judge.EFFORT, "judge_max_tokens": judge.MAX_TOKENS,
        "labels_sha256": _sha_file(config.labels_path), "manifest_sha256": _sha_file(config.manifest_path),
        "hosts": list(inputs.hosts), "count": inputs.count, "items": [asdict(i) for i in items],
        "missing": got["missing"], "unjudged": got["unjudged"], "dropped_article_text": got["dropped"],
        "verdicts_sha256": _sha_bytes(verdict_bytes), "cost": faithfulness._cost(config.out_dir),
        "from_blurb": got["from_blurb"],
    }
    inputs.bundle_dir.mkdir(parents=True, exist_ok=True)
    (inputs.bundle_dir / "verdicts.jsonl").write_bytes(verdict_bytes)
    (inputs.bundle_dir / "summaries.jsonl").write_bytes(summary_bytes)
    (inputs.bundle_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                                     encoding="utf-8")
    return len(items)


def run_bundle(args: argparse.Namespace) -> int:
    """`calibration-bundle`; returns the exit code and prints one line."""
    try:
        inputs = _bundle_inputs(args)
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    try:
        got = _collect(inputs)
        n = _write_bundle(inputs, got)
    except CostCapError as e:
        print(f"error: {e}")
        return EXIT_COST_CAP
    except Exception as e:  # a missing recording, a meter or transport error, anything else
        log.exception("calibration-bundle: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    log.info("calibration-bundle: %d items, %d missing, %d unjudged, %d dropped for article text", n,
             len(cast("list[object]", got["missing"])), len(cast("list[object]", got["unjudged"])),
             len(cast("list[object]", got["dropped"])))
    if n < inputs.need:
        print(f"short {args.bundle} {n} items")
        return EXIT_BAR_FAILED
    print(f"ok {args.bundle} {n} items")
    return EXIT_PASS


# --- calibration-desk ---------------------------------------------------------------------------------------


def _checkouts() -> list[Path]:
    """The checkout this code runs from, and the working folder when it is a git checkout."""
    roots = [REPO_ROOT]
    cwd = Path.cwd().resolve()
    if (cwd / ".git").exists() and cwd not in roots:
        roots.append(cwd)
    return roots


def check_seed_path(seed: Path) -> None:
    """The seed holds article text: only under a checkout's `artifacts/` or outside every checkout."""
    target = Path(seed).resolve()
    for root in _checkouts():
        if target.is_relative_to(root) and not target.is_relative_to(root / "artifacts"):
            raise EvalError(f"--seed {seed} is in the checkout {root} outside artifacts/; it holds article text")


def _desk_config(args: argparse.Namespace) -> faithfulness.SummariesConfig:
    artifacts = Path(args.artifacts) if args.artifacts else Path("artifacts") / "eval" / "calibration-desk"
    return faithfulness.SummariesConfig(
        now=datetime.now(UTC), out_dir=Path(args.bundle), split="dev", model=llm.MODEL,
        prompt_version=summarise.PROMPT_VERSION, judge_prompt_version=judge.PROMPT_VERSION,
        labels_path=Path(args.labels), manifest_path=Path(args.manifest), bars_path=Path(args.bars),
        results_dir=Path(args.bundle), artifacts_dir=artifacts, sources_file=Path(args.sources),
        pages_dir=Path(args.pages) if args.pages else None)


def _need(bars_path: Path) -> int:
    try:
        bars: Bars = bars_mod.load_bars(bars_path)
    except (BarsError, OSError) as e:
        raise EvalError(f"--bars {bars_path}: {e}") from None
    return bars.values["judge"]["calibration_grades"]


def desk_items(bundle: Bundle, rows: Mapping[str, LabelRow], texts: Mapping[str, faithfulness.PageText],
               need: int) -> list[DeskItem]:
    """The kept items in bundle order: an item whose page text now hashes to `text_sha256`; the
    first `need`, numbered c01... Every kept item is returned (so a short count can be reported)."""
    kept: list[DeskItem] = []
    for it in bundle.items:
        page = texts[it.label_id]
        if page.status != "ok" or page.text is None:
            log.info("calibration-desk: %s skipped (%s)", it.story_id, page.reason)
            continue
        if _sha_bytes(page.text.encode("utf-8")) != it.text_sha256:
            log.info("calibration-desk: %s skipped (text_changed)", it.story_id)
            continue
        row, s = rows[it.label_id], bundle.summaries[it.story_id]
        kept.append(DeskItem(item=f"c{len(kept) + 1:02d}", label_id=it.label_id, story_id=it.story_id,
                             summary_sha256=it.summary_sha256, source_name=row.source, source_url=row.url,
                             title=row.title, source_text=page.text, headline=s.headline, summary=s.summary,
                             why=s.why))
    return kept


def run_desk(args: argparse.Namespace) -> int:
    """`calibration-desk`; returns the exit code and prints one line."""
    try:
        seed = Path(args.seed)
        check_seed_path(seed)
        config = _desk_config(args)
        check_folders(config.artifacts_dir, config.out_dir, config.results_dir, None, config.pages_dir)
        need = _need(config.bars_path)
        bundle = load_bundle(Path(args.bundle), need_verdicts=False, labels_path=config.labels_path,
                             manifest_path=config.manifest_path)
        rows = {r.id: r for r in split.load_labels(config.labels_path)}
        allowed_hosts(load_sources(config.sources_file))
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except (SplitError, OSError, ValueError) as e:
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_BAD_INPUT
    try:
        texts = faithfulness.fetch_texts([rows[it.label_id] for it in bundle.items], config)
        kept = desk_items(bundle, rows, texts, need)
        if len(kept) < need:
            print(f"short {len(kept)} items")
            return EXIT_BAR_FAILED
        body = {"version": SEED_VERSION, "bundle_manifest_sha256": bundle.manifest_sha256,
                "items": [asdict(d) for d in kept[:need]]}
        seed.parent.mkdir(parents=True, exist_ok=True)
        tmp = seed.with_name(seed.name + ".tmp")
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(seed)
    except Exception as e:
        log.exception("calibration-desk: stopped")
        print(f"error: {type(e).__name__}")
        return EXIT_ERROR
    print(f"ok {args.seed} {need} items")
    return EXIT_PASS


# --- calibration-import -------------------------------------------------------------------------------------


def _load_seed(path: Path, bundle: Bundle) -> list[dict[str, object]]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise EvalError(f"--seed {path}: {type(e).__name__}") from None
    seed = _obj(text, f"--seed {path}")
    _keys(seed, frozenset({"version", "bundle_manifest_sha256", "items"}), f"--seed {path}")
    if seed["version"] != SEED_VERSION:
        raise EvalError(f"--seed {path}: not a version {SEED_VERSION} seed")
    if seed["bundle_manifest_sha256"] != bundle.manifest_sha256:
        raise EvalError(f"--seed {path}: made from another bundle (bundle_manifest_sha256 differs)")
    items = seed["items"]
    if not isinstance(items, list) or not items:
        raise EvalError(f"--seed {path}: items is not a non-empty list")
    by_sid = {it.story_id: it for it in bundle.items}
    seen: set[str] = set()
    out: list[dict[str, object]] = []
    for n, raw in enumerate(items):
        where = f"--seed {path} item {n}"
        if not isinstance(raw, dict):
            raise EvalError(f"{where}: not an object")
        _keys(raw, SEED_ITEM_KEYS, where)
        name = _str(raw, "item", where)
        if name != f"c{n + 1:02d}":
            raise EvalError(f"{where}: numbered {name!r}, expected c{n + 1:02d}")
        got = by_sid.get(str(raw["story_id"]))
        if got is None or got.label_id != raw["label_id"] or got.summary_sha256 != raw["summary_sha256"]:
            raise EvalError(f"{where}: not an item of the bundle")
        if got.story_id in seen:
            raise EvalError(f"{where}: story_id repeats")
        seen.add(got.story_id)
        out.append(raw)
    return out


def _load_answers(path: Path, seed_items: Sequence[Mapping[str, object]]) -> dict[str, dict[str, Grade]]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise EvalError(f"--answers {path}: {type(e).__name__}") from None
    answers = _obj(text, f"--answers {path}")
    names = [str(it["item"]) for it in seed_items]
    if set(answers) != set(names):
        extra, missing = sorted(set(answers) - set(names)), sorted(set(names) - set(answers))
        raise EvalError(f"--answers {path}: not exactly the seed's items (extra {extra}, missing {missing})")
    out: dict[str, dict[str, Grade]] = {}
    for name in names:
        raw = answers[name]
        where = f"--answers {path} {name}"
        if not isinstance(raw, dict):
            raise EvalError(f"{where}: not an object")
        _keys(raw, frozenset(ITEMS), where)
        out[name] = {item: _grade(raw[item], f"{where} {item}") for item in ITEMS}
    return out


def run_import(args: argparse.Namespace) -> int:
    """`calibration-import`; returns the exit code and prints one line."""
    try:
        bundle = load_bundle(Path(args.bundle), need_verdicts=True, labels_path=Path(args.labels),
                             manifest_path=Path(args.manifest))
        _need(Path(args.bars))
        seed_items = _load_seed(Path(args.seed), bundle)
        answers = _load_answers(Path(args.answers), seed_items)
        grades_out = Path(args.grades_out)
        verdicts_out = Path(args.verdicts_out) if args.verdicts_out else \
            verdicts_path(str(bundle.manifest["judge_prompt_version"]))
        for p in (grades_out, verdicts_out):
            if p.exists() or p.is_symlink():
                raise EvalError(f"{p} exists; it is written once")
        vbytes = (Path(args.bundle) / "verdicts.jsonl").read_bytes()
        if _sha_bytes(vbytes) != bundle.manifest["verdicts_sha256"]:
            raise EvalError("verdicts.jsonl changed while it was checked")
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except (OSError, ValueError) as e:
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_BAD_INPUT
    lines = sorted(({"story_id": it["story_id"], "label_id": it["label_id"], "summary_sha256": it["summary_sha256"],
                     **answers[str(it["item"])]} for it in seed_items), key=lambda g: str(g["story_id"]))
    written: list[Path] = []
    try:
        for p, data in ((grades_out, "".join(json.dumps(g) + "\n" for g in lines).encode("utf-8")),
                        (verdicts_out, vbytes)):
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("xb") as f:
                written.append(p)
                f.write(data)
    except FileExistsError as e:
        for p in written:
            p.unlink(missing_ok=True)
        print(f"error: {e.filename} exists; it is written once")
        return EXIT_BAD_INPUT
    except Exception as e:
        for p in written:
            p.unlink(missing_ok=True)
        log.exception("calibration-import: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    print(f"ok {grades_out} {verdicts_out} {len(lines)} grades")
    return EXIT_PASS


# --- calibrate ------------------------------------------------------------------------------------------------


def load_grades(path: Path) -> list[OwnerGrade]:
    """`calibration_grades.jsonl`: exact keys, grades on the three-level scale, no repeated story id."""
    out: list[OwnerGrade] = []
    seen: set[str] = set()
    for n, obj in enumerate(_jsonl(path), start=1):
        where = f"{path} line {n}"
        _keys(obj, GRADE_KEYS, where)
        g = OwnerGrade(story_id=_str(obj, "story_id", where), label_id=_str(obj, "label_id", where),
                       summary_sha256=_str(obj, "summary_sha256", where),
                       groundedness=_grade(obj["groundedness"], f"{where} groundedness"),
                       faithfulness=_grade(obj["faithfulness"], f"{where} faithfulness"))
        if g.story_id in seen:
            raise EvalError(f"{where}: story_id repeats")
        seen.add(g.story_id)
        out.append(g)
    return out


def load_verdicts(path: Path) -> dict[str, StrippedVerdict]:
    """The stripped verdicts: each line checked, no repeated story id, one judge for every line."""
    out: dict[str, StrippedVerdict] = {}
    first: StrippedVerdict | None = None
    for n, obj in enumerate(_jsonl(path), start=1):
        where = f"{path} line {n}"
        v = parse_verdict(obj, where)
        if v.story_id in out:
            raise EvalError(f"{where}: story_id repeats")
        if first is None:
            first = v
        for key in JUDGE_FIELDS:
            if getattr(v, key) != getattr(first, key):
                raise EvalError(f"{where}: {key} differs from line 1's (one judge per verdicts file)")
        out[v.story_id] = v
    if first is None:
        raise EvalError(f"{path}: no verdicts")
    return out


def run_calibrate(args: argparse.Namespace) -> int:
    """`calibrate`; returns the exit code and prints one line."""
    try:
        now = _parse_now(args.now)
        grades_path, verdicts_file, bars_path = Path(args.grades), Path(args.verdicts), Path(args.bars)
        try:
            bars = bars_mod.load_bars(bars_path)
        except (BarsError, OSError) as e:
            raise EvalError(f"--bars {bars_path}: {e}") from None
        grades = load_grades(grades_path)
        verdicts = load_verdicts(verdicts_file)
        for g in grades:
            v = verdicts.get(g.story_id)
            if v is None:
                raise EvalError(f"{grades_path}: graded story {g.story_id} has no verdict")
            if v.summary_sha256 != g.summary_sha256:
                raise EvalError(f"{grades_path}: story {g.story_id} was graded on another summary than judged")
        one = next(iter(verdicts.values()))
        stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%MZ")
        path = result_path(Path(args.results), one.judge_prompt_version, stamp)
        if path.exists():
            raise EvalError(f"{path} exists; a result is never overwritten")
        extra = {"judge_model": one.judge_model, "judge_prompt_version": one.judge_prompt_version,
                 "judge_prompt_sha256": one.judge_prompt_sha256, "judge_effort": one.judge_effort,
                 "now": now.isoformat(), "git_sha": _git_sha(), "grades_sha256": _sha_file(grades_path),
                 "verdicts_sha256": _sha_file(verdicts_file), "bars_sha256": _sha_file(bars_path)}
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except OSError as e:
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_BAD_INPUT
    try:
        metrics = compute_metrics(grades, verdicts)
        results = bars_mod.check_judge(bars, metrics)
        result = build_result(metrics, results, extra)
        write_result(result, path)
    except EvalError as e:
        print(f"error: {e}")
        return EXIT_BAD_INPUT
    except Exception as e:
        log.exception("calibrate: stopped")
        print(f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    failing = [b.key for b in results if b.section == "judge" and b.status != "pass"]
    if failing:
        print(f"fail {path}: {', '.join(failing)}")
        return EXIT_BAR_FAILED
    print(f"pass {path}")
    return EXIT_PASS
