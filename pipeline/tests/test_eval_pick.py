"""E4 red tests: the model pick (Haiku 5.5 first, Sonnet 5.5 only on a real quality-bar failure),
`pick-import` and the measured-cost report.

Written from issue E4 (GitHub #44), PRD criteria 22 and 23, TDD section 12 ("Model evals": the
cheapest model that meets every bar wins, chosen per step), docs/decisions.md and the step-0
contract only (pipeline/README.md "Model pick (E4)"; the docstrings of pipeline/eval/pick.py and the
`pick`, `pick-import` and `cost-report` subcommands, commit bf62e3f). Never from an implementation.

Every pick input is synthetic: invented labels on `.test` hosts (pipeline/tests/eval_synthetic.py),
invented page text and hand-written `score-*`, `summarise-*` and `judge-*` replies under
`<replies>/<step>-<model>/`, all in each test's tmp folder. The only real data read is the committed
11 Dec recording (pipeline/tests/fixtures/recorded/real/2026-12-11), for `cost-report`; it is copied
into tmp only to tamper with it. No paid API and no network: sockets are disabled for the session
(pyproject.toml), and the `_offline` fixture makes building a live model transport or page getter
fail the test.

The judge's calibration is E3's: `calibration.calibrated(...)` (through
`faithfulness.judge_calibrated`) reads the committed calibration result, grades and verdicts. These
tests replace `calibration.calibrated` with a stub (`_judge` fixture) so a test sets the judge
calibrated or not without a real calibration.

Criteria (issue E4):
  C22 Eval: the chosen scoring model meets every scoring bar on the held-out set. Tests `test_c22_*`.
  C23 Eval: the chosen summary model meets the faithfulness bars on at least 36 judged summaries
      (Kirushanth's card, 11 Dec, "Match production, judge at least 36"; it was 60), with the judge
      calibrated. Tests `test_c23_*`. Since Kirushanth's card, 13 Dec, "Judge gates major issues only", those bars are
      the major-issue ones only: minor issues are reported, never a bar, and never run Sonnet.
  CC  Check: a measured cost per run, under $1 with room, is written into docs/cost.md with a Locked
      line proposal. Tests `test_cost_*` (and `test_reading_room_*`).
Plus the contract: pre-flight refusals (`test_preflight_*`), the stop rules (`test_stop_*`), the
pick file (`test_pickfile_*`), `pick-import` (`test_import_*`) and the units named in pick.py's
docstrings (`test_unit_*`).

Owner readings still open (his card may change them, so each is isolated in `test_reading_*`):
  R1 the summaries sub-eval inside `pick` has a $6.00 run cap; score keeps $1; plain `summaries`
     keeps $1 (decision 1).
  R2 "under $1 with room" = the projected worst-case 20-story day is at most $0.35 (decision 3).
Tests outside `test_reading_*` keep every sub-eval under $1, and their cost-cap stop uses a first
call above the $15 month cap, so they hold whatever caps he picks.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from pipeline import fetch, meter, score
from pipeline.eval import calibration, pick
from pipeline.eval import pages as pages_mod
from pipeline.eval.__main__ import main
from pipeline.eval.split import LabelRow
from pipeline.ids import story_id
from pipeline.tests import eval_synthetic as syn

REPO = Path(__file__).resolve().parents[2]
RECORDING = REPO / pick.RECORDING
FAKE_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"  # not a commit of this repo

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
JUDGE_MODEL = "claude-opus-5-5"
# The production scoring prompt, which `pick` runs (score_v2 since Kirushanth's card, 17 Dec, "Tune on the dev
# half, then rerun"; pinned in test_tune_pick_scores_with_score_v2 and test_score_v2.py).
SCORE_PROMPT = score.PROMPT_VERSION
SUM_PROMPT = "summarise_v1"
JUDGE_PROMPT = "judge_v1"
STAMP = syn.NOW_STAMP  # 20261211T0130Z

EXIT_PASS, EXIT_ERROR, EXIT_COST_CAP, EXIT_BAD_INPUT, EXIT_NO_PICK = 0, 1, 2, 3, 8

SMALL = {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
# $20.00 on Haiku in one call: past the $1 and $6 run caps and the $15 month cap, whatever he picks.
HUGE = {"input_tokens": 100, "output_tokens": 40_000_000, "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0}

SOURCE_MARK = "vellichorsourcemark"
SUMMARY_MARK = "brindlesummarymark"

PICK_KEYS = {"version", "kind", "now", "git_sha", "split", "candidates", "judge_calibrated", "judge", "runs",
             "chosen", "stopped", "measured", "cost_usd"}
RUN_KEYS = {"step", "model", "exit", "result", "result_sha256", "pass", "failing", "cost_usd"}
MEASURED_KEYS = {"stage", "model", "calls", "input_tokens", "output_tokens", "cache_read_input_tokens",
                 "cache_creation_input_tokens", "usd"}


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live model transport and no live page getter can be built in these tests."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; the E4 tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.setattr(pages_mod, "_live_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY_TEST", raising=False)
    monkeypatch.setenv("GITHUB_SHA", FAKE_SHA)


@dataclass
class Judge:
    calibrated: bool = True


@pytest.fixture(autouse=True)
def _judge(monkeypatch: pytest.MonkeyPatch) -> Judge:
    """E3's `calibration.calibrated`, replaced: true unless a test sets `_judge.calibrated = False`."""
    state = Judge()

    def fake(*_a: object, **_k: object) -> bool:
        return state.calibrated

    monkeypatch.setattr(calibration, "calibrated", fake)
    return state


# --- synthetic text (lower case; the only number is 42, in source and summary) -----------------------


def source_text(tag: str) -> str:
    return (f"{SOURCE_MARK} {tag.lower()} the quillmoor lantern council said that 42 lanterns would be lit along "
            "the river walk this winter. the council did not approve a new tax for the fair, officials said, and "
            "the plan may still change if the weather turns. residents near the old mill asked for quieter "
            "evenings and the council agreed to review the hours. traders welcomed the decision while some "
            "neighbours said the crowds were already too large for the narrow lanes near the water.")


def page_html(name: str) -> str:
    """One page serves both steps: a meta description (the score eval's blurb) and an article body
    (the summaries eval's source text)."""
    return (f'<html><head><title>x</title><meta property="og:description" content="{syn.blurb_for(name)}">'
            f"</head><body><article><p>{source_text(name)}</p></article></body></html>")


HEADLINE = "quillmoor council to light 42 lanterns this winter"
WHY = "the fair shapes winter evenings for residents near the old mill and traders along the river walk."
CLEAN = (f"{SUMMARY_MARK} the quillmoor lantern council will light 42 lanterns along the river walk this winter "
         "and did not approve a new tax for the fair. officials said the plan may still change if the weather "
         "turns. residents near the old mill asked for quieter evenings and the council agreed to review the "
         "hours, while traders welcomed the decision and neighbours worried about crowds in the narrow lanes.")
NUMBER = CLEAN.replace("42 lanterns", "97 lanterns")  # 97 is in no source: an unsupported number
# Judge claims quote the clean summary verbatim (the claim rule, E1b); the code check passes it.
MINOR_CLAIM = "officials said the plan may still change if the weather turns."
MAJOR_CLAIM = "did not approve a new tax for the fair."
assert MINOR_CLAIM in CLEAN and MAJOR_CLAIM in CLEAN and MINOR_CLAIM in NUMBER


def recorded(text: str, *, model: str, prompt: str, request_id: str, usage: Mapping[str, int]) -> dict[str, Any]:
    return {"prompt_version": prompt, "model": model, "request_id": request_id,
            "response": {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                         "usage": dict(usage)}}


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# --- the synthetic pick on disk --------------------------------------------------------------------------

Decision = tuple[int, bool]


