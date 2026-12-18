"""E3 builder tests: units of pipeline/eval/calibration.py, `bars.check_judge`, `calibrated(...)`,
`faithfulness.judge_calibrated`, the bundle checks one by one, and the reproduction of every
committed calibration result.

Synthetic only, as test_eval_calibration.py: invented labels on `.test` hosts, invented page text,
hand-written replies, grades and verdicts in tmp folders. Its builders are reused (imported, never
edited), and its `_offline` fixture is imported so no live transport or getter can be built here.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from pipeline import datawriter, meter
from pipeline.eval import bars as bars_mod
from pipeline.eval import calibration, faithfulness, judge, scoring
from pipeline.eval.__main__ import main
from pipeline.eval.bars import load_bars
from pipeline.eval.judge import Grade
from pipeline.models import Summary
from pipeline.tests import eval_synthetic as syn
from pipeline.tests.test_eval_calibration import (  # noqa: F401  (_offline, _synthetic_hosts: autouse fixtures)
    FF,
    PP,
    RUBRIC,
    SECOND_HOST,
    _offline,
    _synthetic_hosts,
    agreeing,
    all_pass_answers,
    build,
    bundle_manifest,
    cal_files,
    calibrate,
    make_bundle,
    make_seed,
    names,
    read_jsonl,
    run,
    source_text,
    write_answers,
)

REPO = Path(__file__).resolve().parents[2]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def og(g: str, f: str, sid: str = "s1") -> calibration.OwnerGrade:
    return calibration.OwnerGrade(story_id=sid, label_id="l", summary_sha256="h", groundedness=cast(Grade, g),
                                  faithfulness=cast(Grade, f))


def sv(g: str, f: str, sid: str = "s1") -> calibration.StrippedVerdict:
    return calibration.StrippedVerdict(story_id=sid, summary_sha256="h", judge_model=judge.MODEL,
                                       judge_prompt_version=judge.PROMPT_VERSION, judge_prompt_sha256="x",
                                       judge_effort=judge.EFFORT, groundedness=cast(Grade, g),
                                       faithfulness=cast(Grade, f), issues=())


# --- small units -----------------------------------------------------------------------------------------


def test_pick_rows_drops_heldout_and_other_hosts_and_sorts_by_id():
    rows = [syn.make_row(n, "in") for n in names("u", 5)] + [syn.make_row("uoff", "in", host=SECOND_HOST)]
    held = frozenset({rows[2].id})
    got = calibration.pick_rows(list(reversed(rows)), held, [syn.HOST])
    assert [r.id for r in got] == sorted(r.id for r in rows[:5] if r.id not in held)
    assert calibration.pick_rows(rows, frozenset(), []) == ()


def test_summary_sha256_tells_a_null_why_from_an_empty_one_and_is_key_order_free():
    assert calibration.summary_sha256("h", "s", None) != calibration.summary_sha256("h", "s", "")
    text = '{"headline":"h","summary":"s","why":null}'
    assert calibration.summary_sha256("h", "s", None) == sha(text.encode())


def test_agrees_is_fail_against_not_fail_on_both_items():
    assert calibration.agrees(og("minor", "minor"), sv("minor", "minor"))
    assert calibration.agrees(og("pass", "minor"), sv("minor", "pass"))
    assert calibration.agrees(og("fail", "fail"), sv("fail", "fail"))
    assert not calibration.agrees(og("minor", "pass"), sv("fail", "pass"))
    assert not calibration.agrees(og("pass", "fail"), sv("pass", "minor"))
    assert calibration.RULE == "major_issues_match"


def test_agrees_exactly_needs_both_items_equal():
    assert calibration.agrees_exactly(og("minor", "minor"), sv("minor", "minor"))
    assert not calibration.agrees_exactly(og("pass", "minor"), sv("minor", "minor"))
    assert not calibration.agrees_exactly(og("minor", "pass"), sv("fail", "pass"))


def test_compute_metrics_tables_counts_lenient_and_disagreements_in_grade_order():
    grades = [og("pass", "pass", "a"), og("minor", "pass", "b"), og("fail", "minor", "c"), og("pass", "pass", "d")]
    verdicts = {"a": sv("pass", "pass", "a"), "b": sv("fail", "pass", "b"), "c": sv("fail", "pass", "c"),
                "d": sv("pass", "pass", "d"), "spare": sv("fail", "fail", "spare")}
    m = calibration.compute_metrics(grades, verdicts)
    assert (m.graded, m.agreed, m.verdicts, m.lenient_agreed, m.exact_agreed) == (4, 3, 5, 3, 2)
    assert m.per_item_agreed == {"groundedness": 3, "faithfulness": 4}
    assert m.tables["groundedness"]["minor"] == {"pass": 0, "minor": 0, "fail": 1}
    assert m.tables["faithfulness"]["minor"] == {"pass": 1, "minor": 0, "fail": 0}
    assert sum(sum(row.values()) for row in m.tables["groundedness"].values()) == 4
    assert m.owner_grades["groundedness"] == {"pass": 2, "minor": 1, "fail": 1}
    assert m.judge_grades["groundedness"] == {"pass": 2, "minor": 0, "fail": 2}
    assert m.disagreements == (("b", ("groundedness",)),)


def test_compute_metrics_table_rows_sum_to_his_grade_counts(tmp_path: Path, capsys):
    """The 3x3 table is his grade -> the judge's grade; each row sums to his count of that grade."""
    pairs = ([(PP, PP)] * 16 + [(("minor", "pass"), ("minor", "pass"))] + [(("pass", "minor"), ("pass", "minor"))]
             + [(PP, FF)] + [(("fail", "pass"), PP)])
    files = cal_files(tmp_path, pairs)
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    m = result["metrics"]
    for item in ("groundedness", "faithfulness"):
        for his, row in m["per_item"][item]["table"].items():
            assert sum(row.values()) == m["owner_grades"][item][his]
    assert m["per_item"]["groundedness"]["table"]["pass"] == {"pass": 17, "minor": 0, "fail": 1}


