"""E4 builder checks of `.github/workflows/dev-run.yml`'s `e4` target (pipeline/README.md, "Model pick
(E4)", "`dev-run.yml` change").

O5's and E3's tests are left as they are (E3's options check names `e4` since E4); this file reuses
O5's text parser and bash harness (`python` stubbed, no network, no model call).
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from tests.workflows.test_dev_run import (
    FIXED_NOW,
    Step,
    base_env,
    blocks,
    code,
    run_target_step,
    shell_flags,
    steps,
    steps_using,
)
from tests.workflows.test_dev_run_calibration_builder import _paths, _step, _target_step, _upload

TIMEOUT = "${{ inputs.target == 'e4' && 180 || 45 }}"


def _job_timeout() -> str:
    found = blocks("timeout-minutes")
    assert len(found) == 1, "one timeout-minutes: key (the job's)"
    return found[0].value.strip()


def _timeout_for(target: str) -> int:
    """The job timeout expression, evaluated as GitHub does for `inputs.target == 'e4' && a || b`."""
    m = re.fullmatch(r"\$\{\{\s*inputs\.target\s*==\s*'(\w+)'\s*&&\s*(\d+)\s*\|\|\s*(\d+)\s*\}\}", _job_timeout())
    assert m, _job_timeout()
    return int(m.group(2)) if target == m.group(1) else int(m.group(3))


def test_target_choice_offers_e4_after_the_others() -> None:
    [target] = blocks("target")
    children = target.children()
    assert re.sub(r"\s", "", children["options"]) == "[pipeline,eval,calibration,e4,dev-score]"
    assert "e4 (the E4 model pick: score and summaries evals per model)" in children["description"]
    assert children["default"] == "pipeline"


def test_inputs_are_still_only_target_and_now() -> None:
    [inputs] = blocks("inputs")
    assert set(inputs.children()) == {"target", "now"}


def test_job_timeout_is_180_minutes_for_e4_only() -> None:
    assert _job_timeout() == TIMEOUT
    assert _timeout_for("e4") == 180
    for other in ("pipeline", "eval", "calibration", "dev-score"):
        assert _timeout_for(other) == 45


def test_e4_case_line_is_the_contracts() -> None:
    run = _target_step().run or ""
    line = 'e4) python -m pipeline.eval pick --now "$NOW" --out "$EVAL_OUT" "${roots[@]}" ;;'
    assert re.search(rf"^\s*{re.escape(line)}\s*$", run, re.M), run


def test_e4_target_runs_pick_with_the_dev_key_and_both_cost_roots(tmp_path: Path) -> None:
    step = _target_step()
    assert step.env.get("ANTHROPIC_API_KEY_DEV") == "${{ secrets.ANTHROPIC_API_KEY_DEV }}"
    assert step.env.get("EVAL_OUT") == "${{ steps.when.outputs.eval_out }}"  # dev/evals/<day>/<run id>/
    for present in (False, True):
        ctx = {"inputs.target": "e4", "inputs.now": "", "github.event.inputs.target": "e4",
               "steps.data.outputs.present": "true" if present else "false"}
        calls = run_target_step(tmp_path / f"present-{present}", step, ctx, present)
        assert len(calls) == 1, calls
        argv = calls[0]
        assert argv[:3] == ["-m", "pipeline.eval", "pick"]
        assert argv[argv.index("--now") + 1] == FIXED_NOW
        assert argv[argv.index("--out") + 1] == FIXED_NOW  # the harness's value for the resolved eval_out
        roots = [argv[i + 1] for i, a in enumerate(argv) if a == "--month-costs"]
        assert roots == (["dev-costs/", "data/runs/"] if present else ["dev-costs/"])
        # the defaults: held-out half, every step, eval/results/, the committed labels and bars; offline
        # flags never reach a dev run
        assert not {"--steps", "--results", "--replies", "--pages", "--labels", "--bars", "--artifacts",
                    "--excluded-ids", "--manifest"} & set(argv)


def test_e4_results_go_up_in_dev_run_and_cost_rows_in_dev_cost_and_nothing_else() -> None:
    run_paths = _paths(_upload("dev-run-${{ github.run_attempt }}"))
    assert "eval/results/" in run_paths and "!dev/**/cost.jsonl" in run_paths
    assert _paths(_upload("dev-cost-${{ github.run_attempt }}")) == ["dev/**/cost.jsonl"]
    for step in steps_using("actions/upload-artifact"):
        for path in _paths(step):
            if path.startswith("!"):
                continue
            # page caches and the sub-eval folders (summaries, claims, verdicts) are never uploaded
            assert not path.startswith("artifacts"), path
            assert "dev/evals" not in path, path


def _run_summary(tmp: Path, results: dict[str, bytes]) -> str:
    step: Step = _step("Summary")
    assert step.run is not None and "${{" not in step.run
    ws = tmp / "ws"
    for d in ("bin", "home", "runner-temp"):
        (tmp / d).mkdir(parents=True)
    (ws / "eval" / "results").mkdir(parents=True)
    for name, data in results.items():
        (ws / "eval" / "results" / name).write_bytes(data)
    env = base_env(tmp)
    env["PATH"] = "/usr/bin:/bin"
    env["OUT"] = ""
    script = tmp / "summary.sh"
    script.write_text(step.run)
    done = subprocess.run(["bash", "--noprofile", "--norc", *shell_flags(step), str(script)], cwd=ws, env=env,
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return (tmp / "gh-summary").read_text()


def test_summary_lists_each_result_files_sha256(tmp_path: Path) -> None:
    files = {"pick-20261211T0130Z.json": b'{"kind": "pick"}\n',
             "score-heldout-claude-haiku-5-5-score_v1-20261211T0130Z.json": b'{"kind": "score"}\n'}
    summary = _run_summary(tmp_path, files)
    assert "result files SHA-256" in summary
    for name, data in files.items():
        assert re.search(rf"^{hashlib.sha256(data).hexdigest()}  eval/results/{re.escape(name)}$", summary, re.M)


def test_summary_without_result_files_adds_no_hash_block(tmp_path: Path) -> None:
    summary = _run_summary(tmp_path, {})
    assert "result files SHA-256" not in summary


def test_e4_adds_no_secret_host_or_permission() -> None:
    text = code()
    assert set(re.findall(r"secrets\.([A-Z0-9_]+)", text)) == {"ANTHROPIC_API_KEY_DEV", "GITHUB_TOKEN"}
    assert not re.search(r"https?://", text)
    [perms] = [b for b in blocks("permissions") if b.indent == 0]
    assert perms.children() == {"contents": "read", "actions": "read"}
    assert len([s for s in steps() if s.run is not None and "pipeline.eval pick" in s.run]) == 1