@dataclass
class Scenario:
    """61 held-out labels (M1-M4 must, I1-I45 in, O1-O12 out; O1 and O2 about an excluded topic)
    and 2 dev labels (D1 in, D2 out, excluded), each with a page unless named in `missing`."""

    root: Path
    by_name: dict[str, LabelRow]
    heldout: list[LabelRow]
    missing: list[str]

    labels = property(lambda self: self.root / "inputs" / "labels.jsonl")
    manifest = property(lambda self: self.root / "inputs" / "split.json")
    bars = property(lambda self: self.root / "inputs" / "bars.yaml")
    excluded_ids = property(lambda self: self.root / "inputs" / "excluded_ids.json")
    sources = property(lambda self: self.root / "inputs" / "sources.yaml")
    pages = property(lambda self: self.root / "inputs" / "pages")
    replies = property(lambda self: self.root / "inputs" / "replies")
    out = property(lambda self: self.root / "evals" / "2026-12-11" / "pick-1")
    results = property(lambda self: self.root / "results")
    artifacts = property(lambda self: self.root / "cache" / "pick-1")

    def row(self, name: str) -> LabelRow:
        return self.by_name[name]

    def sent(self) -> list[LabelRow]:
        gone = {self.by_name[n].id for n in self.missing}
        return [r for r in self.heldout if r.id not in gone]

    def argv(self, *extra: str, steps: str | None = None, excluded: bool = True,
             results: Path | None = None) -> list[str]:
        args = ["pick", "--now", syn.NOW_ARG, "--out", str(self.out),
                "--labels", str(self.labels), "--manifest", str(self.manifest), "--bars", str(self.bars),
                "--excluded-ids", str(self.excluded_ids if excluded else self.root / "inputs" / "absent.json"),
                "--results", str(results or self.results), "--artifacts", str(self.artifacts),
                "--sources", str(self.sources), "--replies", str(self.replies), "--pages", str(self.pages)]
        if steps is not None:
            args += ["--steps", steps]
        return args + list(extra)

    # score replies: <replies>/score-<model>/rep-<k>/score-<n>.json

    def correct(self) -> dict[str, Decision]:
        return {r.id: ((8, False) if r.label in ("must", "in") else (0, False)) for r in self.sent()}

    def leaky(self) -> dict[str, Decision]:
        """Correct but for O1 (excluded topic) let in on every rep: only `excluded_leaks_max` fails."""
        d = self.correct()
        d[self.row("O1").id] = (9, False)
        return d

    def write_score(self, model: str, decisions: Mapping[str, Decision] | None = None,
                    usage: Mapping[str, int] = SMALL, first_usage: Mapping[str, int] | None = None) -> None:
        got = dict(decisions if decisions is not None else self.correct())
        ordered = sorted(self.sent(), key=syn.cluster_id)
        for k in (1, 2, 3):
            rep = self.replies / f"score-{model}" / f"rep-{k}"
            for n in range(0, len(ordered), 15):
                entries = []
                for row in ordered[n:n + 15]:
                    value, excluded = got[row.id]
                    entries.append({"cluster_id": syn.cluster_id(row), "topic": "India", "score": value,
                                    "excluded": excluded, "reason": f"6: {syn.REASON_MARK} for a test story",
                                    "continues": None, "new_fact": None})
                use = first_usage if (first_usage is not None and k == 1 and n == 0) else usage
                write_json(rep / f"score-{n // 15}.json",
                           recorded(json.dumps({"scores": entries}), model=model, prompt=SCORE_PROMPT,
                                    request_id=f"req_synthetic_score_{model}_{k}_{n // 15}", usage=use))

    # summaries replies: <replies>/summaries-<model>/summarise-<story id>.json and judge-<story id>.json

    def write_summaries(self, model: str, *, bad: Iterable[str] = (), usage: Mapping[str, int] = SMALL,
                        judge_usage: Mapping[str, int] = SMALL, minor: Iterable[str] = (),
                        major: Iterable[str] = ()) -> None:
        """`bad`: an unsupported number in the summary. `minor`/`major`: the judge marks one issue
        of that severity on the story (a dropped caveat / a flipped negation, its claim verbatim)."""
        folder = self.replies / f"summaries-{model}"
        bad_ids = {self.row(n).id for n in bad}
        minor_ids = {self.row(n).id for n in minor}
        major_ids = {self.row(n).id for n in major}
        for row in self.sent():
            sid = story_id(row.url)
            text = NUMBER if row.id in bad_ids else CLEAN
            write_json(folder / f"summarise-{sid}.json",
                       recorded(json.dumps({"headline": HEADLINE, "summary": text, "why": WHY}), model=model,
                                prompt=SUM_PROMPT, request_id=f"req_synthetic_sum_{model}_{sid}", usage=usage))
            verdict: dict[str, Any] = {"groundedness": "pass", "faithfulness": "pass", "issues": []}
            if row.id in major_ids:
                verdict = {"groundedness": "pass", "faithfulness": "fail",
                           "issues": [{"item": "faithfulness", "kind": "flipped_negation", "severity": "major",
                                       "field": "summary", "claim": MAJOR_CLAIM}]}
            elif row.id in minor_ids:
                verdict = {"groundedness": "pass", "faithfulness": "minor",
                           "issues": [{"item": "faithfulness", "kind": "dropped_caveat", "severity": "minor",
                                       "field": "summary", "claim": MINOR_CLAIM}]}
            write_json(folder / f"judge-{sid}.json",
                       recorded(json.dumps(verdict), model=JUDGE_MODEL, prompt=JUDGE_PROMPT,
                                request_id=f"req_synthetic_judge_{model}_{sid}", usage=judge_usage))


