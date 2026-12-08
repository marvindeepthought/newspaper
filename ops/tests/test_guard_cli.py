"""Builder's tests for the API glue in ops/guard_cli.py (not the guard contract)."""
from __future__ import annotations

from ops import guard_cli

SHA = "a" * 40
MAIN_SHA = "b" * 40


def run(title: str, branch: str = "main", head: str = MAIN_SHA) -> dict:
    # Shape of a GitHub workflow run: `name` is the workflow, `display_title` the run-name.
    return {"name": "guard", "display_title": title, "head_branch": branch, "head_sha": head}


def stub(monkeypatch, runs: list[dict]) -> None:
    monkeypatch.setattr(guard_cli, "api", lambda path: {"workflow_runs": runs})
    monkeypatch.setattr(guard_cli, "on_main", lambda sha: sha == MAIN_SHA)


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


def test_ignores_runs_not_on_main(monkeypatch):
    stub(monkeypatch, [
        run(f"guard 7 labeled approved-by-owner {SHA}", branch="side"),
        run(f"guard 7 labeled approved-by-owner {SHA}", head="e" * 40),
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
    stub(monkeypatch, [{"name": f"guard 7 labeled approved-by-owner {SHA}", "display_title": "x",
                        "head_branch": "main", "head_sha": MAIN_SHA}])
    assert guard_cli.labelled_sha(7) is None


def test_same_commit_means_nothing_changed():
    assert guard_cli.changed_between(SHA, SHA, 7) == ()


def test_unknown_commit_means_unknown():
    assert guard_cli.changed_between(None, SHA, 7) is None
