"""O7-10 in `.github/workflows/daily.yml`: exit 7 (`cost-cap-published`) is a published run.

His card (27 Dec 14:31Z, "Yes, 40 pages; publish and alert"): a cost cap while promoting reserves publishes
the edition made so far and alerts him. The run exits `run.EXIT_COST_CAP_PUBLISHED` (7); the workflow must
deploy it like 0, 5 and 6, in the `publish` job and the `dry-run` job, and the `publish` job's Result step
still exits non-zero (7), which is GitHub's failure email. Contract: pipeline/README.md, "Alert output" and
"Daily workflow". `daily.yml` is protected (.github/): the builder changes it under the owner's label.

The `if:` conditions are evaluated with tests/workflows/test_daily.py's reader and expression evaluator
(imported as a module, so its tests are not collected twice); nothing is pattern-matched.
"""
from __future__ import annotations

from pathlib import Path

from tests.workflows import test_daily as d

PUBLISHED_WITH_ALERT = "7"


def test_o7_10_daily_publish_job_deploys_a_cost_cap_published_run() -> None:
    walk = d.walk_publish(d.base_ctx(), d.normal_outputs(code=PUBLISHED_WITH_ALERT))
    assert walk.did(d.commit_step()), "the data-branch commit runs for exit 7"
    assert walk.did(d.deploy_step()), "exit 7 published the edition: the deploy runs as for 0, 5 and 6"
    for c in ("0", "5", "6"):
        assert d.walk_publish(d.base_ctx(), d.normal_outputs(code=c)).did(d.deploy_step()), c
    failed = d.walk_publish(d.base_ctx(), d.normal_outputs(code=PUBLISHED_WITH_ALERT),
                            outcomes={d.commit_step().index: "failure"})
    assert not failed.did(d.deploy_step()), "no deploy after a failed commit, for exit 7 too"


def test_o7_10_daily_dry_run_job_builds_the_site_for_a_cost_cap_published_run() -> None:
    dry = d.job("dry-run")
    run, commit, build = d.run_step(dry), d.commit_step(dry), d.deploy_step(dry)
    assert run.id and commit.id, "the dry-run run and commit steps have ids"
    sc = d.Scenario(d.base_ctx(event="pull_request"))
    sc.ctx[f"steps.{run.id}.outputs.code"] = PUBLISHED_WITH_ALERT
    sc.ctx[f"steps.{commit.id}.outcome"] = "success"
    assert d.condition(build.fields.get("if"), sc), "the dry-run site build runs for exit 7 as for 0, 5 and 6"
    sc.ctx[f"steps.{commit.id}.outcome"] = "failure"
    assert not d.condition(build.fields.get("if"), sc), "no site build after a failed writer"


def test_o7_10_daily_result_exits_7_after_deploying_so_the_owner_is_emailed(tmp_path: Path) -> None:
    walk = d.walk_publish(d.base_ctx(), d.normal_outputs(code=PUBLISHED_WITH_ALERT))
    assert walk.did(d.deploy_step()), "the edition is deployed before the alert"
    result = d.job("publish").steps[-1]
    assert walk.did(result), "the Result step runs"
    ctx = d.base_ctx()
    roles = {"plan": d.plan_step(), "run": d.run_step(), "commit": d.commit_step(), "deploy": d.deploy_step()}
    for k, v in d.normal_outputs(code=PUBLISHED_WITH_ALERT)["plan"].items():
        ctx[f"steps.{roles['plan'].id}.outputs.{k}"] = v
    ctx[f"steps.{roles['run'].id}.outputs.code"] = PUBLISHED_WITH_ALERT
    for role in ("run", "commit", "deploy"):
        if roles[role].id:
            ctx[f"steps.{roles[role].id}.outcome"] = "success"
    ran = d.run_bash(tmp_path, result, ctx, {})
    assert ran.code == 7, f"Result exits 7 (the failure email): {ran.code}\n{ran.stdout}\n{ran.stderr}"