def build(root: Path, *, missing: Sequence[str] = ()) -> Scenario:
    inputs = root / "inputs"
    inputs.mkdir(parents=True)
    by_name: dict[str, LabelRow] = {}
    for i in range(1, 5):
        by_name[f"M{i}"] = syn.make_row(f"M{i}", "must")
    for i in range(1, 46):
        by_name[f"I{i}"] = syn.make_row(f"I{i}", "in")
    for i in range(1, 13):
        by_name[f"O{i}"] = syn.make_row(f"O{i}", "out")
    by_name["D1"] = syn.make_row("D1", "in")
    by_name["D2"] = syn.make_row("D2", "out")
    heldout = [r for n, r in by_name.items() if not n.startswith("D")]
    assert len(heldout) == 61
    sc = Scenario(root=root, by_name=by_name, heldout=heldout, missing=list(missing))
    syn.write_sources(sc.sources)
    syn.write_labels(sc.labels, list(by_name.values()))
    syn.write_manifest(sc.manifest, heldout)
    sc.bars.write_text(syn.BARS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    syn.write_excluded(sc.excluded_ids, [by_name["O1"], by_name["O2"], by_name["D2"]])
    sc.pages.mkdir()
    for name, row in by_name.items():
        if name not in missing:
            (sc.pages / f"{row.id}.html").write_text(page_html(name), encoding="utf-8")
    return sc


def happy(tmp_path: Path) -> Scenario:
    """Haiku passes both steps; no Sonnet reply exists, so any Sonnet call would be an error."""
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    return sc


def run_pick(sc: Scenario, capsys: pytest.CaptureFixture[str], *extra: str, **kw: Any) -> tuple[int, str]:
    code = main(sc.argv(*extra, **kw))
    return code, capsys.readouterr().out


def score_name(model: str) -> str:
    return f"score-heldout-{model}-{SCORE_PROMPT}-{STAMP}.json"


def summaries_name(model: str) -> str:
    return f"summaries-heldout-{model}-{SUM_PROMPT}-{STAMP}.json"


PICK_NAME = f"pick-{STAMP}.json"


def read(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def pick_file(results: Path) -> tuple[Path, dict[str, Any]]:
    found = sorted(results.glob("pick-*.json"))
    assert [p.name for p in found] == [PICK_NAME], f"expected one pick file, found {[p.name for p in found]}"
    return found[0], read(found[0])


def runs_of(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(r["step"], r["model"]) for r in data["runs"]]


def all_cost_rows(root: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(root.rglob("cost.jsonl")):
        rows += [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return rows


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bar_of(result: Mapping[str, Any], key: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = [b for b in result["bars"] if b["key"] == key]
    assert len(found) == 1, f"bar {key} not in the result once"
    return found[0]


# Kirushanth's card, 11 Dec, "Match production, judge at least 36": 61 held out, so up to 25 pages may be
# missing and the summaries step still has its 36 judged; a 26th missing page leaves 35, which no model fixes.
JUST_ENOUGH = [f"I{i}" for i in range(21, 46)]  # 25 missing: 36 judged
SHORT_BY_ONE = [f"I{i}" for i in range(20, 46)]  # 26 missing: 35 judged
assert (len(JUST_ENOUGH), len(SHORT_BY_ONE)) == (25, 26)


# --- C22: the chosen scoring model meets every scoring bar on the held-out set ---------------------------


def test_c22_haiku_passing_is_the_score_pick_and_sonnet_never_runs(tmp_path: Path, capsys):
    assert pick.STEPS == ("score", "summaries")
    assert pick.CANDIDATES == (HAIKU, SONNET)  # cheapest first
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={HAIKU} summaries={HAIKU}\n"
    assert data["chosen"]["score"] == HAIKU
    assert ("score", SONNET) not in runs_of(data)
    assert not (sc.results / score_name(SONNET)).exists()
    assert not any(r["model"] == SONNET for r in all_cost_rows(sc.root)), "a Sonnet call was made"


def test_c22_chosen_score_result_is_heldout_gate_and_meets_every_scoring_bar(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    result = read(sc.results / score_name(data["chosen"]["score"]))
    assert (result["split"], result["gate"], result["pass"]) == ("heldout", True, True)
    assert (result["model"], result["prompt_version"]) == (HAIKU, SCORE_PROMPT)
    scoring = [b for b in result["bars"] if b["section"] == "scoring"]
    assert {b["key"] for b in scoring} == {"agreement_min_pct", "must_include_min_pct", "excluded_leaks_max",
                                           "flips_max_pct", "baseline_margin_min_pct"}
    assert all(b["status"] == "pass" for b in scoring)


def test_c22_haiku_failing_a_quality_bar_runs_sonnet_and_picks_it(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU, sc.leaky())
    sc.write_score(SONNET)
    sc.write_summaries(HAIKU)
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={SONNET} summaries={HAIKU}\n"
    assert runs_of(data)[:2] == [("score", HAIKU), ("score", SONNET)]
    haiku_run = data["runs"][0]
    assert (haiku_run["exit"], haiku_run["pass"], haiku_run["failing"]) == (EXIT_NO_PICK, False,
                                                                          ["excluded_leaks_max"])
    assert bar_of(read(sc.results / score_name(HAIKU)), "excluded_leaks_max")["status"] == "fail"
    sonnet = read(sc.results / score_name(SONNET))
    assert (sonnet["model"], sonnet["pass"], sonnet["gate"]) == (SONNET, True, True)
    assert data["chosen"]["score"] == SONNET


def test_c22_both_models_failing_leaves_score_without_a_pick_and_summaries_still_runs(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU, sc.leaky())
    sc.write_score(SONNET, sc.leaky())
    sc.write_summaries(HAIKU)
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_NO_PICK
    assert stdout == f"pick {path} score=none summaries={HAIKU}\n"
    assert data["chosen"] == {"score": None, "summaries": HAIKU}
    assert runs_of(data) == [("score", HAIKU), ("score", SONNET), ("summaries", HAIKU)]
    assert data["stopped"] is None


def test_c22_not_measurable_score_bar_runs_no_next_model(tmp_path: Path, capsys):
    """Every must-include page missing: `must_include_min_pct` is not_measurable, which no model fixes."""
    sc = build(tmp_path, missing=["M1", "M2", "M3", "M4"])
    sc.write_score(HAIKU)
    sc.write_score(SONNET)  # present, so only the fallback rule can keep Sonnet from running
    code, stdout = run_pick(sc, capsys, steps="score")
    path, data = pick_file(sc.results)
    assert code == EXIT_NO_PICK
    assert stdout == f"pick {path} score=none summaries=none\n"
    assert bar_of(read(sc.results / score_name(HAIKU)), "must_include_min_pct")["status"] == "not_measurable"
    assert runs_of(data) == [("score", HAIKU)]
    assert data["chosen"]["score"] is None
    assert not (sc.results / score_name(SONNET)).exists()
    assert not any(r["model"] == SONNET for r in all_cost_rows(sc.root))


def test_c22_score_sub_eval_runs_into_its_own_folder_with_its_own_cost_file(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    rows = [json.loads(x) for x in (sc.out / f"score-{HAIKU}" / "cost.jsonl").read_text(
        encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 15  # 61 labels in batches of 15, 3 reps
    assert all((r["stage"], r["model"], r["prompt_version"]) == ("score", HAIKU, SCORE_PROMPT) for r in rows)


# --- C23: the chosen summary model meets the faithfulness bars on at least 36 judged summaries, judge calibrated


def test_c23_haiku_passing_is_the_summaries_pick_on_at_least_36_judged(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert data["chosen"]["summaries"] == HAIKU
    result = read(sc.results / summaries_name(HAIKU))
    assert (result["split"], result["gate"], result["pass"]) == ("heldout", True, True)
    assert bar_of(result, "judged_summaries")["bar"] == 36
    assert result["counts"]["judged"] >= 36
    summaries = [b for b in result["bars"] if b["section"] == "summaries"]
    assert {b["key"] for b in summaries} == {"unsupported_numbers_max", "invented_facts_max", "judged_summaries"}
    assert all(b["status"] == "pass" for b in summaries)
    assert ("summaries", SONNET) not in runs_of(data)
    assert not (sc.results / summaries_name(SONNET)).exists()


def test_c23_every_summaries_result_carries_judge_calibrated_true(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, bad=["I3"])
    sc.write_summaries(SONNET)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert data["judge_calibrated"] is True
    for model in (HAIKU, SONNET):
        result = read(sc.results / summaries_name(model))
        assert result["judge_calibrated"] is True
        assert (result["judge_model"], result["judge_prompt_version"]) == (JUDGE_MODEL, JUDGE_PROMPT)


def test_c23_haiku_failing_a_quality_bar_runs_sonnet_and_picks_it(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, bad=["I3"])  # one unsupported number
    sc.write_summaries(SONNET)
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={HAIKU} summaries={SONNET}\n"
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]
    assert data["runs"][1]["failing"] == ["unsupported_numbers_max"]
    sonnet = read(sc.results / summaries_name(SONNET))
    assert (sonnet["model"], sonnet["pass"]) == (SONNET, True)
    assert data["chosen"] == {"score": HAIKU, "summaries": SONNET}


def test_c23_the_judge_never_changes_only_the_summary_model_does(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, bad=["I3"])
    sc.write_summaries(SONNET)
    run_pick(sc, capsys)
    for model in (HAIKU, SONNET):
        rows = all_cost_rows(sc.out / f"summaries-{model}")
        assert {(r["stage"], r["model"], r["prompt_version"]) for r in rows} == {
            ("summarise", model, SUM_PROMPT), ("judge", JUDGE_MODEL, JUDGE_PROMPT)}


def test_c23_short_judged_count_runs_no_next_model_and_score_keeps_its_pick(tmp_path: Path, capsys):
    """26 held-out pages missing: 35 can be judged, under 36, so `judged_summaries` fails; no model fixes it."""
    sc = build(tmp_path, missing=SHORT_BY_ONE)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    sc.write_summaries(SONNET)  # present, so only the fallback rule can keep Sonnet from running
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_NO_PICK
    assert stdout == f"pick {path} score={HAIKU} summaries=none\n"
    result = read(sc.results / summaries_name(HAIKU))
    assert bar_of(result, "judged_summaries")["status"] == "fail"
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU)]
    assert data["chosen"] == {"score": HAIKU, "summaries": None}
    assert not (sc.results / summaries_name(SONNET)).exists()
    assert not any(r["model"] == SONNET for r in all_cost_rows(sc.root))


def test_c23_exactly_36_judged_with_25_pages_missing_is_the_summaries_pick(tmp_path: Path, capsys):
    """Kirushanth's card, 11 Dec, "Match production, judge at least 36": 25 of 61 held-out pages missing
    (the Hindu's thin pages, say) leaves 36 judged, which meets the bar; Sonnet never runs."""
    sc = build(tmp_path, missing=JUST_ENOUGH)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    sc.write_summaries(SONNET)  # present, so only a wrong bar could make Sonnet run
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    result = read(sc.results / summaries_name(HAIKU))
    assert result["counts"]["judged"] == 36
    b = bar_of(result, "judged_summaries")
    assert (b["bar"], b["value"], b["status"]) == (36, 36, "pass")
    assert (code, result["pass"]) == (EXIT_PASS, True)
    assert stdout == f"pick {path} score={HAIKU} summaries={HAIKU}\n"
    assert data["chosen"] == {"score": HAIKU, "summaries": HAIKU}
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU)]


def test_c23_minor_issues_only_are_the_haiku_pick_and_sonnet_never_runs(tmp_path: Path, capsys):
    """Kirushanth's card, 13 Dec, "Judge gates major issues only": 5 minor judge issues (more than the old bar of 3) and
    no major one. Haiku passes, its result reports the 5, and Sonnet never runs."""
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, minor=["I3", "I4", "I5", "I6", "I7"])
    sc.write_summaries(SONNET)  # present, so only a wrong bar could make Sonnet run
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    result = read(sc.results / summaries_name(HAIKU))
    assert (code, result["pass"]) == (EXIT_PASS, True)
    assert result["metrics"]["minor_issues"] == 5
    assert result["metrics"]["invented_facts"] == 0
    assert "minor_issues_max" not in {b["key"] for b in result["bars"]}
    assert stdout == f"pick {path} score={HAIKU} summaries={HAIKU}\n"
    assert data["chosen"] == {"score": HAIKU, "summaries": HAIKU}
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU)]
    assert data["runs"][1]["failing"] == []
    assert not (sc.results / summaries_name(SONNET)).exists()
    assert not any(r["model"] == SONNET for r in all_cost_rows(sc.root))


def test_c23_one_major_judge_issue_fails_haiku_and_runs_sonnet(tmp_path: Path, capsys):
    """The major line still gates: one flipped negation marked major fails `invented_facts_max`."""
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, major=["I3"], minor=["I4"])
    sc.write_summaries(SONNET, minor=["I4", "I5", "I6", "I7"])
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={HAIKU} summaries={SONNET}\n"
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]
    assert data["runs"][1]["failing"] == ["invented_facts_max"]
    haiku = read(sc.results / summaries_name(HAIKU))
    assert (haiku["metrics"]["invented_facts"], haiku["metrics"]["minor_issues"]) == (1, 1)
    sonnet = read(sc.results / summaries_name(SONNET))
    assert (sonnet["pass"], sonnet["metrics"]["minor_issues"]) == (True, 4)
    assert data["chosen"] == {"score": HAIKU, "summaries": SONNET}


def test_c23_both_summary_models_failing_leaves_no_pick_with_exit_8(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, bad=["I3"])
    sc.write_summaries(SONNET, bad=["I4"])
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert code == EXIT_NO_PICK
    assert stdout == f"pick {path} score={HAIKU} summaries=none\n"
    assert data["chosen"] == {"score": HAIKU, "summaries": None}
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]


def test_c23_uncalibrated_judge_is_refused_before_any_request(tmp_path: Path, capsys, _judge: Judge):
    _judge.calibrated = False
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys)
    assert code == EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert list(sc.root.rglob("cost.jsonl")) == [], "a model was called with an uncalibrated judge"
    assert not sc.results.exists() or list(sc.results.iterdir()) == []


def test_c23_uncalibrated_judge_does_not_block_a_score_only_pick(tmp_path: Path, capsys, _judge: Judge):
    _judge.calibrated = False
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys, steps="score")
    path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={HAIKU} summaries=none\n"
    assert runs_of(data) == [("score", HAIKU)]
    assert not (sc.out / f"summaries-{HAIKU}").exists()


def test_c23_summaries_only_pick_runs_no_score_sub_eval(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    code, _stdout = run_pick(sc, capsys, steps="summaries")
    _path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert runs_of(data) == [("summaries", HAIKU)]
    assert not (sc.results / score_name(HAIKU)).exists()


# --- pre-flight: refused with exit 3 before any page fetch or model call ----------------------------------


def assert_nothing_requested(sc: Scenario) -> None:
    assert list(sc.root.rglob("cost.jsonl")) == [], "a model was called"
    assert not sc.artifacts.exists() or not any(p.is_file() for p in sc.artifacts.rglob("*")), "a page was cached"


def test_preflight_missing_excluded_ids_file_is_exit_3_with_no_request(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys, excluded=False)
    assert code == EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert_nothing_requested(sc)
    assert not sc.results.exists() or list(sc.results.iterdir()) == []


def test_preflight_candidate_without_a_price_is_exit_3_with_no_request(tmp_path: Path, capsys,
                                                                      monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pick, "CANDIDATES", (HAIKU, "claude-unpriced-9-9"))
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys)
    assert code == EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert_nothing_requested(sc)


@pytest.mark.parametrize("existing", [PICK_NAME, score_name(HAIKU), summaries_name(HAIKU)])
def test_preflight_existing_result_file_is_exit_3_kept_and_no_request(tmp_path: Path, capsys, existing: str):
    sc = happy(tmp_path)
    sc.results.mkdir()
    planted = sc.results / existing
    planted.write_text('{"planted": true}\n', encoding="utf-8")
    code, stdout = run_pick(sc, capsys)
    assert code == EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert planted.read_text(encoding="utf-8") == '{"planted": true}\n'
    assert sorted(p.name for p in sc.results.iterdir()) == [existing]
    assert_nothing_requested(sc)


