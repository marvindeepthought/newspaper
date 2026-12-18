"""E4 test-author checks of `.github/workflows/dev-run.yml`'s `dev-score` target (pipeline/README.md, "Model pick
(E4)", "`dev-run.yml` change"; Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun").

`dev-score` runs the E1a scoring eval on the dev half with its defaults otherwise:
`python -m pipeline.eval score --split dev --now "$NOW" --out "$EVAL_OUT" "${roots[@]}"`. Its result (with
`per_story`, allowed for the dev half) lands in `eval/results/` and goes up in `dev-run-<n>`; its `cost.jsonl` in
`dev-cost-<n>`; the job timeout stays 45 minutes for it. Held-out runs (`eval`, `e4`) are unchanged.

Black-box: reads the workflow text and runs the target step under bash with `python` stubbed, through O5's
harness (tests/workflows/test_dev_run.py). No network, no model call.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.workflows.test_dev_run import FIXED_NOW, Step, blocks, run_target_step, steps, steps_using

CASE_LINE = 'dev-score) python -m pipeline.eval score --split dev --now "$NOW" --out "$EVAL_OUT" "${roots[@]}" ;;'
TIMEOUT = "${{ inputs.target == 'e4' && 180 || 45 }}"
OFFLINE_OR_OTHER_FLAGS = {
    "--model", "--prompt", "--steps", "--results", "--replies", "--pages", "--labels", "--bars", "--artifacts",
    "--excluded-ids", "--manifest", "--dump-requests", "--feeds", "--editions", "--health",
}


def _target_step() -> Step:
    found = [s for s in steps() if s.run is not None and 'case "$TARGET"' in s.run]
    assert len(found) == 1, "one run: step switches on $TARGET"
    return found[0]


def _ctx(target: str, present: bool) -> dict[str, str]:
    return {
        "inputs.target": target,
        "inputs.now": "",
        "github.event.inputs.target": target,
        "github.event.inputs.now": "",
        "steps.data.outputs.present": "true" if present else "false",
    }


def _calls(tmp: Path, target: str, present: bool) -> list[list[str]]:
    step = _target_step()
    return run_target_step(tmp / f"{target}-present-{present}", step, _ctx(target, present), present)


def _roots(present: bool) -> list[str]:
    roots = ["--month-costs", "dev-costs/"]
    return [*roots, "--month-costs", "data/runs/"] if present else roots


def _upload_paths(name: str) -> list[str]:
    pattern = rf"^\s*name:\s*{re.escape(name)}\s*$"
    found = [s for s in steps_using("actions/upload-artifact") if re.search(pattern, s, re.M)]
    assert len(found) == 1, f"one upload step named {name}"
    return _paths(found[0])


def _paths(step_text: str) -> list[str]:
    lines = step_text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.strip().startswith("path:"))
    inline = lines[at].split(":", 1)[1].strip()
    if inline and inline != "|":
        return [inline]
    level = len(lines[at]) - len(lines[at].lstrip())
    out = []
    for line in lines[at + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= level:
            break
        if line.strip():
            out.append(line.strip())
    return out


def _timeout_for(target: str) -> int:
    found = blocks("timeout-minutes")
    assert len(found) == 1, "one timeout-minutes: key (the job's)"
    expr = found[0].value.strip()
    m = re.fullmatch(r"\$\{\{\s*inputs\.target\s*==\s*'([\w-]+)'\s*&&\s*(\d+)\s*\|\|\s*(\d+)\s*\}\}", expr)
    assert m, expr
    return int(m.group(2)) if target == m.group(1) else int(m.group(3))


# ---------------------------------------------------------------- the choice list


def test_dev_score_target_choice_list_is_pipeline_eval_calibration_e4_dev_score() -> None:
    [target] = blocks("target")
    children = target.children()
    assert children.get("type") == "choice", children
    assert re.sub(r"\s", "", children.get("options", "")) == "[pipeline,eval,calibration,e4,dev-score]", children
    assert children.get("default") == "pipeline", children


def test_dev_score_adds_no_input() -> None:
    [inputs] = blocks("inputs")
    assert set(inputs.children()) == {"target", "now"}


# ---------------------------------------------------------------- the command


def test_dev_score_case_line_is_the_contracts() -> None:
    run = _target_step().run or ""
    assert re.search(rf"^\s*{re.escape(CASE_LINE)}\s*$", run, re.M), run


@pytest.mark.parametrize("present", [False, True], ids=["data-missing", "data-present"])
def test_dev_score_runs_exactly_score_split_dev_with_now_out_and_cost_roots(tmp_path: Path, present: bool) -> None:
    calls = _calls(tmp_path, "dev-score", present)
    assert len(calls) == 1, f"dev-score makes exactly one python call: {calls}"
    # The harness resolves every non-input `${{ }}` (the computed now, steps.when.outputs.eval_out) to FIXED_NOW.
    expected = ["-m", "pipeline.eval", "score", "--split", "dev", "--now", FIXED_NOW, "--out", FIXED_NOW]
    expected += _roots(present)
    assert calls[0] == expected, calls[0]


def test_dev_score_uses_the_dev_key_and_the_eval_folder() -> None:
    step = _target_step()
    assert step.env.get("ANTHROPIC_API_KEY_DEV") == "${{ secrets.ANTHROPIC_API_KEY_DEV }}"
    assert step.env.get("EVAL_OUT") == "${{ steps.when.outputs.eval_out }}"  # dev/evals/<day>/<run id>/


@pytest.mark.parametrize("present", [False, True], ids=["data-missing", "data-present"])
def test_dev_score_defaults_otherwise_no_model_prompt_or_offline_flag(tmp_path: Path, present: bool) -> None:
    calls = _calls(tmp_path, "dev-score", present)
    assert calls, "dev-score runs the scoring eval"
    for argv in calls:
        assert not OFFLINE_OR_OTHER_FLAGS & set(argv), argv


@pytest.mark.parametrize("present", [False, True], ids=["data-missing", "data-present"])
def test_dev_score_never_runs_pick_or_summaries(tmp_path: Path, present: bool) -> None:
    calls = _calls(tmp_path, "dev-score", present)
    assert calls, "dev-score runs the scoring eval"
    for argv in calls:
        assert argv[:3] == ["-m", "pipeline.eval", "score"], argv
        for sub in ("pick", "summaries", "calibration-bundle", "run"):
            assert sub not in argv, argv


def test_dev_score_is_the_only_dev_split_command_in_the_workflow() -> None:
    holders = [s for s in steps() if s.run is not None and re.search(r"--split\s+dev\b", s.run)]
    assert len(holders) == 1 and holders[0].index == _target_step().index, [s.index for s in holders]
    run = holders[0].run or ""
    lines = [line.strip() for line in run.splitlines() if re.search(r"--split\s+dev\b", line)]
    assert lines == [CASE_LINE], lines


# ---------------------------------------------------------------- held-out runs unchanged


@pytest.mark.parametrize("present", [False, True], ids=["data-missing", "data-present"])
def test_dev_score_leaves_the_eval_target_on_the_held_out_default(tmp_path: Path, present: bool) -> None:
    calls = _calls(tmp_path, "eval", present)
    assert len(calls) == 1, calls
    argv = calls[0]
    assert argv[:3] == ["-m", "pipeline.eval", "score"], argv
    assert "--split" not in argv, argv  # held out is the default


@pytest.mark.parametrize("present", [False, True], ids=["data-missing", "data-present"])
def test_dev_score_leaves_the_e4_target_on_the_held_out_default(tmp_path: Path, present: bool) -> None:
    calls = _calls(tmp_path, "e4", present)
    assert len(calls) == 1, calls
    argv = calls[0]
    assert argv[:3] == ["-m", "pipeline.eval", "pick"], argv
    assert "--split" not in argv, argv


# ---------------------------------------------------------------- timeout and artifacts


def test_dev_score_timeout_expression_stays_and_gives_45_minutes() -> None:
    [found] = blocks("timeout-minutes")
    assert found.value.strip() == TIMEOUT
    assert _timeout_for("dev-score") == 45
    assert _timeout_for("e4") == 180


def test_dev_score_result_goes_up_in_dev_run_and_cost_rows_in_dev_cost() -> None:
    run_paths = _upload_paths("dev-run-${{ github.run_attempt }}")
    assert "eval/results/" in run_paths, run_paths
    assert "!dev/**/cost.jsonl" in run_paths, run_paths
    assert _upload_paths("dev-cost-${{ github.run_attempt }}") == ["dev/**/cost.jsonl"]
    for step in steps_using("actions/upload-artifact"):
        for path in _paths(step):
            if path.startswith("!"):
                continue
            assert not path.startswith("artifacts"), path  # the blurb cache
            assert "dev/evals" not in path, path  # the reps' score.jsonl name each story's decision