# --- bars.check_judge -------------------------------------------------------------------------------------


def _metrics(graded: int, agreed: int) -> calibration.CalibrationMetrics:
    zero: dict[Grade, int] = {"pass": 0, "minor": 0, "fail": 0}
    return calibration.CalibrationMetrics(
        graded=graded, agreed=agreed, verdicts=graded, per_item_agreed={"groundedness": agreed, "faithfulness": agreed},
        tables={item: {g: dict(zero) for g in judge.GRADES} for item in judge.ITEMS},
        owner_grades={"groundedness": dict(zero), "faithfulness": dict(zero)},
        judge_grades={"groundedness": dict(zero), "faithfulness": dict(zero)}, lenient_agreed=agreed,
        exact_agreed=agreed, disagreements=())


def test_check_judge_notes_and_other_sections():
    results = bars_mod.check_judge(load_bars(syn.BARS_FIXTURE), _metrics(19, 19))
    by = {(r.section, r.key): r for r in results}
    assert by["judge", "agree_min"].note == "graded 19, need exactly 20"
    assert (by["judge", "agree_min"].numerator, by["judge", "agree_min"].denominator) == (19, 19)
    assert by["judge", "calibration_grades"].numerator is None
    assert by["scoring", "agreement_min_pct"].note == "checked by E1a"
    assert by["summaries", "judged_summaries"].note == "checked by E1b"
    ok = {r.key: r for r in bars_mod.check_judge(load_bars(syn.BARS_FIXTURE), _metrics(20, 18))}
    assert ok["agree_min"].note == "" and ok["calibration_grades"].note == ""


# --- calibrated(...) and faithfulness.judge_calibrated ------------------------------------------------------


def _current() -> dict[str, str]:
    return {"model": judge.MODEL, "prompt_version": judge.PROMPT_VERSION,
            "prompt_sha256": sha(RUBRIC.read_bytes()), "effort": judge.EFFORT}


GRADES_BYTES = b'{"grades": "committed"}\n'
VERDICTS_BYTES = b'{"verdicts": "committed"}\n'


