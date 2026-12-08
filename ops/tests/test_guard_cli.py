"""Builder's tests for the API glue in ops/guard_cli.py (not the guard contract)."""
from __future__ import annotations

from ops import guard_cli

SHA = "a" * 40


def run(title: str, base: str = "main", number: int = 7) -> dict:
    # Shape of a GitHub pull_request_target run, as seen live on 8 Dec: `name` is the
    # workflow, `display_title` the run-name, head_branch/head_sha are the PR's head,
    # and the base branch is only in pull_requests.
    return {
        "name": "guard",
        "display_title": title,
        "head_branch": "claude/some-branch",
        "head_sha": SHA,
        "pull_requests": [{"number": number, "base": {"ref": base}}],
    }


def stub(monkeypatch, runs: list[dict]) -> None:
    monkeypatch.setattr(guard_cli, "api", lambda path: {"workflow_runs": runs})


def test_finds_newest_labeled_run_for_this_pr(monkeypatch):
    stub(monkeypatch, [
        run(f"guard 7 synchronize - {'c' * 40}"),
        run(f"guard 7 labeled approved-by-owner {SHA}"),
        run(f"guard 7 labeled approved-by-owner {'d' * 40}"),
    ])
    assert guard_cli.labelled_sha(7) == SHA


def test_ignores_other_prs_and_other_labels(monkeypatch):
    stub(monkeypatch, [run(f"guard 8 labeled approved-by-owner {SHA}"), run(f"guard 7 labeled ready {SHA}")])
    assert guard_cli.labelled_sha(7) is None


def test_ignores_runs_whose_pr_targets_another_branch(monkeypatch):
    stub(monkeypatch, [
        run(f"guard 7 labeled approved-by-owner {SHA}", base="side"),
        {**run(f"guard 7 labeled approved-by-owner {SHA}"), "pull_requests": []},
        run(f"guard 7 labeled approved-by-owner {SHA}", number=8),
    ])
    assert guard_cli.labelled_sha(7) is None


def test_ignores_malformed_titles(monkeypatch):
    stub(monkeypatch, [
        run(f"guard 7 labeled approved-by-owner {SHA} extra"),
        run("guard 7 labeled approved-by-owner not-a-sha"),
        {"name": "guard"},
    ])
    assert guard_cli.labelled_sha(7) is None


def test_reads_display_title_not_workflow_name(monkeypatch):
    stub(monkeypatch, [{**run("x"), "name": f"guard 7 labeled approved-by-owner {SHA}"}])
    assert guard_cli.labelled_sha(7) is None


def test_same_commit_means_nothing_changed():
    assert guard_cli.changed_between(SHA, SHA, 7) == ()


def test_unknown_commit_means_unknown():
    assert guard_cli.changed_between(None, SHA, 7) is None