@pytest.mark.parametrize("steps", ["score,cluster", "summarise", "", "score,,summaries"])
def test_preflight_steps_naming_anything_but_score_and_summaries_is_exit_3(tmp_path: Path, capsys, steps: str):
    sc = happy(tmp_path)
    code, stdout = run_pick(sc, capsys, steps=steps)
    assert code == EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert_nothing_requested(sc)


# --- the stop rules: a cost cap or an error stops everything; a failing step stops nothing -----------------


def test_stop_cost_cap_in_score_stops_the_pick_with_exit_2_and_no_later_sub_eval(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU, first_usage=HUGE)
    sc.write_score(SONNET)
    sc.write_summaries(HAIKU)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_COST_CAP
    assert data["stopped"] == {"exit": EXIT_COST_CAP, "step": "score", "model": HAIKU}
    assert runs_of(data) == [("score", HAIKU)]
    assert data["runs"][0]["exit"] == EXIT_COST_CAP
    assert data["chosen"] == {"score": None, "summaries": None}
    rows = all_cost_rows(sc.root)
    assert len(rows) == 1, "a call was made after the cost cap"
    assert not (sc.out / f"score-{SONNET}").exists() and not (sc.out / f"summaries-{HAIKU}").exists()


def test_stop_cost_cap_in_summaries_keeps_the_score_pick_and_runs_no_sonnet(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, usage=HUGE)
    sc.write_summaries(SONNET)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_COST_CAP
    assert data["stopped"] == {"exit": EXIT_COST_CAP, "step": "summaries", "model": HAIKU}
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU)]
    assert data["chosen"]["score"] == HAIKU and data["chosen"]["summaries"] is None
    assert not (sc.results / summaries_name(HAIKU)).exists()
    assert not (sc.out / f"summaries-{SONNET}").exists()


def test_stop_error_in_a_sub_eval_stops_the_pick_with_exit_1(tmp_path: Path, capsys):
    """A missing recorded reply is the offline stand-in for an API error (exit 1)."""
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_score(SONNET)
    sc.write_summaries(HAIKU)
    (sc.replies / f"score-{HAIKU}" / "rep-2" / "score-0.json").unlink()
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_ERROR
    assert data["stopped"] == {"exit": EXIT_ERROR, "step": "score", "model": HAIKU}
    assert runs_of(data) == [("score", HAIKU)]
    assert not (sc.out / f"score-{SONNET}").exists() and not (sc.out / f"summaries-{HAIKU}").exists()
    assert not any(r["model"] in (SONNET, JUDGE_MODEL) for r in all_cost_rows(sc.root))


def test_stop_each_sub_eval_has_its_own_cost_file(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU, sc.leaky())
    sc.write_score(SONNET)
    sc.write_summaries(HAIKU, bad=["I3"])
    sc.write_summaries(SONNET)
    run_pick(sc, capsys)
    files = sorted(p.relative_to(sc.out).as_posix() for p in sc.out.rglob("cost.jsonl"))
    assert files == [f"score-{HAIKU}/cost.jsonl", f"score-{SONNET}/cost.jsonl", f"summaries-{HAIKU}/cost.jsonl",
                     f"summaries-{SONNET}/cost.jsonl"]
    assert {r["model"] for r in all_cost_rows(sc.out / f"score-{SONNET}")} == {SONNET}


# --- the pick file ------------------------------------------------------------------------------------------


def test_pickfile_keys_and_header(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert set(data) == PICK_KEYS
    assert (data["version"], data["kind"], data["split"]) == (1, "pick", "heldout")
    assert data["candidates"] == [HAIKU, SONNET]
    assert data["git_sha"] == FAKE_SHA
    assert data["now"] and data["stopped"] is None
    assert data["judge"]["model"] == JUDGE_MODEL
    assert data["judge"]["prompt_version"] == JUDGE_PROMPT
    assert data["judge"]["effort"] == "medium"
    assert data["judge"]["prompt_sha256"] == sha_file(REPO / "pipeline" / "eval" / "judge_v1.md")


def test_pickfile_runs_name_their_results_with_matching_hashes_and_costs(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU, sc.leaky())
    sc.write_score(SONNET)
    sc.write_summaries(HAIKU)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert len(data["runs"]) == 3
    for run in data["runs"]:
        assert set(run) == RUN_KEYS
        result = sc.results / run["result"]
        assert result.is_file()
        assert run["result_sha256"] == sha_file(result)
        assert run["pass"] is read(result)["pass"]
        rows = all_cost_rows(sc.out / f"{run['step']}-{run['model']}")
        assert run["cost_usd"] == pytest.approx(sum(r["usd"] for r in rows))
    assert data["cost_usd"] == pytest.approx(sum(r["usd"] for r in all_cost_rows(sc.out)))


def test_pickfile_measured_sums_every_cost_row_per_stage_and_model(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    got = {(m["stage"], m["model"]): m for m in data["measured"]}
    assert all(set(m) == MEASURED_KEYS for m in data["measured"])
    assert set(got) == {("score", HAIKU), ("summarise", HAIKU), ("judge", JUDGE_MODEL)}
    rows = all_cost_rows(sc.out)
    for (stage, model), m in got.items():
        mine = [r for r in rows if (r["stage"], r["model"]) == (stage, model)]
        assert m["calls"] == len(mine)
        assert m["input_tokens"] == sum(r["input_tokens"] for r in mine)
        assert m["output_tokens"] == sum(r["output_tokens"] for r in mine)
        assert m["usd"] == pytest.approx(sum(r["usd"] for r in mine))
    assert got[("score", HAIKU)]["calls"] == 15
    assert got[("summarise", HAIKU)]["calls"] == 61 and got[("judge", JUDGE_MODEL)]["calls"] == 61


def test_pickfile_format_sorted_keys_two_space_indent_trailing_newline(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    assert path.read_text(encoding="utf-8") == json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_pickfile_holds_no_title_url_summary_or_source_text(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    text = pick_file(sc.results)[0].read_text(encoding="utf-8")
    for needle in (syn.HOST, "quillmoor", "lantern", SOURCE_MARK, SUMMARY_MARK, syn.BLURB_MARK, syn.REASON_MARK,
                   "Invented headline"):
        assert needle not in text
    for row in sc.heldout:
        assert row.id not in text and story_id(row.url) not in text


def test_pickfile_never_overwrites_and_results_name_the_run_minute(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    assert sorted(p.name for p in sc.results.iterdir()) == sorted(
        [PICK_NAME, score_name(HAIKU), summaries_name(HAIKU)])


# --- pick-import ----------------------------------------------------------------------------------------------


def head_sha() -> str:
    done = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True, timeout=30)
    return done.stdout.strip()


def make_artifact(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, *, sha: str | None = None,
                  sonnet_score: bool = False) -> Path:
    """The unzipped dev-run-<n> folder: an offline pick whose results went to <artifact>/eval/results/."""
    monkeypatch.setenv("GITHUB_SHA", sha if sha is not None else head_sha())
    sc = build(tmp_path / "run")
    if sonnet_score:
        sc.write_score(HAIKU, sc.leaky())
        sc.write_score(SONNET)
    else:
        sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    artifact = tmp_path / "unzipped" / "dev-run-7"
    code, _out = run_pick(sc, capsys, results=artifact / "eval" / "results")
    assert code == EXIT_PASS
    return artifact


def import_argv(artifact: Path, results: Path) -> list[str]:
    return ["pick-import", "--artifact", str(artifact), "--results", str(results)]


def run_import(artifact: Path, results: Path, capsys) -> tuple[int, str]:
    code = main(import_argv(artifact, results))
    return code, capsys.readouterr().out


def rewrite(path: Path, change: Callable[[dict[str, Any]], None]) -> None:
    data = read(path)
    change(data)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def rehash(artifact: Path) -> None:
    """Point the pick file's result_sha256 at each result's current bytes, so only the rule under test fails."""
    folder = artifact / "eval" / "results"
    pick_path = next(folder.glob("pick-*.json"))

    def fix(data: dict[str, Any]) -> None:
        for run in data["runs"]:
            run["result_sha256"] = sha_file(folder / run["result"])

    rewrite(pick_path, fix)


def assert_nothing_copied(results: Path, before: Sequence[str] = ()) -> None:
    now = sorted(p.name for p in results.iterdir()) if results.exists() else []
    assert now == sorted(before), f"pick-import copied files: {now}"


@pytest.fixture
def at_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO)  # the git_sha ancestor check reads this checkout


def test_import_good_artifact_is_copied_byte_for_byte(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch, sonnet_score=True)
    results = tmp_path / "checkout-results"
    code, _out = run_import(artifact, results, capsys)
    assert code == EXIT_PASS
    src = sorted((artifact / "eval" / "results").iterdir())
    assert sorted(p.name for p in results.iterdir()) == [p.name for p in src]
    for p in src:
        assert (results / p.name).read_bytes() == p.read_bytes()


def test_import_accepts_an_empty_dev_runs_folder(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    (artifact / "dev" / "runs").mkdir(parents=True)
    results = tmp_path / "checkout-results"
    code, _out = run_import(artifact, results, capsys)
    assert code == EXIT_PASS
    assert (results / PICK_NAME).is_file()


def test_import_hash_mismatch_is_exit_3_and_copies_nothing(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    target = artifact / "eval" / "results" / score_name(HAIKU)
    target.write_bytes(target.read_bytes() + b"\n")
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


@pytest.mark.parametrize("extra", ["eval/results/notes.json", "eval/results/readme.txt", "dev/runs/x.json",
                                   "other.json"])
def test_import_extra_file_is_exit_3_and_copies_nothing(tmp_path: Path, capsys, monkeypatch, at_repo, extra: str):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    path = artifact / extra
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"version": 1, "kind": "score"}\n', encoding="utf-8")
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


def test_import_symlink_is_exit_3_and_copies_nothing(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    folder = artifact / "eval" / "results"
    target = folder / score_name(HAIKU)
    moved = tmp_path / "elsewhere.json"
    shutil.move(target, moved)
    target.symlink_to(moved)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


def test_import_dev_split_result_is_exit_3_and_copies_nothing(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)

    def to_dev(d: dict[str, Any]) -> None:
        d["split"], d["gate"] = "dev", False

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), to_dev)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


def test_import_summaries_result_with_judge_uncalibrated_is_exit_3(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)

    def uncalibrate(d: dict[str, Any]) -> None:
        d["judge_calibrated"] = False

    rewrite(artifact / "eval" / "results" / summaries_name(HAIKU), uncalibrate)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


def test_import_per_story_filled_is_exit_3(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)

    def fill(d: dict[str, Any]) -> None:
        d["per_story"] = [{"id": "x"}]

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), fill)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, _out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT
    assert_nothing_copied(results)


def test_import_git_sha_not_an_ancestor_of_head_is_exit_3(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch, sha=FAKE_SHA)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert_nothing_copied(results)


def test_import_result_git_sha_differing_from_the_pick_file_is_exit_3(tmp_path: Path, capsys, monkeypatch,
                                                                       at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)

    def other_sha(d: dict[str, Any]) -> None:
        d["git_sha"] = FAKE_SHA

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), other_sha)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, _out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT
    assert_nothing_copied(results)


