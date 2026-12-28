"""O9-2 and O9-4 on ci.yml, digest.yml and morning.yml (Role: test-author).

Contract: ops/README.md, "Weekly Health section (issue O9)". The reader, `if:` evaluator, bash runner and `walk` are
test_morning.py's, loaded as one private copy per workflow. `git`, `python` and `node` are stubs: no network.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_o9_{name}", Path(__file__).with_name("test_morning.py"))
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.WORKFLOW = WORKFLOWS / f"{name}.yml"
    return module


ci, digest, morning = _load("ci"), _load("digest"), _load("morning")


# ================================================================ ci.yml (O9-4)


def push(n: int = 1) -> dict[str, Any]:
    """A push to main. The changed file matches no job's paths, so only the push itself can start them."""
    ctx: dict[str, Any] = ci.w.base_ctx(event="push")
    ctx.update({"github.workflow": "ci", "github.run_id": str(1000 + n), "github.run_number": str(n),
                "github.sha": f"{n:040x}", "github.event.before": f"{n - 1:040x}", "github.event.after": f"{n:040x}"})
    return ctx


def pull(number: int = 7, n: int = 1) -> dict[str, Any]:
    ctx: dict[str, Any] = ci.w.base_ctx(event="pull_request", ref=f"refs/pull/{number}/merge")
    ctx.update({"github.workflow": "ci", "github.run_id": str(2000 + n), "github.run_number": str(n),
                "github.sha": f"{n:040x}", "github.head_ref": f"claude/b{number}", "github.base_ref": "main",
                "github.event.number": str(number), "github.event.pull_request.number": str(number),
                "github.event.pull_request.base.sha": "a" * 40, "github.event.pull_request.head.sha": "b" * 40})
    return ctx


def ci_jobs(tmp: Path, ctx: dict[str, Any], changed: str) -> dict[str, bool]:
    """Which jobs start: `changes` runs under bash with a `git` that lists `changed`."""
    runner = ci.w.Runner(tmp, {"git": f'case " $* " in *" diff "*) printf "%s\\n" {changed};; esac\nexit 0\n'})
    started = {"changes": ci.starts("changes", ctx)}
    ctx = dict(ctx)
    result = "skipped"
    if started["changes"]:
        got = ci.walk(runner, "changes", ctx)
        assert got.status == "success", got.log
        result = got.status
        ctx.update({f"needs.changes.outputs.{k}": v for k, v in got.outputs.items()})
    ctx["needs.changes.result"] = result
    for name in ci.w.jobs():
        if name != "changes":
            started[name] = ci.starts(name, ctx, *([result] if "changes" in ci.needs(name) else []))
    return started


def test_o9_4_ci_runs_on_pull_requests_and_on_pushes_to_main_only() -> None:
    events = ci.w.events()
    assert set(events) == {"pull_request", "push"}, sorted(events)
    assert ci.w.list_value(events["push"], "branches") == ["main"]
    assert set(ci.w.mapping(events["push"])) == {"branches"}, "every push: no path filter"
    assert ci.w.mapping(ci.w.top_level()["permissions"][1]) == {"contents": "read"}
    assert not re.search(r"\bsecrets\b", ci.w.code())


@pytest.mark.parametrize("changed", ["docs/prd.md", "app/src/main.ts"])
def test_o9_4_every_job_is_on_for_a_push_to_main(tmp_path: Path, changed: str) -> None:
    started = ci_jobs(tmp_path, push(), changed)
    assert {"changes", "python", "app", "worker"} <= set(started)
    assert [n for n, on in started.items() if not on and n != "changes"] == []


@pytest.mark.parametrize(
    ("changed", "want"),
    [("scheduler/worker.js", {"worker"}), (".github/workflows/ci.yml", {"python", "app", "worker"}),
     ("docs/prd.md", set()), ("ops/health.py", {"python"})],
)
def test_o9_4_a_pull_request_starts_the_jobs_its_files_need(tmp_path: Path, changed: str, want: set[str]) -> None:
    started = ci_jobs(tmp_path, pull(), changed)
    assert "worker" in started, sorted(started)
    assert {n for n, on in started.items() if on and n != "changes"} == want


def test_o9_4_the_worker_job_runs_the_workers_tests(tmp_path: Path) -> None:
    job = ci.w.job("worker")
    steps = [s for s in ci.w.run_steps(job) if re.search(r"\bnode\s+--test\b", ci.w.strip_run(s))]
    assert len(steps) == 1, [s.label for s in job.steps]
    step = steps[0]
    assert step.index > min(s.index for s in job.steps if s.uses.startswith("actions/checkout@"))
    node = [s for s in job.steps if s.uses.startswith("actions/setup-node@")]
    assert [s.with_.get("node-version") for s in node] == ["22"], "as the app job; scheduler/README.md"
    defaults = re.search(r"working-directory:\s*(\S+)", "\n".join(job.blocks.get("defaults", [])))
    where = (step.fields.get("working-directory") or (defaults.group(1) if defaults else "")).strip("'\"./")

    r = ci.w.Runner(tmp_path, {"node": "echo 'not ok 1'; exit 1\n"})
    folder = r.workspace if where == "scheduler" else r.workspace / "scheduler"
    folder.mkdir(exist_ok=True)
    (folder / "one.test.mjs").write_text("")
    (folder / "two.test.mjs").write_text("")
    got = r.run(step, push())
    prefix = "" if where == "scheduler" else "scheduler/"
    args = [a.removeprefix("./") for a in got.calls["node"][0]]
    # The shell or Node's own test runner may expand the pattern.
    assert args[0] == "--test"
    assert args[1:] in ([f"{prefix}*.test.mjs"], [f"{prefix}one.test.mjs", f"{prefix}two.test.mjs"]), args
    assert got.code != 0, "a failing test fails the job"
    assert "continue-on-error" not in job.code
    assert job.keys.get("timeout-minutes"), "a time limit, as the other jobs"


