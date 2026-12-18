"""E3 builder checks of `.github/workflows/dev-run.yml`'s `calibration` target (pipeline/README.md,
"Judge calibration (E3)", "`dev-run.yml` change").

O5's tests (tests/workflows/test_dev_run.py) are left as they are; this file reuses their text
parser and their bash harness (`python` stubbed, no network, no model call).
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

BUNDLE_FILES = ("dev/calibration/manifest.json", "dev/calibration/summaries.jsonl", "dev/calibration/verdicts.jsonl")


def _step(name: str) -> Step:
    found = [s for s in steps() if s.fields.get("name") == name]
    assert len(found) == 1, f"one step named {name!r}; found {len(found)}"
    return found[0]


def _target_step() -> Step:
    found = [s for s in steps() if s.run is not None and "case \"$TARGET\"" in s.run]
    assert len(found) == 1, "one run: step switches on $TARGET"
    return found[0]


def _upload(name: str) -> str:
    found = [s for s in steps_using("actions/upload-artifact")
             if re.search(rf"^\s*name:\s*{re.escape(name)}\s*$", s, re.M)]
    assert len(found) == 1, f"one upload step named {name}"
    return found[0]


def _paths(step_text: str) -> list[str]:
    lines = step_text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.strip().startswith("path:"))
    inline = lines[at].split(":", 1)[1].strip()
    if inline and inline != "|":
        return [inline]
    level = len(lines[at]) - len(lines[at].lstrip())
    out = []
    for line in lines[at + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= level:
            break
        if line.strip():
            out.append(line.strip())
    return out


def test_target_choice_offers_calibration_beside_pipeline_and_eval() -> None:
    [target] = blocks("target")
    children = target.children()
    assert children["type"] == "choice"
    # E4 adds `e4` after calibration, then `dev-score` (tests/workflows/test_dev_run_e4_builder.py).
    assert re.sub(r"\s", "", children["options"]) == "[pipeline,eval,calibration,e4,dev-score]"
    assert "calibration (the E3 judge calibration bundle)" in children["description"]


def test_inputs_are_still_only_target_and_now() -> None:
    [inputs] = blocks("inputs")
    assert set(inputs.children()) == {"target", "now"}


def test_resolve_step_makes_dev_calibration() -> None:
    run = _step("Resolve the clock and folders").run or ""
    assert re.search(r"^\s*mkdir -p [^\n]*\bdev/calibration\b", run, re.M)


def test_calibration_target_runs_calibration_bundle_with_the_dev_key_and_both_cost_roots(tmp_path: Path) -> None:
    step = _target_step()
    assert step.env.get("ANTHROPIC_API_KEY_DEV") == "${{ secrets.ANTHROPIC_API_KEY_DEV }}"
    for present in (False, True):
        ctx = {"inputs.target": "calibration", "inputs.now": "", "github.event.inputs.target": "calibration",
               "steps.data.outputs.present": "true" if present else "false"}
        calls = run_target_step(tmp_path / f"present-{present}", step, ctx, present)
        assert len(calls) == 1, calls
        argv = calls[0]
        assert argv[:3] == ["-m", "pipeline.eval", "calibration-bundle"]
        assert argv[argv.index("--now") + 1] == FIXED_NOW
        assert argv[argv.index("--bundle") + 1] == "dev/calibration/"
        assert "--out" in argv
        roots = [argv[i + 1] for i, a in enumerate(argv) if a == "--month-costs"]
        assert roots == (["dev-costs/", "data/runs/"] if present else ["dev-costs/"])
        # no flag changes the model, prompt, judge or hosts; the $1.50 cap is calibration.RUN_CAP_USD
        assert not {"--model", "--prompt", "--hosts", "--count", "--replies", "--pages"} & set(argv)


def test_calibration_upload_holds_only_the_three_bundle_files_for_30_days() -> None:
    step = _upload("dev-calibration-${{ github.run_attempt }}")
    assert re.search(r"^\s*if:\s*always\(\)\s*$", step, re.M)
    assert re.search(r"^\s*if-no-files-found:\s*ignore\s*$", step, re.M)
    assert re.search(r"^\s*retention-days:\s*30\s*$", step, re.M)
    assert sorted(_paths(step)) == sorted(BUNDLE_FILES)


def test_no_other_upload_includes_dev_calibration_or_dev_evals() -> None:
    for step in steps_using("actions/upload-artifact"):
        if "dev-calibration-" in step:
            continue
        for path in _paths(step):
            if path.startswith("!"):
                continue
            assert "dev/calibration" not in path and "dev/evals" not in path, path


def test_summary_appends_the_verdicts_sha256_when_the_bundle_exists(tmp_path: Path) -> None:
    step = _step("Summary")
    assert step.run is not None and "${{" not in step.run
    for exists in (True, False):
        tmp = tmp_path / str(exists)
        ws = tmp / "ws"
        for d in ("bin", "home", "runner-temp"):
            (tmp / d).mkdir(parents=True)
        (ws / "dev" / "calibration").mkdir(parents=True)
        data = b'{"story_id": "x"}\n'
        if exists:
            (ws / "dev" / "calibration" / "verdicts.jsonl").write_bytes(data)
        env = base_env(tmp)
        env["PATH"] = "/usr/bin:/bin"
        env["OUT"] = ""
        script = tmp / "summary.sh"
        script.write_text(step.run)
        done = subprocess.run(["bash", "--noprofile", "--norc", *shell_flags(step), str(script)], cwd=ws, env=env,
                              capture_output=True, text=True, timeout=30, check=False)
        assert done.returncode == 0, done.stderr
        summary = (tmp / "gh-summary").read_text()
        digest = hashlib.sha256(data).hexdigest()
        assert (digest in summary) is exists
        assert ("verdicts.jsonl SHA-256" in summary) is exists


def test_workflow_names_no_new_secret_or_host() -> None:
    text = code()
    assert set(re.findall(r"secrets\.([A-Z0-9_]+)", text)) == {"ANTHROPIC_API_KEY_DEV", "GITHUB_TOKEN"}
    assert not re.search(r"https?://", text)