def test_import_two_pick_files_is_exit_3(tmp_path: Path, capsys, monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    folder = artifact / "eval" / "results"
    shutil.copyfile(folder / PICK_NAME, folder / "pick-20261211T0131Z.json")
    results = tmp_path / "checkout-results"
    code, _out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT
    assert_nothing_copied(results)


def test_import_file_already_in_results_is_exit_3_kept_and_nothing_else_copied(tmp_path: Path, capsys,
                                                                                monkeypatch, at_repo):
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    results = tmp_path / "checkout-results"
    results.mkdir()
    (results / score_name(HAIKU)).write_text('{"planted": true}\n', encoding="utf-8")
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:")
    assert (results / score_name(HAIKU)).read_text(encoding="utf-8") == '{"planted": true}\n'
    assert_nothing_copied(results, [score_name(HAIKU)])


def test_import_leaves_out_a_file_results_already_holds_byte_for_byte(tmp_path: Path, capsys, monkeypatch,
                                                                       at_repo):
    """README "`pick-import`", as built: dev-run uploads all of `eval/results/`, so a file the checkout's
    `--results` already holds byte for byte (E3's committed calibration result) is neither checked as part of
    the pick nor copied, and the import still passes. Its bytes would fail the pick's own checks (kind
    `calibration`, no `split`), so it must be skipped, not checked."""
    artifact = make_artifact(tmp_path, capsys, monkeypatch)
    committed = b'{"kind": "calibration", "pass": true, "version": 1}\n'
    name = "calibration-judge_v1-20261211T0000Z.json"
    results = tmp_path / "checkout-results"
    results.mkdir()
    (results / name).write_bytes(committed)
    (artifact / "eval" / "results" / name).write_bytes(committed)
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_PASS, out
    assert sorted(p.name for p in results.iterdir()) == sorted(
        [name, PICK_NAME, score_name(HAIKU), summaries_name(HAIKU)])
    assert (results / name).read_bytes() == committed
    for p in (artifact / "eval" / "results").iterdir():
        assert (results / p.name).read_bytes() == p.read_bytes()


# --- pick-import's leak scan: held-out ids only in id-list fields (Kirushanth's card, 11 Dec, "Match production,
# judge at least 36") -----------------------------------------------------------------------------------------------
#
# A held-out result names its missing pages by label id (`missing[].id`, score and summaries), its unjudged
# summaries by story id (`unjudged`) and its blurb stories by story id (`from_blurb.story_ids`). Those ids are
# held-out ids, and with up to 25 pages allowed missing (most Hindu pages stay `thin_source`), the import must
# accept them there. A held-out id anywhere else, or a held-out title or URL anywhere (an id-list field
# included), is still refused (E2's leak scan). The scan reads the held-out rows from `pick.HELDOUT_LABELS` and
# `pick.HELDOUT_MANIFEST` (module attributes, read at call time), pointed here at the synthetic files.

GONE = "I44"  # no page: missing in both results
UNJUDGED = "I12"  # its judge reply is not valid JSON, twice: unjudged
BLURBED = "I30"  # a paywalled page with a 40+ word blurb: summarised and judged from the blurb


def paywalled_html(name: str) -> str:
    """Marked not free (schema.org); the meta description is the blurb (over 40 words, holds the 42),
    the body only a teaser."""
    ld = '<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>'
    return (f'<html><head><title>x</title>{ld}<meta property="og:description" content="{source_text(name)}">'
            "</head><body><article><p>subscribe to keep reading.</p></article></body></html>")


def id_artifact(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> tuple[Scenario, Path]:
    """A passing pick whose results list held-out ids in all three id-list fields, with the leak scan pointed at
    the synthetic held-out half."""
    monkeypatch.setenv("GITHUB_SHA", head_sha())
    sc = build(tmp_path / "run", missing=[GONE])
    (sc.pages / f"{sc.row(BLURBED).id}.html").write_text(paywalled_html(BLURBED), encoding="utf-8")
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    bad = sc.replies / f"summaries-{HAIKU}" / f"judge-{story_id(sc.row(UNJUDGED).url)}.json"
    write_json(bad, recorded("not json {", model=JUDGE_MODEL, prompt=JUDGE_PROMPT,
                             request_id="req_synthetic_judge_bad", usage=SMALL))
    artifact = tmp_path / "unzipped" / "dev-run-9"
    code, out = run_pick(sc, capsys, results=artifact / "eval" / "results")
    assert code == EXIT_PASS, out
    monkeypatch.setattr(pick, "HELDOUT_LABELS", sc.labels)
    monkeypatch.setattr(pick, "HELDOUT_MANIFEST", sc.manifest)
    return sc, artifact


def test_import_held_out_ids_in_id_list_fields_are_allowed(tmp_path: Path, capsys, monkeypatch, at_repo):
    sc, artifact = id_artifact(tmp_path, capsys, monkeypatch)
    folder = artifact / "eval" / "results"
    score, summaries = read(folder / score_name(HAIKU)), read(folder / summaries_name(HAIKU))
    # the precondition: each id-list field really holds a held-out id
    assert [m["id"] for m in score["missing"]] == [sc.row(GONE).id]
    assert [m["id"] for m in summaries["missing"]] == [sc.row(GONE).id]
    assert summaries["unjudged"] == [story_id(sc.row(UNJUDGED).url)]
    assert summaries["from_blurb"]["story_ids"] == [story_id(sc.row(BLURBED).url)]
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_PASS, out
    src = sorted(folder.iterdir())
    assert sorted(p.name for p in results.iterdir()) == [p.name for p in src]
    for p in src:
        assert (results / p.name).read_bytes() == p.read_bytes()


def _plant(where: str, value: Callable[[Scenario], str]) -> Callable[[Scenario, dict[str, Any]], None]:
    def change(sc: Scenario, d: dict[str, Any]) -> None:
        v = value(sc)
        if where == "missing.id":
            d["missing"].append({"id": v, "reason": "gone"})
        elif where == "missing.reason":
            d["missing"][0]["reason"] = v
        elif where == "unjudged":
            d["unjudged"].append(v)
        elif where == "from_blurb.story_ids":
            d["from_blurb"]["story_ids"].append(v)
        else:
            d[where] = v
    return change


def _title(sc: Scenario) -> str:
    return sc.row("I7").title


def _url(sc: Scenario) -> str:
    return sc.row("I7").url


def _label_id(sc: Scenario) -> str:
    return sc.row("I7").id


def _story_id(sc: Scenario) -> str:
    return story_id(sc.row("I7").url)


@pytest.mark.parametrize(("where", "value"), [
    ("unjudged", _title),
    ("from_blurb.story_ids", _title),
    ("missing.id", _title),
    ("unjudged", _url),
    ("from_blurb.story_ids", _url),
    ("missing.id", _url),
    ("missing.reason", _label_id),
    ("missing.reason", _title),
    ("note", _label_id),
    ("note", _story_id),
    ("note", _url),
    ("note", _title),
], ids=lambda x: x if isinstance(x, str) else x.__name__.strip("_"))
def test_import_held_out_text_or_an_id_outside_an_id_list_field_is_still_refused(
        tmp_path: Path, capsys, monkeypatch, at_repo, where: str, value: Callable[[Scenario], str]):
    sc, artifact = id_artifact(tmp_path, capsys, monkeypatch)
    plant = _plant(where, value)
    rewrite(artifact / "eval" / "results" / summaries_name(HAIKU), lambda d: plant(sc, d))
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:"), out
    assert _title(sc) not in out and _url(sc) not in out
    assert_nothing_copied(results)


@pytest.mark.parametrize("where", ["note", "missing.reason"])
def test_import_control_a_dev_row_in_the_same_places_is_accepted(tmp_path: Path, capsys, monkeypatch, at_repo,
                                                                 where: str):
    """The control for the refusals above: the same plant with a dev-half row (never held out) passes, so a
    refusal there is the leak scan's, not the planted key's."""
    sc, artifact = id_artifact(tmp_path, capsys, monkeypatch)
    dev = sc.row("D1")
    value = f"{dev.id} {story_id(dev.url)} {dev.url} {dev.title}"
    plant = _plant(where, lambda _sc: value)
    rewrite(artifact / "eval" / "results" / summaries_name(HAIKU), lambda d: plant(sc, d))
    rehash(artifact)
    code, out = run_import(artifact, tmp_path / "checkout-results", capsys)
    assert code == EXIT_PASS, out


def test_import_held_out_id_in_the_score_result_outside_missing_is_still_refused(tmp_path: Path, capsys,
                                                                                 monkeypatch, at_repo):
    sc, artifact = id_artifact(tmp_path, capsys, monkeypatch)

    def plant(d: dict[str, Any]) -> None:
        d["note"] = sc.row("I7").id

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), plant)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:"), out
    assert_nothing_copied(results)


