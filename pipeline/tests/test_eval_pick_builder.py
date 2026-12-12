"""E4 builder tests (step 3): units of `pipeline/eval/pick.py` beside the test author's
pipeline/tests/test_eval_pick.py (pipeline/README.md, "Model pick (E4)", "Where the tests live").

Synthetic only: invented labels on `.test` hosts (pipeline/tests/eval_synthetic.py), hand-written
replies in tmp folders, the test author's scenario builders reused. No paid API, no network (the
`_offline` and `_judge` fixtures are the test author's, imported so they apply here too). The only
committed data read is the 11 Dec recording, as in the test author's cost tests.
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import datawriter, meter
from pipeline.eval import faithfulness, pick, scoring
from pipeline.eval.__main__ import main
from pipeline.tests import eval_synthetic as syn
from pipeline.tests.test_eval_pick import (  # noqa: F401  (the fixtures apply to this module's tests)
    HAIKU,
    JUDGE_MODEL,
    PICK_NAME,
    RECORDING,
    SONNET,
    _judge,
    _offline,
    a_pick,
    build,
    haiku_stages,
    head_sha,
    import_argv,
    read,
    rehash,
    rewrite,
    run_pick,
    score_name,
    sha_file,
    sonnet_summary_stages,
    summaries_name,
)

# --- fallback_ok ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("step", "failing"), [
    ("score", []),  # nothing failed: nothing for a stronger model to fix
    ("cluster", [("agreement_min_pct", "fail")]),  # not a picked step
    ("score", [("unsupported_numbers_max", "fail")]),  # another step's bar
    ("summaries", [("agreement_min_pct", "fail")]),
    ("score", [("agreement_min_pct", "pass")]),  # not a failure status
    ("summaries", [("judged_summaries", "not_measurable")]),
])
def test_fallback_ok_refuses_what_a_stronger_model_cannot_fix(step: str, failing: list[tuple[str, str]]):
    assert pick.fallback_ok(step, failing) is False


def test_fallback_ok_quality_bars_are_every_bar_of_each_section_but_judged_summaries():
    assert pick.QUALITY_BARS["score"] == set(syn.APPROVED_BARS["scoring"])
    assert pick.QUALITY_BARS["summaries"] == set(syn.APPROVED_BARS["summaries"]) - {"judged_summaries"}


# --- pick_path and --steps ----------------------------------------------------------------------------------


def test_pick_path_takes_the_utc_minute_of_any_offset_and_an_iso_string(tmp_path: Path):
    when = datetime(2026, 12, 11, 23, 59, 59, tzinfo=timezone(timedelta(hours=-5)))
    assert pick.pick_path(tmp_path, when) == tmp_path / "pick-20261212T0459Z.json"
    assert pick.pick_path(tmp_path, syn.NOW_ARG) == tmp_path / PICK_NAME


@pytest.mark.parametrize("now", ["2026-12-11T07:00:00", "not a time", 20261211])
def test_pick_path_refuses_a_time_without_an_offset_or_not_a_time(tmp_path: Path, now: object):
    with pytest.raises(pick.PickError):
        pick.pick_path(tmp_path, now)


def test_parse_steps_returns_steps_order_and_refuses_a_repeat():
    assert pick.parse_steps("summaries,score") == ("score", "summaries")
    assert pick.parse_steps(" score ") == ("score",)
    with pytest.raises(pick.PickError):
        pick.parse_steps("score,score")


# --- measured -------------------------------------------------------------------------------------------------


def _row(stage: str, model: str, usd: Any, **usage: Any) -> dict[str, Any]:
    return {"stage": stage, "model": model, "prompt_version": "v", "usd": usd, "input_tokens": 1, "output_tokens": 2,
            "cache_read_input_tokens": 3, "cache_creation_input_tokens": 4, "request_id": "req_synthetic",
            "at": "2026-12-11T01:30:00Z", **usage}


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n", encoding="utf-8")


def test_measured_of_a_folder_without_cost_rows_is_empty(tmp_path: Path):
    assert pick.measured(tmp_path) == ()


def test_measured_orders_cluster_score_summarise_judge_then_model(tmp_path: Path):
    _write_rows(tmp_path / "a" / "cost.jsonl", [_row("judge", JUDGE_MODEL, 0.05), _row("summarise", SONNET, 0.02),
                                                _row("summarise", HAIKU, 0.001)])
    _write_rows(tmp_path / "b" / "deeper" / "cost.jsonl", [_row("score", HAIKU, 0.001), _row("cluster", HAIKU, 0.006)])
    got = [(m.stage, m.model) for m in pick.measured(tmp_path)]
    assert got == [("cluster", HAIKU), ("score", HAIKU), ("summarise", HAIKU), ("summarise", SONNET),
                   ("judge", JUDGE_MODEL)]


@pytest.mark.parametrize("usd", [True, "0.1", None])
def test_measured_refuses_a_row_whose_cost_is_not_a_number(tmp_path: Path, usd: Any):
    _write_rows(tmp_path / "cost.jsonl", [_row("score", HAIKU, usd)])
    with pytest.raises(ValueError):
        pick.measured(tmp_path)


def test_usd_per_call_of_a_stage_without_calls_is_zero():
    assert pick.MeasuredStage("score", HAIKU, 0, 0, 0, 0, 0, 0.0).usd_per_call == 0.0


# --- project_daily and the recording ---------------------------------------------------------------------------


def test_project_daily_refuses_a_step_without_a_pick():
    with pytest.raises(pick.PickError):
        pick.project_daily(RECORDING, {"score": HAIKU, "summaries": None}, haiku_stages(), 20)


def test_project_daily_refuses_a_chosen_model_with_no_measured_calls():
    with pytest.raises(pick.PickError):
        pick.project_daily(RECORDING, {"score": HAIKU, "summaries": SONNET}, haiku_stages(), 20)


def test_load_recording_refuses_a_reply_the_manifest_does_not_list(tmp_path: Path):
    copy = tmp_path / "recording"
    shutil.copytree(RECORDING, copy)
    shutil.copyfile(copy / "replies" / "score-0.json", copy / "replies" / "score-99.json")
    with pytest.raises(pick.PickError):
        pick.load_recording(copy)


def test_load_recording_reads_the_committed_set():
    rec = pick.load_recording(RECORDING)
    assert rec.model == HAIKU and rec.run_id == "48791155126"
    assert [(m.stage, m.calls) for m in rec.stages] == [("cluster", 1), ("score", 9), ("summarise", 7)]


# --- cost_report -----------------------------------------------------------------------------------------------


def test_cost_report_names_the_calibration_file_when_given():
    text = pick.cost_report(a_pick({"score": HAIKU, "summaries": HAIKU}, haiku_stages()), RECORDING,
                            calibration="calibration-judge_v1-20261211T0000Z.json")
    assert "judge calibrated `calibration-judge_v1-20261211T0000Z.json`" in text


def test_cost_report_with_sonnet_summaries_says_it_supersedes_the_all_haiku_line_and_fails_the_room():
    chosen = {"score": HAIKU, "summaries": SONNET}
    base = a_pick(chosen, sonnet_summary_stages())
    runs = base.runs + (pick.StepRun("summaries", SONNET, 0, summaries_name(SONNET), "c" * 64, True, (), 4.7),)
    result = pick.PickResult(now=base.now, git_sha=base.git_sha, judge_calibrated=True, runs=runs, chosen=chosen,
                             measured=base.measured, cost_usd=8.2)
    text = pick.cost_report(result, RECORDING)
    assert "supersedes TDD §15" in text
    assert summaries_name(SONNET) in text
    assert "FAILS" in text  # about $0.45 a worst-case day: over the $0.35 room


def test_cost_report_refuses_a_pick_without_a_summaries_pick():
    with pytest.raises(pick.PickError):
        pick.cost_report(a_pick({"score": HAIKU, "summaries": None}, haiku_stages()), RECORDING)


def test_display_names():
    assert pick.display(HAIKU) == "Claude Haiku 5.5"
    assert pick.display(JUDGE_MODEL) == "Claude Opus 5.5"
    assert pick.display("other") == "other"


# --- run caps: SummariesConfig.run_cap_usd and EvalConfig.run_cap_usd --------------------------------------------


def _args(sc: Any, **extra: Any) -> argparse.Namespace:
    base = dict(now=syn.NOW_ARG, out=str(sc.out), steps="score,summaries", labels=str(sc.labels),
                manifest=str(sc.manifest), bars=str(sc.bars), excluded_ids=str(sc.excluded_ids),
                results=str(sc.results), artifacts=str(sc.artifacts), sources=str(sc.sources),
                replies=str(sc.replies), pages=str(sc.pages), month_costs=[])
    base.update(extra)
    return argparse.Namespace(**base)


def test_configs_default_to_the_meters_run_cap_and_pick_sets_its_own(tmp_path: Path):
    sc = build(tmp_path)
    now = datetime.fromisoformat(syn.NOW_ARG)
    for step, cls in (("score", scoring.EvalConfig), ("summaries", faithfulness.SummariesConfig)):
        config = pick._sub_config(_args(sc), now, step, HAIKU)
        assert isinstance(config, cls)
        assert config.run_cap_usd == pick.RUN_CAP_USD[step]
        assert config.out_dir == sc.out / f"{step}-{HAIKU}"
        assert config.artifacts_dir == sc.artifacts / step
        assert config.replies_dir == sc.replies / f"{step}-{HAIKU}"
        assert config.split == "heldout"
        fields = {k: v for k, v in vars(config).items() if k != "run_cap_usd"}
        assert cls(**fields).run_cap_usd == meter.RUN_CAP_USD


def test_summaries_meter_gets_the_configs_run_cap(tmp_path: Path):
    sc = build(tmp_path)
    config = pick._sub_config(_args(sc), datetime.fromisoformat(syn.NOW_ARG), "summaries", HAIKU)
    assert isinstance(config, faithfulness.SummariesConfig)
    assert faithfulness._meter(config).run_cap == pick.RUN_CAP_USD["summaries"]


def test_score_meters_get_the_configs_run_cap(tmp_path: Path):
    sc = build(tmp_path)
    config = pick._sub_config(_args(sc), datetime.fromisoformat(syn.NOW_ARG), "score", HAIKU)
    assert isinstance(config, scoring.EvalConfig)
    assert {m.run_cap for m in scoring._meters(config)} == {pick.RUN_CAP_USD["score"]}


def test_default_artifacts_folder_is_under_artifacts_eval_named_for_out(tmp_path: Path):
    sc = build(tmp_path)
    config = pick._sub_config(_args(sc, artifacts=None), datetime.fromisoformat(syn.NOW_ARG), "score", HAIKU)
    assert config.artifacts_dir == Path("artifacts") / "eval" / sc.out.name / "score"


# --- pick: stdout and the sub-evals' own lines -------------------------------------------------------------------


def test_pick_prints_one_line_and_the_sub_evals_lines_go_to_the_log(tmp_path: Path, capsys, caplog):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    with caplog.at_level("INFO", logger="pipeline.eval.pick"):
        code, out = run_pick(sc, capsys)
    assert code == 0 and len(out.splitlines()) == 1
    assert any(f"score-{HAIKU}: pass" in r.getMessage() for r in caplog.records)


def test_pick_file_runs_record_a_stopped_sub_eval_without_a_result(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    (sc.replies / f"score-{HAIKU}" / "rep-1" / "score-0.json").unlink()
    code, out = run_pick(sc, capsys)
    assert code == 1 and out.startswith("error:")
    data = read(sc.results / PICK_NAME)
    assert data["runs"] == [{"step": "score", "model": HAIKU, "exit": 1, "result": None, "result_sha256": None,
                             "pass": False, "failing": [], "cost_usd": 0.0}]
    assert data["measured"] == [] and data["cost_usd"] == 0.0


def test_pick_with_a_bad_now_is_exit_3(tmp_path: Path, capsys):
    sc = build(tmp_path)
    argv = sc.argv()
    argv[argv.index("--now") + 1] = "2026-12-11T07:00:00"
    assert main(argv) == 3
    assert capsys.readouterr().out.startswith("error:")


def test_pick_round_trips_through_load_pick(tmp_path: Path, capsys):
    sc = build(tmp_path)
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    run_pick(sc, capsys)
    loaded = pick.load_pick(sc.results / PICK_NAME)
    assert pick.pick_dict(loaded) == read(sc.results / PICK_NAME)


# --- pick-import ---------------------------------------------------------------------------------------------------


@pytest.fixture
def at_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[2])


def _artifact(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Path]:
    monkeypatch.setenv("GITHUB_SHA", head_sha())
    sc = build(tmp_path / "run")
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    artifact = tmp_path / "unzipped" / "dev-run-3"
    assert run_pick(sc, capsys, results=artifact / "eval" / "results")[0] == 0
    return sc, artifact


def test_import_leaves_out_a_file_the_checkout_already_holds_byte_for_byte(tmp_path: Path, capsys, monkeypatch,
                                                                           at_repo):
    """dev-run uploads all of eval/results/, so E3's committed calibration result rides along: it is
    neither refused as extra nor copied."""
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    committed = b'{"kind": "calibration", "version": 1}\n'
    results = tmp_path / "checkout-results"
    results.mkdir()
    (results / "calibration-judge_v1-20261211T0000Z.json").write_bytes(committed)
    (artifact / "eval" / "results" / "calibration-judge_v1-20261211T0000Z.json").write_bytes(committed)
    assert main(import_argv(artifact, results)) == 0
    assert sorted(p.name for p in results.iterdir()) == sorted(
        ["calibration-judge_v1-20261211T0000Z.json", PICK_NAME, score_name(HAIKU), summaries_name(HAIKU)])


def test_import_refuses_a_committed_name_with_other_bytes(tmp_path: Path, capsys, monkeypatch, at_repo):
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    results = tmp_path / "checkout-results"
    results.mkdir()
    (results / "calibration-judge_v1-20261211T0000Z.json").write_bytes(b'{"kind": "calibration"}\n')
    (artifact / "eval" / "results" / "calibration-judge_v1-20261211T0000Z.json").write_bytes(b'{"changed": 1}\n')
    assert main(import_argv(artifact, results)) == 3
    assert sorted(p.name for p in results.iterdir()) == ["calibration-judge_v1-20261211T0000Z.json"]


def test_import_refuses_a_result_naming_a_held_out_title(tmp_path: Path, capsys, monkeypatch, at_repo):
    sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    monkeypatch.setattr(pick, "HELDOUT_LABELS", sc.labels)
    monkeypatch.setattr(pick, "HELDOUT_MANIFEST", sc.manifest)

    def add_title(d: dict[str, Any]) -> None:
        d["note"] = sc.row("I7").title

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), add_title)
    rehash(artifact)
    results = tmp_path / "checkout-results"
    assert main(import_argv(artifact, results)) == 3
    out = capsys.readouterr().out
    assert out.startswith("error:") and "title" in out and sc.row("I7").title not in out
    assert not results.exists()


def test_import_refuses_when_the_held_out_labels_cannot_be_read(tmp_path: Path, capsys, monkeypatch, at_repo):
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    monkeypatch.setattr(pick, "HELDOUT_LABELS", tmp_path / "absent.jsonl")
    assert main(import_argv(artifact, tmp_path / "checkout-results")) == 3


def test_import_refuses_a_result_whose_model_differs_from_its_run(tmp_path: Path, capsys, monkeypatch, at_repo):
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)

    def other_model(d: dict[str, Any]) -> None:
        d["model"] = SONNET

    rewrite(artifact / "eval" / "results" / score_name(HAIKU), other_model)
    rehash(artifact)
    assert main(import_argv(artifact, tmp_path / "checkout-results")) == 3


def test_import_refuses_a_file_over_the_size_cap(tmp_path: Path, capsys, monkeypatch, at_repo):
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    monkeypatch.setattr(datawriter, "MAX_FILE_BYTES", 100)
    assert main(import_argv(artifact, tmp_path / "checkout-results")) == 3


def test_is_ancestor_refuses_a_malformed_sha():
    assert pick._is_ancestor("HEAD") is False
    assert pick._is_ancestor("--all") is False


def test_import_names_the_file_never_its_text(tmp_path: Path, capsys, monkeypatch, at_repo):
    _sc, artifact = _artifact(tmp_path, capsys, monkeypatch)
    target = artifact / "eval" / "results" / score_name(HAIKU)
    target.write_bytes(target.read_bytes() + b"\n")
    assert main(import_argv(artifact, tmp_path / "checkout-results")) == 3
    out = capsys.readouterr().out
    assert score_name(HAIKU) in out and "SHA-256" in out


# --- cost-report CLI ----------------------------------------------------------------------------------------------


def test_cost_report_cli_refuses_a_sub_result_whose_hash_differs(tmp_path: Path, capsys):
    sc = build(tmp_path / "run")
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    run_pick(sc, capsys)
    target = sc.results / score_name(HAIKU)
    target.write_bytes(target.read_bytes() + b"\n")
    out = tmp_path / "cost.md"
    code = main(["cost-report", "--pick", str(sc.results / PICK_NAME), "--recording", str(RECORDING),
                 "--results", str(sc.results), "--out", str(out)])
    assert code == 3 and not out.exists()


def test_cost_report_cli_refuses_a_file_that_is_not_a_pick(tmp_path: Path, capsys):
    bad = tmp_path / "pick-20261211T0130Z.json"
    bad.write_text('{"version": 1, "kind": "score"}\n', encoding="utf-8")
    out = tmp_path / "cost.md"
    assert main(["cost-report", "--pick", str(bad), "--results", str(tmp_path), "--out", str(out)]) == 3
    assert not out.exists()


def test_cost_report_cli_names_a_passing_calibration_result_for_the_pick_judge(tmp_path: Path, capsys):
    sc = build(tmp_path / "run")
    sc.write_score(HAIKU)
    sc.write_summaries(HAIKU)
    run_pick(sc, capsys)
    judge = read(sc.results / PICK_NAME)["judge"]
    cal = {"version": 1, "kind": "calibration", "pass": True, "judge_model": judge["model"],
           "judge_prompt_sha256": judge["prompt_sha256"]}
    (sc.results / "calibration-judge_v1-20261211T0000Z.json").write_text(json.dumps(cal), encoding="utf-8")
    out = tmp_path / "cost.md"
    assert main(["cost-report", "--pick", str(sc.results / PICK_NAME), "--recording", str(RECORDING),
                 "--results", str(sc.results), "--out", str(out)]) == 0
    assert "judge calibrated `calibration-judge_v1-20261211T0000Z.json`" in out.read_text(encoding="utf-8")
    assert sha_file(out)  # written once, UTF-8