def test_o9_4_new_actions_are_pinned_and_keep_no_credentials() -> None:
    used = [s for s in ci.w.job("worker").steps if s.uses]
    known = {s.uses for name in ("python", "app") for s in ci.w.job(name).steps if s.uses}
    assert used and {s.uses for s in used} <= known
    for s in used:
        if s.uses.startswith("actions/checkout@"):
            assert s.with_.get("persist-credentials") == "false"


def concurrency(ctx: dict[str, Any]) -> tuple[str, bool]:
    _, body = ci.w.top_level()["concurrency"]
    values, sc = ci.w.mapping(body), ci.w.Scenario(dict(ctx))
    cancel = ci.w.interpolate(values.get("cancel-in-progress", "false"), sc)
    return ci.w.interpolate(values["group"], sc), cancel == "true"


def test_o9_4_a_push_run_is_never_cancelled_by_a_later_one() -> None:
    # In a shared group GitHub also cancels the run that is waiting, whatever cancel-in-progress says.
    assert concurrency(push(1))[0] != concurrency(push(2))[0]
    assert concurrency(pull(7, 1)) == concurrency(pull(7, 2)), "a newer push to a PR still replaces the older run"
    assert concurrency(pull(7))[1] is True
    assert len({concurrency(c)[0] for c in (pull(7), pull(8), push(1))}) == 3


# ================================================================ digest.yml (O9-2)


def test_o9_2_digest_checks_out_the_data_branch_read_only_before_it_builds() -> None:
    steps = digest.w.job("digest").steps
    data = [s for s in steps if digest.is_data_checkout(s)]
    assert len(data) == 1, [s.label for s in steps]
    assert data[0].with_.get("path", "").strip("./") == "data"
    assert data[0].with_.get("persist-credentials") == "false"
    own = next(s for s in steps if s.uses.startswith("actions/checkout@") and not digest.is_data_checkout(s))
    main = next(s for s in steps if s.run is not None and "ops.digest_cli" in s.run)
    assert own.index < data[0].index < main.index, "the repo's own checkout would wipe the folder"
    assert data[0].uses == own.uses, "the same pin"
    assert digest.w.mapping(digest.w.top_level()["permissions"][1]) == {
        "contents": "read", "actions": "read", "checks": "read", "pull-requests": "read", "statuses": "read",
        "issues": "write"}, "checks: the failed jobs' annotations (issue O10)"


def test_o9_2_digests_run_one_at_a_time_and_none_is_cancelled() -> None:
    top = digest.w.top_level()
    assert "concurrency" in top, "two at once could both post"
    assert digest.w.mapping(top["concurrency"][1]) == {"group": "digest", "cancel-in-progress": "false"}
    assert "concurrency" not in digest.w.job("digest").blocks


# ================================================================ morning.yml (O9-2)


def report_step() -> Any:
    steps = [s for s in morning.w.run_steps(morning.w.job("report")) if "ops.health_cli" in morning.w.strip_run(s)]
    assert len(steps) == 1, "one `python -m ops.health_cli posted` step"
    return steps[0]


def test_o9_2_the_report_job_stands_alone_and_does_not_hold_up_the_ping() -> None:
    assert "report" in morning.w.jobs(), sorted(morning.w.jobs())
    assert morning.needs("report") == set()
    assert morning.needs("ping") == {"check", "browser"} and morning.needs("browser") == {"check"}
    assert morning.w.job("report").keys.get("timeout-minutes")


def test_o9_2_the_report_job_runs_only_when_daily_live_is_true() -> None:
    assert morning.starts("report", morning.needs_ctx())
    for value in ("", "false", "1"):
        assert not morning.starts("report", morning.needs_ctx(live_var=value)), f"DAILY_LIVE={value!r}"


@pytest.mark.parametrize(
    ("line", "code"),
    [("ok 2027-01-04", 0), ("nothing due", 0), ("health-report-missing 2027-01-04", 1),
     ("health-report-unknown 2027-01-04", 1)],
)
def test_o9_2_the_report_job_runs_posted_and_passes_its_result_on(tmp_path: Path, line: str, code: int) -> None:
    stub = f'if [ "$1 $2" = "-m ops.health_cli" ]; then echo "{line}"; exit {code}; fi\nexit 0\n'
    r = morning.w.Runner(tmp_path, {"python": stub, "python3": stub})
    got = morning.walk(r, "report", morning.needs_ctx())
    assert [a for a in got.of("python") if "ops.health_cli" in a] == [["-m", "ops.health_cli", "posted"]]
    assert got.status == ("success" if code == 0 else "failure"), "a failed job is the email"
    assert line in got.log + got.summary


def test_o9_2_the_report_job_holds_no_secret_and_can_only_read() -> None:
    job = morning.w.job("report")
    assert not re.search(r"\bsecrets\b", job.code)
    assert "github.token" in report_step().env.get("GITHUB_TOKEN", ""), "guard_cli.api needs the run's own token"
    levels = morning.w.job_mapping(job, "permissions") or morning.w.mapping(morning.w.top_level()["permissions"][1])
    assert levels and set(levels.values()) <= {"read", "none"}, levels
    checkouts = [s for s in job.steps if s.uses.startswith("actions/checkout@")]
    assert checkouts and all(s.with_.get("persist-credentials") == "false" for s in checkouts)
    known = {s.uses for name in ("check", "browser") for s in morning.w.job(name).steps if s.uses}
    assert {s.uses for s in job.steps if s.uses} <= known, "the pins already used here"