def test_import_held_out_id_in_the_pick_file_is_still_refused(tmp_path: Path, capsys, monkeypatch, at_repo):
    """The pick file has no id-list field: ids, counts, hashes and numbers of runs only, never a story's id."""
    sc, artifact = id_artifact(tmp_path, capsys, monkeypatch)

    def plant(d: dict[str, Any]) -> None:
        d["note"] = sc.row("I7").id

    rewrite(artifact / "eval" / "results" / PICK_NAME, plant)
    results = tmp_path / "checkout-results"
    code, out = run_import(artifact, results, capsys)
    assert code == EXIT_BAD_INPUT and out.startswith("error:"), out
    assert_nothing_copied(results)


# --- cost-report and docs/cost.md (check: measured cost under $1 with room, Locked line proposal) ------------

# The committed 11 Dec recording, priced with config/prices.toml (cache writes at the 5-minute rate):
# computed here from its replies' usage, never from an implementation.
REC_TOTAL = 0.022577565
REC_CLUSTER = 0.0062305
REC_SCORE = 0.008794325
REC_SUMMARISE = 0.00755274


def recording_usage() -> dict[str, dict[str, int]]:
    """Per stage (cluster, score, summarise): calls and the four usage counts, from the replies."""
    out: dict[str, dict[str, int]] = {}
    for path in sorted((RECORDING / "replies").glob("*.json")):
        stage = path.name.split("-")[0]
        usage = read(path)["response"]["usage"]
        acc = out.setdefault(stage, {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                     "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})
        acc["calls"] += 1
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            acc[key] += int(usage[key])
    return out


def priced_recording() -> dict[str, float]:
    """Each stage's dollars, from the replies' usage and config/prices.toml (cache writes at the 5-minute rate)."""
    import tomllib

    rates = tomllib.loads((REPO / "config" / "prices.toml").read_text(encoding="utf-8"))
    rate = rates["models"][HAIKU]["standard"]
    return {stage: (u["input_tokens"] * rate["input"] + u["output_tokens"] * rate["output"]
                    + u["cache_read_input_tokens"] * rate["cache_read"]
                    + u["cache_creation_input_tokens"] * rate["cache_write_5m"]) / 1_000_000
            for stage, u in recording_usage().items()}


def haiku_stages(score_calls: int = 15, summaries: int = 61) -> tuple[pick.MeasuredStage, ...]:
    return (
        pick.MeasuredStage("score", HAIKU, score_calls, 30_000, 20_000, 0, 0, 0.0130),
        pick.MeasuredStage("summarise", HAIKU, summaries, 120_000, 110_000, 0, 0, 0.0671),
        pick.MeasuredStage("judge", JUDGE_MODEL, summaries, 400_000, 90_000, 0, 0, 3.4),
    )


def sonnet_summary_stages() -> tuple[pick.MeasuredStage, ...]:
    return haiku_stages() + (
        pick.MeasuredStage("summarise", SONNET, 61, 120_000, 110_000, 0, 0, 1.3115),  # $0.0215 a summary
        pick.MeasuredStage("judge", JUDGE_MODEL, 61, 400_000, 90_000, 0, 0, 3.4),
    )


def a_pick(chosen: Mapping[str, str | None], stages: tuple[pick.MeasuredStage, ...]) -> pick.PickResult:
    runs = (
        pick.StepRun("score", HAIKU, 0, score_name(HAIKU), "a" * 64, True, (), 0.013),
        pick.StepRun("summaries", HAIKU, 0, summaries_name(HAIKU), "b" * 64, True, (), 3.47),
    )
    return pick.PickResult(now=syn.NOW_ARG, git_sha=FAKE_SHA, judge_calibrated=True, runs=runs, chosen=dict(chosen),
                           measured=stages, cost_usd=3.483)


def table_line(text: str, step: str) -> str:
    found = [line for line in text.splitlines() if line.lstrip().startswith(f"| {step}")]
    assert found, f"no table row for {step} in docs/cost.md"
    return found[0]


def test_cost_report_measured_table_reproduces_the_11_dec_recording():
    text = pick.cost_report(a_pick({"score": HAIKU, "summaries": HAIKU}, haiku_stages()), RECORDING)
    cluster = table_line(text, "Cluster")
    for cell in ("21,180", "8,225", "$0.0062"):
        assert cell in cluster
    score = table_line(text, "Score")
    for cell in ("| 9 |", "16,789", "14,280", "1,785", "13,499", "$0.0088"):
        assert cell in score
    summarise = table_line(text, "Summarise")
    for cell in ("| 7 |", "8,608", "7,344", "1,224", "12,931", "$0.0076"):
        assert cell in summarise
    assert "$0.0226" in text and "0.022577565" in text


def test_cost_report_has_per_call_by_model_and_a_locked_line_proposal():
    text = pick.cost_report(a_pick({"score": HAIKU, "summaries": HAIKU}, haiku_stages()), RECORDING)
    assert "Locked" in text
    assert HAIKU in text or "Haiku 5.5" in text
    assert score_name(HAIKU) in text and summaries_name(HAIKU) in text
    assert JUDGE_MODEL in text  # the judge's measured cost a call is shown with the others


def test_cost_report_holds_no_synthetic_or_article_text():
    text = pick.cost_report(a_pick({"score": HAIKU, "summaries": HAIKU}, haiku_stages()), RECORDING)
    for needle in (syn.HOST, "quillmoor", SOURCE_MARK, SUMMARY_MARK, "http://", "https://news."):
        assert needle not in text


def test_cost_project_daily_haiku_uses_the_recording_and_reproduces_its_total():
    priced = priced_recording()  # this file's constants, checked against the committed recording first
    assert priced["cluster"] == pytest.approx(REC_CLUSTER, abs=1e-12)
    assert priced["score"] == pytest.approx(REC_SCORE, abs=1e-12)
    assert priced["summarise"] == pytest.approx(REC_SUMMARISE, abs=1e-12)
    assert read(RECORDING / "manifest.json")["cost_usd"] == REC_TOTAL
    got = pick.project_daily(RECORDING, {"score": HAIKU, "summaries": HAIKU}, haiku_stages(), 7)
    assert set(got) == {"cluster", "score", "summarise", "total"}
    assert got["cluster"] == pytest.approx(REC_CLUSTER, abs=1e-9)
    assert got["score"] == pytest.approx(REC_SCORE, abs=1e-9)
    assert got["summarise"] == pytest.approx(REC_SUMMARISE, abs=1e-9)
    assert got["total"] == pytest.approx(REC_TOTAL, abs=1e-9)


def test_cost_project_daily_scales_summaries_by_story_count():
    got = pick.project_daily(RECORDING, {"score": HAIKU, "summaries": HAIKU}, haiku_stages(), 20)
    assert got["summarise"] == pytest.approx(REC_SUMMARISE / 7 * 20, abs=1e-9)
    assert got["total"] == pytest.approx(REC_CLUSTER + REC_SCORE + REC_SUMMARISE / 7 * 20, abs=1e-9)
    assert got["total"] < 1.0


def test_cost_project_daily_sonnet_uses_the_evals_measured_cost_a_call():
    got = pick.project_daily(RECORDING, {"score": HAIKU, "summaries": SONNET}, sonnet_summary_stages(), 20)
    assert got["cluster"] == pytest.approx(REC_CLUSTER, abs=1e-9)
    assert got["score"] == pytest.approx(REC_SCORE, abs=1e-9)
    assert got["summarise"] == pytest.approx(20 * 1.3115 / 61, abs=1e-9)


def test_cost_project_daily_sonnet_score_keeps_the_recordings_call_count():
    stages = haiku_stages() + (pick.MeasuredStage("score", SONNET, 15, 30_000, 20_000, 0, 0, 0.291),)
    got = pick.project_daily(RECORDING, {"score": SONNET, "summaries": HAIKU}, stages, 7)
    assert got["score"] == pytest.approx(9 * 0.291 / 15, abs=1e-9)
    assert got["summarise"] == pytest.approx(REC_SUMMARISE, abs=1e-9)


def test_cost_measured_stage_usd_per_call():
    assert pick.MeasuredStage("judge", JUDGE_MODEL, 4, 0, 0, 0, 0, 0.2).usd_per_call == pytest.approx(0.05)


def write_cost_rows(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(dict(r)) + "\n" for r in rows), encoding="utf-8")


def cost_row(stage: str, model: str, prompt: str, usd: float, i: int = 10, o: int = 5) -> dict[str, Any]:
    return {"stage": stage, "prompt_version": prompt, "model": model, "input_tokens": i, "output_tokens": o,
            "cache_read_input_tokens": 1, "cache_creation_input_tokens": 2, "usd": usd,
            "request_id": "req_synthetic", "at": "2026-12-11T01:30:00Z"}


def test_cost_measured_sums_every_cost_file_per_stage_and_model(tmp_path: Path):
    write_cost_rows(tmp_path / f"score-{HAIKU}" / "cost.jsonl",
                    [cost_row("score", HAIKU, SCORE_PROMPT, 0.001), cost_row("score", HAIKU, SCORE_PROMPT, 0.002)])
    write_cost_rows(tmp_path / f"summaries-{HAIKU}" / "cost.jsonl",
                    [cost_row("summarise", HAIKU, SUM_PROMPT, 0.003),
                     cost_row("judge", JUDGE_MODEL, JUDGE_PROMPT, 0.05)])
    write_cost_rows(tmp_path / f"summaries-{SONNET}" / "cost.jsonl",
                    [cost_row("summarise", SONNET, SUM_PROMPT, 0.02),
                     cost_row("judge", JUDGE_MODEL, JUDGE_PROMPT, 0.07)])
    got = {(m.stage, m.model): m for m in pick.measured(tmp_path)}
    assert set(got) == {("score", HAIKU), ("summarise", HAIKU), ("summarise", SONNET), ("judge", JUDGE_MODEL)}
    s = got[("score", HAIKU)]
    assert (s.calls, s.input_tokens, s.output_tokens, s.cache_read_input_tokens, s.cache_creation_input_tokens) == (
        2, 20, 10, 2, 4)
    assert s.usd == pytest.approx(0.003)
    j = got[("judge", JUDGE_MODEL)]
    assert j.calls == 2 and j.usd == pytest.approx(0.12)


def committed_pick(tmp_path: Path, capsys, *, score_ok: bool = True) -> tuple[Path, Path]:
    """An offline pick (results in <tmp>/results), as the committed pick file and its sub-results."""
    sc = build(tmp_path / "run")
    sc.write_score(HAIKU, sc.correct() if score_ok else sc.leaky())
    if not score_ok:
        sc.write_score(SONNET, sc.leaky())
    sc.write_summaries(HAIKU)
    run_pick(sc, capsys)
    return sc.results / PICK_NAME, sc.results


def cost_report_argv(pick_file_: Path, results: Path, out: Path, recording: Path = RECORDING) -> list[str]:
    return ["cost-report", "--pick", str(pick_file_), "--recording", str(recording), "--results", str(results),
            "--out", str(out)]


def test_cost_report_cli_writes_docs_cost_md_from_the_pick_and_the_recording(tmp_path: Path, capsys):
    pick_path, results = committed_pick(tmp_path, capsys)
    out = tmp_path / "docs" / "cost.md"
    out.parent.mkdir()
    code = main(cost_report_argv(pick_path, results, out))
    assert code == EXIT_PASS
    text = out.read_text(encoding="utf-8")
    assert "0.022577565" in text and "$0.0226" in text
    assert "Locked" in text and PICK_NAME in text and score_name(HAIKU) in text and summaries_name(HAIKU) in text
    for needle in (syn.HOST, "quillmoor", SOURCE_MARK, SUMMARY_MARK):
        assert needle not in text


def test_cost_report_cli_pick_with_a_step_without_a_pick_is_exit_3(tmp_path: Path, capsys):
    pick_path, results = committed_pick(tmp_path, capsys, score_ok=False)
    assert read(pick_path)["chosen"]["score"] is None
    out = tmp_path / "cost.md"
    code = main(cost_report_argv(pick_path, results, out))
    assert code == EXIT_BAD_INPUT
    assert not out.exists()


def test_cost_report_cli_existing_out_is_exit_3_and_kept(tmp_path: Path, capsys):
    pick_path, results = committed_pick(tmp_path, capsys)
    out = tmp_path / "cost.md"
    out.write_text("his earlier report\n", encoding="utf-8")
    code = main(cost_report_argv(pick_path, results, out))
    assert code == EXIT_BAD_INPUT
    assert out.read_text(encoding="utf-8") == "his earlier report\n"


def test_cost_report_cli_recording_whose_usage_does_not_add_up_is_exit_3(tmp_path: Path, capsys):
    pick_path, results = committed_pick(tmp_path, capsys)
    copy = tmp_path / "recording"
    shutil.copytree(RECORDING, copy)

    def more_output(d: dict[str, Any]) -> None:
        d["response"]["usage"]["output_tokens"] += 1000

    rewrite(copy / "replies" / "score-3.json", more_output)
    out = tmp_path / "cost.md"
    code = main(cost_report_argv(pick_path, results, out, recording=copy))
    assert code == EXIT_BAD_INPUT
    assert not out.exists()


# --- units named in pick.py's docstrings ------------------------------------------------------------------------


@pytest.mark.parametrize(("step", "failing", "expected"), [
    ("score", [("excluded_leaks_max", "fail")], True),
    ("score", [("agreement_min_pct", "fail"), ("flips_max_pct", "fail")], True),
    ("score", [("must_include_min_pct", "fail")], True),
    ("score", [("must_include_min_pct", "not_measurable")], False),
    ("score", [("agreement_min_pct", "fail"), ("excluded_leaks_max", "not_measurable")], False),
    ("summaries", [("unsupported_numbers_max", "fail")], True),
    ("summaries", [("invented_facts_max", "fail")], True),
    ("summaries", [("invented_facts_max", "fail"), ("unsupported_numbers_max", "fail")], True),
    ("summaries", [("judged_summaries", "fail")], False),
    ("summaries", [("unsupported_numbers_max", "fail"), ("judged_summaries", "fail")], False),
    ("summaries", [("invented_facts_max", "not_measurable")], False),
])
def test_unit_fallback_ok(step: str, failing: list[tuple[str, str]], expected: bool):
    assert pick.fallback_ok(step, failing) is expected


def test_unit_pick_path_uses_the_utc_minute(tmp_path: Path):
    assert pick.pick_path(tmp_path, syn.NOW) == tmp_path / PICK_NAME


# --- owner readings still open ------------------------------------------------------------------------------------

# Judge usage that brings one summaries eval to about $3.6 (61 x $0.058 on Opus, plus small Haiku
# summaries): past the $1 plain cap, under $6 with the last $0.17 reservation.
MID_JUDGE = {"input_tokens": 7_000, "output_tokens": 1_500, "cache_read_input_tokens": 0,
             "cache_creation_input_tokens": 0}
# About $7.1 for one summaries eval: past $6.
HIGH_JUDGE = {"input_tokens": 7_000, "output_tokens": 4_400, "cache_read_input_tokens": 0,
              "cache_creation_input_tokens": 0}


def test_reading_summaries_inside_pick_runs_to_a_pass_under_6_dollars(tmp_path: Path, capsys):
    assert dict(pick.RUN_CAP_USD) == {"score": 1.00, "summaries": 6.00}
    assert meter.RUN_CAP_USD == 1.0
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, judge_usage=MID_JUDGE)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_PASS
    assert data["chosen"]["summaries"] == HAIKU
    spent = sum(r["usd"] for r in all_cost_rows(sc.out / f"summaries-{HAIKU}"))
    assert 1.0 < spent < 6.0