@pytest.fixture
def committed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A work folder (the working directory) with grades and verdicts at their default paths,
    as the committed files sit in the checkout; `_passing()` carries their hashes."""
    work = tmp_path / "work"
    for rel, data in ((calibration.GRADES_PATH, GRADES_BYTES),
                      (calibration.verdicts_path(judge.PROMPT_VERSION), VERDICTS_BYTES)):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_bytes(data)
    monkeypatch.chdir(work)
    return work


def _passing(**over: object) -> dict[str, object]:
    base: dict[str, object] = {"version": 1, "kind": "calibration", "pass": True, "rule": "major_issues_match",
                               "judge_model": judge.MODEL, "judge_prompt_version": judge.PROMPT_VERSION,
                               "judge_prompt_sha256": sha(RUBRIC.read_bytes()), "judge_effort": judge.EFFORT,
                               "grades_sha256": sha(GRADES_BYTES), "verdicts_sha256": sha(VERDICTS_BYTES)}
    base.update(over)
    return base


@pytest.mark.parametrize("bad", [
    {"pass": "true"}, {"pass": 1}, {"version": 2}, {"rule": "lenient"}, {"rule": "both_items_equal"},
    {"kind": "summaries"},
])
def test_calibrated_ignores_results_that_are_not_exactly_a_passing_v1_calibration(tmp_path: Path, bad, committed: Path):
    (tmp_path / f"calibration-judge_v1-{syn.NOW_STAMP}.json").write_text(json.dumps(_passing(**bad)))
    assert calibration.calibrated(tmp_path, **_current()) is False


def test_calibrated_reads_only_calibration_files_and_skips_broken_ones(tmp_path: Path, committed: Path):
    (tmp_path / "calibration-judge_v1-a.json").write_text("{not json")
    (tmp_path / "calibration-judge_v1-b.json").write_text('{"pass": true, "pass": true}')  # repeated key
    (tmp_path / "other-judge_v1.json").write_text(json.dumps(_passing()))
    assert calibration.calibrated(tmp_path, **_current()) is False
    assert calibration.calibrated(tmp_path / "absent", **_current()) is False
    (tmp_path / "calibration-judge_v1-c.json").write_text(json.dumps(_passing()))
    assert calibration.calibrated(tmp_path, **_current()) is True


@pytest.mark.parametrize("over", [{"grades_sha256": "0" * 64}, {"verdicts_sha256": "0" * 64},
                                  {"grades_sha256": None}])
def test_calibrated_false_when_the_result_hashes_are_not_the_committed_files(tmp_path: Path, committed: Path,
                                                                             over: dict[str, object]):
    results = tmp_path / "results"
    results.mkdir()
    (results / f"calibration-judge_v1-{syn.NOW_STAMP}.json").write_text(json.dumps(_passing(**over)))
    assert calibration.calibrated(results, **_current()) is False


def test_calibrated_false_when_the_verdicts_default_is_for_another_prompt_version(tmp_path: Path,
                                                                                committed: Path):
    """The default verdicts file is named by the judge prompt version asked about."""
    results = tmp_path / "results"
    results.mkdir()
    (results / f"calibration-judge_v9-{syn.NOW_STAMP}.json").write_text(
        json.dumps(_passing(judge_prompt_version="judge_v9")))
    assert calibration.calibrated(results, **{**_current(), "prompt_version": "judge_v9"}) is False


def test_calibrated_false_not_an_error_for_a_verdicts_path_that_is_a_folder(tmp_path: Path, committed: Path):
    results = tmp_path / "results"
    results.mkdir()
    (results / f"calibration-judge_v1-{syn.NOW_STAMP}.json").write_text(json.dumps(_passing()))
    assert calibration.calibrated(results, **_current(), verdicts=tmp_path) is False
    assert calibration.calibrated(results, **_current(), grades=tmp_path / "absent") is False


def _summaries_config(results: Path, judge_prompt: str = judge.PROMPT_VERSION) -> faithfulness.SummariesConfig:
    return faithfulness.SummariesConfig(
        now=syn.NOW, out_dir=results / "out", split="heldout", model="m", prompt_version="p",
        judge_prompt_version=judge_prompt, labels_path=results, manifest_path=results, bars_path=results,
        results_dir=results, artifacts_dir=results / "a", sources_file=results)


def test_judge_calibrated_follows_the_results_folder(tmp_path: Path, committed: Path):
    config = _summaries_config(tmp_path)
    assert faithfulness.judge_calibrated(config) is False
    (tmp_path / f"calibration-judge_v1-{syn.NOW_STAMP}.json").write_text(json.dumps(_passing()))
    assert faithfulness.judge_calibrated(config) is True
    assert faithfulness.judge_calibrated(_summaries_config(tmp_path, "judge_v404")) is False  # no such rubric


def test_judge_calibrated_false_when_the_rubric_bytes_change(tmp_path: Path, committed: Path):
    (tmp_path / f"calibration-judge_v1-{syn.NOW_STAMP}.json").write_text(
        json.dumps(_passing(judge_prompt_sha256="0" * 64)))
    assert faithfulness.judge_calibrated(_summaries_config(tmp_path)) is False


# --- the article-text guard and the meter -------------------------------------------------------------------


def test_copies_source_flags_a_20_word_window_in_any_field_only():
    src = " ".join(f"w{i}" for i in range(60))
    window = " ".join(f"w{i}" for i in range(10, 10 + datawriter.WINDOW_WORDS))
    short = " ".join(f"w{i}" for i in range(10, 9 + datawriter.WINDOW_WORDS))
    assert calibration.copies_source(Summary(story_id="s", headline="h", summary=window, why=None), src)
    assert calibration.copies_source(Summary(story_id="s", headline="h", summary="x", why=window), src)
    assert not calibration.copies_source(Summary(story_id="s", headline="h", summary=short, why=None), src)


def test_bundle_meter_uses_the_calibration_run_cap_and_the_usual_month_cap(tmp_path: Path):
    config = _summaries_config(tmp_path)
    config = dataclasses.replace(config, replies_dir=tmp_path)
    m = calibration._meter(config)
    assert m.run_cap == calibration.RUN_CAP_USD == 1.5
    assert m.month_cap == meter.MONTH_CAP_USD


# --- calibration-bundle input checks -------------------------------------------------------------------------


def _overlap(sc: Any) -> list[str]:
    argv: list[str] = sc.bundle_argv()
    argv[argv.index("--bundle") + 1] = str(sc.out / "bundle")
    return argv


def _empty_host(sc: Any) -> list[str]:
    argv: list[str] = sc.bundle_argv(hosts=f"{syn.HOST},")
    return argv


@pytest.mark.parametrize("make", [_overlap, _empty_host], ids=["bundle_inside_out", "empty_hosts_entry"])
def test_bundle_more_bad_input_is_exit_3(tmp_path: Path, capsys, make: Callable[[Any], list[str]]):
    sc = build(tmp_path)
    code, out = run(make(sc), capsys)
    assert code == scoring.EXIT_BAD_INPUT and out.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()


# --- load_bundle, rule by rule ---------------------------------------------------------------------------------


def _rewrite_manifest(sc: Any, change: Callable[[dict[str, Any]], None]) -> None:
    m = bundle_manifest(sc)
    change(m)
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def _rewrite_verdicts(sc: Any, change: Callable[[list[dict[str, Any]]], None]) -> None:
    lines = read_jsonl(sc.bundle / "verdicts.jsonl")
    change(lines)
    data = "".join(json.dumps(v) + "\n" for v in lines).encode()
    (sc.bundle / "verdicts.jsonl").write_bytes(data)
    _rewrite_manifest(sc, lambda m: m.update(verdicts_sha256=sha(data)))  # so only the rule under test breaks


def _set(path: list[Any], value: Any) -> Callable[[Any], None]:
    def change(obj: Any) -> None:
        for key in path[:-1]:
            obj = obj[key]
        obj[path[-1]] = value
    return change


BAD: dict[str, tuple[bool, Callable[[Any], None]]] = {
    "manifest_repeated_key": (False, lambda sc: (sc.bundle / "manifest.json").write_text(
        '{"version": 1, "version": 1}', encoding="utf-8")),
    "manifest_extra_key": (False, lambda sc: _rewrite_manifest(sc, _set(["extra"], 1))),
    "manifest_wrong_kind": (False, lambda sc: _rewrite_manifest(sc, _set(["kind"], "recordings"))),
    "manifest_hosts_not_a_list": (False, lambda sc: _rewrite_manifest(sc, _set(["hosts"], syn.HOST))),
    "manifest_hosts_not_text": (False, lambda sc: _rewrite_manifest(sc, _set(["hosts"], [1]))),
    "manifest_hosts_off_the_limit": (False, lambda sc: _rewrite_manifest(sc, _set(["hosts"], ["www.bbc.co.uk"]))),
    "item_repeated": (False, lambda sc: _rewrite_manifest(sc, lambda m: m["items"].__setitem__(1, m["items"][0]))),
    "item_label_unknown": (False, lambda sc: _rewrite_manifest(sc, _set(["items", 0, "label_id"], "0" * 12))),
    "item_words_not_a_count": (False, lambda sc: _rewrite_manifest(sc, _set(["items", 0, "text_words"], "7"))),
    "prompt_version_a_path": (False, lambda sc: _rewrite_manifest(sc, _set(["judge_prompt_version"], "../x"))),
    "summaries_out_of_order": (False, lambda sc: (sc.bundle / "summaries.jsonl").write_text(
        "".join(reversed((sc.bundle / "summaries.jsonl").read_text(encoding="utf-8").splitlines(True))),
        encoding="utf-8")),
    "folder_in_bundle": (False, lambda sc: (sc.bundle / "verdicts.jsonl").unlink() or
                         (sc.bundle / "verdicts.jsonl").mkdir()),
    "verdict_effort_not_the_manifests": (True, lambda sc: _rewrite_verdicts(sc, _set([0, "judge_effort"], "high"))),
    "verdict_grade_not_its_issues": (True, lambda sc: _rewrite_verdicts(sc, _set([0, "faithfulness"], "fail"))),
    "verdict_kind_of_other_item": (True, lambda sc: _rewrite_verdicts(sc, _set([0, "issues"], [
        {"item": "groundedness", "kind": "dropped_caveat", "severity": "minor", "field": "summary"}]))),
    "verdict_holds_a_claim": (True, lambda sc: _rewrite_verdicts(sc, _set([0, "issues"], [
        {"item": "groundedness", "kind": "invented_fact", "severity": "minor", "field": "summary",
         "claim": "x"}]))),
    "verdict_line_missing": (True, lambda sc: _rewrite_verdicts(sc, lambda lines: lines.__delitem__(-1))),
    "from_blurb_not_a_list": (False, lambda sc: _rewrite_manifest(sc, _set(["from_blurb"], "x"))),
    "from_blurb_not_an_item": (False, lambda sc: _rewrite_manifest(sc, _set(["from_blurb"], ["0" * 12]))),
    "from_blurb_out_of_item_order": (False, lambda sc: _rewrite_manifest(sc, lambda m: m.update(
        from_blurb=[m["items"][1]["story_id"], m["items"][0]["story_id"]]))),
    "from_blurb_repeated": (False, lambda sc: _rewrite_manifest(sc, lambda m: m.update(
        from_blurb=[m["items"][0]["story_id"]] * 2))),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_load_bundle_refuses(tmp_path: Path, capsys, case: str):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == 0, out
    need_verdicts, change = BAD[case]
    change(sc)
    with pytest.raises(scoring.EvalError):
        calibration.load_bundle(sc.bundle, need_verdicts=need_verdicts, labels_path=sc.labels,
                                manifest_path=sc.manifest)


def test_load_bundle_reads_the_locked_hosts_when_it_runs(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    """The limit is the module attribute at call time; the error names the story id only."""
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == 0, out
    calibration.load_bundle(sc.bundle, need_verdicts=True, labels_path=sc.labels, manifest_path=sc.manifest)
    monkeypatch.setattr(calibration, "HOSTS", (SECOND_HOST,))
    _rewrite_manifest(sc, _set(["hosts"], [SECOND_HOST]))  # only the items' URLs are off the limit now
    first = bundle_manifest(sc)["items"][0]["story_id"]
    with pytest.raises(scoring.EvalError, match=f"item 0: story {first} is off the Locked") as e:
        calibration.load_bundle(sc.bundle, need_verdicts=False, labels_path=sc.labels, manifest_path=sc.manifest)
    row = next(r for r in sc.dev if r.id == bundle_manifest(sc)["items"][0]["label_id"])
    assert row.title not in str(e.value) and row.url not in str(e.value)


def test_load_bundle_refuses_a_file_over_the_size_cap(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    monkeypatch.setattr(datawriter, "MAX_FILE_BYTES", 100)
    with pytest.raises(scoring.EvalError, match="over 100 bytes"):
        calibration.load_bundle(sc.bundle, need_verdicts=False, labels_path=sc.labels, manifest_path=sc.manifest)


def test_load_bundle_refuses_a_summary_naming_a_heldout_title_without_quoting_it(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    title = sc.heldout[0].title
    lines = read_jsonl(sc.bundle / "summaries.jsonl")
    lines[0]["why"] = f"as in {title}"
    (sc.bundle / "summaries.jsonl").write_text("".join(json.dumps(s) + "\n" for s in lines), encoding="utf-8")
    new = calibration.summary_sha256(lines[0]["headline"], lines[0]["summary"], lines[0]["why"])
    _rewrite_manifest(sc, _set(["items", 0, "summary_sha256"], new))
    with pytest.raises(scoring.EvalError) as e:
        calibration.load_bundle(sc.bundle, need_verdicts=False, labels_path=sc.labels, manifest_path=sc.manifest)
    assert "held-out" in str(e.value) and title not in str(e.value)


def test_load_bundle_without_verdicts_returns_none_for_them(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    b = calibration.load_bundle(sc.bundle, need_verdicts=False, labels_path=sc.labels, manifest_path=sc.manifest)
    assert b.verdicts is None and len(b.items) == 22
    full = calibration.load_bundle(sc.bundle, need_verdicts=True, labels_path=sc.labels, manifest_path=sc.manifest)
    assert full.verdicts is not None and set(full.verdicts) == {it.story_id for it in full.items}
    assert full.manifest_sha256 == sha((sc.bundle / "manifest.json").read_bytes())


# --- desk and import extras ---------------------------------------------------------------------------------------


def test_check_seed_path_allows_artifacts_and_outside_only(tmp_path: Path):
    calibration.check_seed_path(tmp_path / "seed.json")
    calibration.check_seed_path(REPO / "artifacts" / "calibration" / "seed.json")
    with pytest.raises(scoring.EvalError):
        calibration.check_seed_path(REPO / "config" / "seed.json")


def test_desk_skips_a_changed_page_by_hash_and_logs_no_text(tmp_path: Path, capsys, caplog):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    first = sc.name_of(bundle_manifest(sc)["items"][0]["label_id"])
    sc.write_page(first, source_text(first) + " one more line")
    caplog.set_level("INFO")
    code, _out = run(sc.desk_argv(), capsys)
    assert code == 0
    assert "text_changed" in caplog.text and "quillmoor" not in caplog.text


def test_import_seed_renumbered_is_exit_3(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    seed["items"][0]["item"], seed["items"][1]["item"] = "c02", "c01"
    sc.seed.write_text(json.dumps(seed), encoding="utf-8")
    code, out = run(sc.import_argv(), capsys)
    assert code == scoring.EXIT_BAD_INPUT and out.startswith("error:")
    assert not sc.grades_out.exists()


def test_import_default_verdicts_path_is_named_by_the_judge_prompt(tmp_path: Path, capsys,
                                                                    monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    argv = sc.import_argv()
    i = argv.index("--verdicts-out")
    del argv[i:i + 2]
    code, out = run(argv, capsys)
    assert code == 0, out
    assert (work / "pipeline" / "eval" / "calibration" / "verdicts-judge_v1.jsonl").read_bytes() == \
        (sc.bundle / "verdicts.jsonl").read_bytes()


# --- calibrate extras ------------------------------------------------------------------------------------------------


def test_calibrate_empty_verdicts_file_is_exit_3(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(20))
    files.verdicts.write_text("", encoding="utf-8")
    code, out = run(files.argv(), capsys)
    assert code == scoring.EXIT_BAD_INPUT and out.startswith("error:")


def test_calibrate_no_grades_fails_both_bars_with_agree_min_not_measurable(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(0, 0))
    code, _out, result = calibrate(files, capsys)
    assert code == scoring.EXIT_BAR_FAILED
    assert result is not None
    statuses = {b["key"]: b["status"] for b in result["bars"] if b["section"] == "judge"}
    assert statuses == {"agree_min": "not_measurable", "calibration_grades": "fail"}


# --- every committed calibration result is reproduced from the committed files ------------------------


def _committed_results() -> list[Path]:
    return sorted((REPO / "eval" / "results").glob("calibration-*.json"))


def _historic_bars(want_sha: str) -> bytes | None:
    """The bytes of an earlier committed bars.yaml whose SHA-256 is `want_sha`, from git history, or None
    when git or the history is not available (CI's python job checks out one commit)."""
    try:
        log = subprocess.run(["git", "-C", str(REPO), "log", "--format=%H", "--", str(bars_mod.BARS_PATH)],
                             capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for commit in log.stdout.decode().split():
        shown = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{bars_mod.BARS_PATH}"],
                               capture_output=True, timeout=30, check=False)
        if shown.returncode == 0 and sha(shown.stdout) == want_sha:
            return shown.stdout
    return None


def _bar_lines(text: str) -> dict[tuple[str, str], int]:
    """`(section, key) -> value` of a bars file's lines, read without the current `KEYS` (so an older
    file with other keys still reads)."""
    found: dict[tuple[str, str], int] = {}
    section = ""
    for line in text.splitlines():
        if m := re.fullmatch(r"([a-z_]+):(?:\s+#.*)?", line):
            section = m.group(1)
        elif m := re.fullmatch(r"  ([a-z_]+): ([0-9]+)(?:\s+#.*)?", line):
            found[(section, m.group(1))] = int(m.group(2))
    return found


def test_every_committed_calibration_result_is_reproduced_by_calibrate(tmp_path: Path, capsys):
    """Matched by SHA-256: the grades file under config/testset/, the verdicts file under
    pipeline/eval/calibration/ and bars.yaml. Passes trivially until the first result is committed.

    🆕 bars.yaml changes after a calibration result is committed (E4: agreement 80, the keep-all
    margin bar; Kirushanth's card, 18 Dec). A result whose `bars_sha256` is the current file's is
    compared whole, as before. A result made with an earlier bars.yaml is rerun with the current
    file and must match whole except `bars_sha256` and the bars of the sections calibrate doesn't
    check (`not_in_this_eval` on both sides): its `judge` bars (the only ones calibrate checks, so
    `pass`), metrics, counts and every other field must be equal, and the current file must hold the
    `judge` values the result recorded. When git history is available, the earlier file is found by
    its SHA-256 and every bar the result recorded must be that file's value."""
    grade_files = {sha(p.read_bytes()): p for p in (REPO / "config" / "testset").glob("calibration_grades*.jsonl")}
    verdict_files = {sha(p.read_bytes()): p for p in (REPO / calibration.VERDICTS_DIR).glob("verdicts-*.jsonl")}
    current_bars = REPO / bars_mod.BARS_PATH
    current_sha = sha(current_bars.read_bytes())
    current_values = _bar_lines(current_bars.read_text(encoding="utf-8"))
    for n, committed in enumerate(_committed_results()):
        want = json.loads(committed.read_text(encoding="utf-8"))
        grades = grade_files.get(want["grades_sha256"])
        verdicts = verdict_files.get(want["verdicts_sha256"])
        assert grades and verdicts, f"{committed.name}: its grades or verdicts file is not committed"
        out = tmp_path / str(n)
        code = main(["calibrate", "--now", want["now"], "--grades", str(grades), "--verdicts", str(verdicts),
                     "--bars", str(current_bars), "--results", str(out)])
        capsys.readouterr()
        assert code in (0, 8)
        [got_path] = list(out.iterdir())
        assert got_path.name == committed.name
        got = json.loads(got_path.read_text(encoding="utf-8"))
        got["git_sha"] = want["git_sha"]
        if want["bars_sha256"] == current_sha:
            assert got == want, f"{committed.name} is not what calibrate makes from the committed files"
            continue
        # Made with an earlier bars.yaml.
        def judge_bars(result: dict[str, Any]) -> list[dict[str, Any]]:
            return [b for b in result["bars"] if b["section"] == "judge"]

        def other_bars(result: dict[str, Any]) -> list[dict[str, Any]]:
            return [b for b in result["bars"] if b["section"] != "judge"]

        assert judge_bars(want), f"{committed.name}: records no judge bar"
        assert judge_bars(got) == judge_bars(want), f"{committed.name}: the judge bars are not reproduced"
        for b in judge_bars(want):
            assert current_values[("judge", b["key"])] == b["bar"], f"{committed.name}: judge bar {b['key']} changed"
        for b in other_bars(want) + other_bars(got):
            assert b["status"] == "not_in_this_eval", f"{committed.name}: {b['key']} is checked by calibrate"
        rest_got = {k: v for k, v in got.items() if k not in ("bars", "bars_sha256")}
        rest_want = {k: v for k, v in want.items() if k not in ("bars", "bars_sha256")}
        assert rest_got == rest_want, f"{committed.name} is not what calibrate makes from the committed files"
        historic = _historic_bars(want["bars_sha256"])
        if historic is not None:
            recorded = {(b["section"], b["key"]): b["bar"] for b in want["bars"]}
            assert recorded == _bar_lines(historic.decode("utf-8")), (
                f"{committed.name}: its bars are not the committed bars.yaml it names")