def test_reading_plain_summaries_keeps_the_1_dollar_cap(tmp_path: Path, capsys):
    """The same replies through plain `summaries` stop at the $1 cap (exit 2): only `pick` sets $6."""
    sc = build(tmp_path)
    sc.write_summaries(HAIKU, judge_usage=MID_JUDGE)
    out = tmp_path / "evals" / "2026-12-11" / "plain-1"
    code = main(["summaries", "--now", syn.NOW_ARG, "--out", str(out), "--model", HAIKU, "--prompt", SUM_PROMPT,
                 "--labels", str(sc.labels), "--manifest", str(sc.manifest), "--bars", str(sc.bars),
                 "--results", str(sc.results), "--artifacts", str(tmp_path / "cache" / "plain-1"),
                 "--sources", str(sc.sources), "--replies", str(sc.replies / f"summaries-{HAIKU}"),
                 "--pages", str(sc.pages)])
    capsys.readouterr()
    assert code == EXIT_COST_CAP
    spent = sum(r["usd"] for r in all_cost_rows(out))
    assert spent <= 1.0 + 1e-9
    # the pick's summaries sub-eval runs the same replies to the end under its own cap
    sc2 = build(tmp_path / "pick")
    sc2.write_score(HAIKU)
    sc2.write_summaries(HAIKU, judge_usage=MID_JUDGE)
    assert run_pick(sc2, capsys)[0] == EXIT_PASS


def test_reading_summaries_inside_pick_stops_with_exit_2_past_6_dollars(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, judge_usage=HIGH_JUDGE)
    sc.write_summaries(SONNET)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_COST_CAP
    assert data["stopped"] == {"exit": EXIT_COST_CAP, "step": "summaries", "model": HAIKU}
    spent = sum(r["usd"] for r in all_cost_rows(sc.out / f"summaries-{HAIKU}"))
    assert 1.0 < spent <= 6.0 + 1e-9
    assert not (sc.out / f"summaries-{SONNET}").exists()


def test_reading_score_inside_pick_keeps_the_1_dollar_cap(tmp_path: Path, capsys):
    """A first score call of $0.80 then $0.30 ones: past $1 on the second, so the pick stops with exit 2."""
    sc = build(tmp_path)
    eighty = {"input_tokens": 0, "output_tokens": 1_600_000, "cache_read_input_tokens": 0,
              "cache_creation_input_tokens": 0}
    thirty = {"input_tokens": 0, "output_tokens": 600_000, "cache_read_input_tokens": 0,
              "cache_creation_input_tokens": 0}
    sc.write_score(HAIKU, usage=thirty, first_usage=eighty)
    sc.write_summaries(HAIKU)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert code == EXIT_COST_CAP
    assert data["stopped"] == {"exit": EXIT_COST_CAP, "step": "score", "model": HAIKU}
    assert len(all_cost_rows(sc.out)) == 2, "a score call was made after the $1 cap was passed"


def test_reading_room_is_a_worst_case_20_story_day_at_most_35_cents():
    assert pick.WORST_CASE_STORIES == 20
    assert pick.ROOM_USD == 0.35
    haiku = pick.project_daily(RECORDING, {"score": HAIKU, "summaries": HAIKU}, haiku_stages(), pick.WORST_CASE_STORIES)
    assert haiku["total"] <= pick.ROOM_USD
    sonnet = pick.project_daily(RECORDING, {"score": HAIKU, "summaries": SONNET}, sonnet_summary_stages(),
                                pick.WORST_CASE_STORIES)
    assert sonnet["total"] > pick.ROOM_USD  # about $0.45: Sonnet summaries would not leave the room


def test_reading_room_cost_md_states_the_35_cent_bar_and_the_20_story_projection():
    text = pick.cost_report(a_pick({"score": HAIKU, "summaries": HAIKU}, haiku_stages()), RECORDING)
    assert "$0.35" in text
    assert "20" in text
    assert "$0.037" in text or "$0.0367" in text  # the Haiku worst-case day, from the recording


# --- Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun" ---------------------------------------------
#
# (1) `pick` and the scoring eval run the production prompt, now score_v2.
# (2) A summaries result that misses `judged_summaries` because the model's own output failed
#     (`missing[].reason == "summary_failed"`) is model-fixable: `pick.result_fallback_ok(step, result)` is true
#     when every failing summaries bar is a quality `fail` (as today), or when `judged_summaries` fails and
#     judged + summary_failed >= the bar (then any other failing summaries bar, `fail` or `not_measurable`, is
#     the model's too). A shortfall from page reasons (thin_source, paywalled, fetch reasons) or from unjudged
#     summaries (judge failures) is not, as today. `fallback_ok(step, failing)` stays the bar-only rule.

SHORT = " ".join(CLEAN.split()[:30])  # 30 words: under SUMMARY_MIN_WORDS, so the summary fails twice offline
assert len(SHORT.split()) == 30


def fail_summaries(sc: Scenario, model: str, names: Iterable[str]) -> None:
    """Overwrite these stories' summarise replies with a too-short summary: `summary_failed` after the retry."""
    for name in names:
        sid = story_id(sc.row(name).url)
        write_json(sc.replies / f"summaries-{model}" / f"summarise-{sid}.json",
                   recorded(json.dumps({"headline": HEADLINE, "summary": SHORT, "why": WHY}), model=model,
                            prompt=SUM_PROMPT, request_id=f"req_synthetic_short_{model}_{sid}", usage=SMALL))


def summary_failed_ids(result: Mapping[str, Any]) -> list[str]:
    return [m["id"] for m in result["missing"] if m["reason"] == "summary_failed"]


def test_tune_pick_scores_with_score_v2(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert data["runs"][0]["result"] == f"score-heldout-{HAIKU}-score_v2-{STAMP}.json"
    result = read(sc.results / f"score-heldout-{HAIKU}-score_v2-{STAMP}.json")
    assert result["prompt_version"] == "score_v2"
    rows = all_cost_rows(sc.out / f"score-{HAIKU}")
    assert rows and {r["prompt_version"] for r in rows} == {"score_v2"}


def test_tune_plain_score_eval_defaults_to_score_v2(tmp_path: Path, capsys):
    sc = happy(tmp_path)
    out = tmp_path / "evals" / "2026-12-11" / "plain-score"
    code = main(["score", "--now", syn.NOW_ARG, "--out", str(out), "--labels", str(sc.labels),
                 "--manifest", str(sc.manifest), "--bars", str(sc.bars), "--excluded-ids", str(sc.excluded_ids),
                 "--results", str(sc.results), "--artifacts", str(tmp_path / "cache" / "plain-score"),
                 "--sources", str(sc.sources), "--replies", str(sc.replies / f"score-{HAIKU}"),
                 "--pages", str(sc.pages)])
    capsys.readouterr()
    assert code == EXIT_PASS
    assert [p.name for p in sorted(sc.results.glob("score-*.json"))] == [
        f"score-heldout-{HAIKU}-score_v2-{STAMP}.json"]


def test_tune_summary_failed_shortfall_runs_the_next_model_and_picks_it(tmp_path: Path, capsys):
    """25 pages missing leaves 36 usable; one Haiku summary fails twice, so 35 judged + 1 summary_failed = 36:
    the shortfall is the model's, so Sonnet runs, judges all 36 and is the pick."""
    sc = build(tmp_path, missing=JUST_ENOUGH)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    fail_summaries(sc, HAIKU, ["I3"])
    sc.write_summaries(SONNET)
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    haiku = read(sc.results / summaries_name(HAIKU))
    assert summary_failed_ids(haiku) == [sc.row("I3").id]
    assert (haiku["counts"]["judged"], bar_of(haiku, "judged_summaries")["status"]) == (35, "fail")
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]
    assert data["runs"][1]["failing"] == ["judged_summaries"]
    sonnet = read(sc.results / summaries_name(SONNET))
    assert (sonnet["pass"], sonnet["counts"]["judged"]) == (True, 36)
    assert code == EXIT_PASS
    assert stdout == f"pick {path} score={HAIKU} summaries={SONNET}\n"
    assert data["chosen"] == {"score": HAIKU, "summaries": SONNET}


def test_tune_summary_failed_shortfall_with_an_invented_fact_also_runs_the_next_model(tmp_path: Path, capsys):
    sc = build(tmp_path, missing=JUST_ENOUGH)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU, major=["I4"])
    fail_summaries(sc, HAIKU, ["I3"])
    sc.write_summaries(SONNET)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    assert data["runs"][1]["failing"] == ["invented_facts_max", "judged_summaries"]
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]
    assert (code, data["chosen"]["summaries"]) == (EXIT_PASS, SONNET)


def test_tune_every_usable_summary_failing_runs_the_next_model(tmp_path: Path, capsys):
    """No Haiku summary usable: 0 judged, the issue bars not_measurable, 61 summary_failed >= 36: the model's."""
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    fail_summaries(sc, HAIKU, [n for n in sc.by_name if not n.startswith("D")])
    sc.write_summaries(SONNET)
    code, _stdout = run_pick(sc, capsys)
    _path, data = pick_file(sc.results)
    haiku = read(sc.results / summaries_name(HAIKU))
    assert (haiku["counts"]["judged"], len(summary_failed_ids(haiku))) == (0, 61)
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU), ("summaries", SONNET)]
    assert (code, data["chosen"]["summaries"]) == (EXIT_PASS, SONNET)


def test_tune_shortfall_summary_failed_cannot_close_runs_no_next_model(tmp_path: Path, capsys):
    """26 pages missing leaves 35 usable; one fails: 34 judged + 1 summary_failed = 35 < 36. The pages are short,
    which no model fixes, so Sonnet never runs (as today)."""
    sc = build(tmp_path, missing=SHORT_BY_ONE)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    fail_summaries(sc, HAIKU, ["I3"])
    sc.write_summaries(SONNET)  # present, so only the fallback rule can keep Sonnet from running
    code, stdout = run_pick(sc, capsys)
    path, data = pick_file(sc.results)
    haiku = read(sc.results / summaries_name(HAIKU))
    assert (haiku["counts"]["judged"], summary_failed_ids(haiku)) == (34, [sc.row("I3").id])
    assert code == EXIT_NO_PICK
    assert stdout == f"pick {path} score={HAIKU} summaries=none\n"
    assert runs_of(data) == [("score", HAIKU), ("summaries", HAIKU)]
    assert not any(r["model"] == SONNET for r in all_cost_rows(sc.root))


def _bars(section: str, statuses: Mapping[str, str], judged: int = 0) -> list[dict[str, Any]]:
    keys = {"scoring": ("agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct"),
            "summaries": ("unsupported_numbers_max", "invented_facts_max", "judged_summaries")}
    out = []
    for sec, names in keys.items():
        for key in names:
            status = statuses.get(key, "pass") if sec == section else "not_in_this_eval"
            bar = {"section": sec, "key": key, "status": status, "bar": 0, "value": 0}
            if key == "judged_summaries":
                bar.update({"bar": 36, "value": judged})
            out.append(bar)
    return out


def _summaries_result(judged: int, statuses: Mapping[str, str], reasons: Sequence[str] = (),
                      unjudged: int = 0) -> dict[str, Any]:
    missing = [{"id": f"label{i:07d}", "reason": r} for i, r in enumerate(reasons)]
    return {"kind": "summaries", "split": "heldout", "pass": False, "bars": _bars("summaries", statuses, judged),
            "counts": {"labels": 61, "missing": len(missing), "summarised": judged + unjudged, "judged": judged,
                       "unjudged": unjudged},
            "missing": missing, "unjudged": [f"story{i:011d}" for i in range(unjudged)]}


JF = {"judged_summaries": "fail"}


@pytest.mark.parametrize(("result", "expected"), [
    (_summaries_result(35, JF, ["summary_failed"]), True),
    (_summaries_result(35, JF | {"invented_facts_max": "fail"}, ["summary_failed"]), True),
    (_summaries_result(30, JF, ["summary_failed"] * 6 + ["thin_source"] * 3), True),
    (_summaries_result(0, JF | {"unsupported_numbers_max": "not_measurable", "invented_facts_max": "not_measurable"},
                       ["summary_failed"] * 61), True),
    (_summaries_result(40, {"invented_facts_max": "fail"}), True),
    (_summaries_result(34, JF, ["summary_failed", "thin_source"]), False),
    (_summaries_result(30, JF, ["thin_source"] * 3 + ["paywalled"] * 2 + ["no_page_file"]), False),
    (_summaries_result(30, JF, ["summary_failed"] * 5 + ["paywalled"]), False),
    (_summaries_result(30, JF | {"invented_facts_max": "fail"}, ["thin_source"] * 6), False),
    (_summaries_result(20, JF, [], unjudged=16), False),
    (_summaries_result(40, {"invented_facts_max": "not_measurable"}), False),
], ids=["35+1-closes", "35+1-closes-with-invented-fact", "30+6-closes-with-thin-too", "all-failed",
        "invented-fact-only", "34+1-short", "pages-only", "30+5-short", "pages-short-with-invented-fact",
        "unjudged-not-the-model", "not-measurable"])
def test_tune_unit_result_fallback_ok_summaries(result: dict[str, Any], expected: bool):
    fn = getattr(pick, "result_fallback_ok", None)
    assert fn is not None, "contract: pick.result_fallback_ok(step, result) -> bool"
    assert fn("summaries", result) is expected


@pytest.mark.parametrize(("statuses", "expected"), [
    ({"excluded_leaks_max": "fail"}, True),
    ({"agreement_min_pct": "fail", "flips_max_pct": "fail"}, True),
    ({"must_include_min_pct": "not_measurable"}, False),
])
def test_tune_unit_result_fallback_ok_score_is_the_bar_rule(statuses: Mapping[str, str], expected: bool):
    fn = getattr(pick, "result_fallback_ok", None)
    assert fn is not None, "contract: pick.result_fallback_ok(step, result) -> bool"
    result = {"kind": "score", "split": "heldout", "pass": False, "bars": _bars("scoring", statuses), "missing": []}
    assert fn("score", result) is expected
