"""Glue tests for ops/merge_cli.py. Rules: test_merge.py."""
from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any

from ops import guard_cli, merge_cli

A = "a" * 40
B = "b" * 40


def test_expected_skips_comments_and_missing_file(tmp_path: Path) -> None:
    f = tmp_path / "e.txt"
    f.write_text("# note\nci\n\n other \n")
    assert merge_cli.expected(str(f)) == ("ci", "other")
    assert merge_cli.expected(str(tmp_path / "none")) == ()


def test_enabled_only_on_exact_true(tmp_path: Path) -> None:
    f = tmp_path / "a.yaml"
    assert not merge_cli.enabled(str(f))
    for text, want in [("enabled: false\n", False), ("enabled: true\n", True), ("# enabled: true\n", False),
                       ("enabled: truee\n", False)]:
        f.write_text(text)
        assert merge_cli.enabled(str(f)) is want, text


def test_main_switch_file_parses() -> None:
    # The switch's value is his call (config/automerge.yaml); the test checks only that it reads as a bool.
    assert merge_cli.enabled() in (True, False)
    assert merge_cli.expected() == ("ci",)


def test_latest_conclusions_takes_newest_pull_request_run() -> None:
    runs: list[dict[str, object]] = [
        {"name": "ci", "event": "pull_request", "created_at": "2026-12-08T10:00:00Z", "conclusion": "success"},
        {"name": "ci", "event": "pull_request", "created_at": "2026-12-08T11:00:00Z", "conclusion": None},
        {"name": "ci", "event": "push", "created_at": "2026-12-08T12:00:00Z", "conclusion": "success"},
        {"name": "x", "event": "pull_request", "created_at": "2026-12-08T09:00:00Z", "conclusion": "failure"},
    ]
    assert merge_cli.latest_conclusions(runs) == {"ci": "", "x": "failure"}


def test_reviewer_state_reads_owner_comments_for_head() -> None:
    def c(login: str, sha: str, state: str, at: str) -> dict[str, object]:
        return {"user": {"login": login}, "created_at": at,
                "body": f"<!-- reviewer-verdict sha={sha} state={state} -->\nreport"}

    comments = [c("Owner", A, "failure", "2026-12-09T10:00:00Z"), c("owner", A, "success", "2026-12-09T11:00:00Z"),
                c("stranger", A, "success", "2026-12-09T12:00:00Z"), c("owner", B, "success", "2026-12-09T13:00:00Z")]
    assert merge_cli.reviewer_state(comments, A, "owner") == "success"
    assert merge_cli.reviewer_state(comments[:1] + comments[2:3], A, "owner") == "failure"
    assert merge_cli.reviewer_state([c("stranger", A, "success", "t")], A, "owner") is None
    body = f"> <!-- reviewer-verdict sha={A} state=success -->"
    quoted: dict[str, object] = {"user": {"login": "owner"}, "created_at": "t", "body": body}
    assert merge_cli.reviewer_state([quoted], A, "owner") is None
    assert merge_cli.reviewer_state(None, A, "owner") is None
    edited = dict(comments[1], updated_at="2026-12-09T12:00:00Z")
    assert merge_cli.reviewer_state([edited], A, "owner") is None


def test_merge_all_skips_moved_head(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setenv("MERGER_TOKEN", "t")
    monkeypatch.setattr(guard_cli, "api", lambda path, *a, **k: {"state": "open", "head": {"sha": B}})

    def no_network(*a: object, **k: object) -> None:
        raise AssertionError("must not call the merge API")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    assert merge_cli.merge_all([{"number": 3, "sha": A, "merge_method": "squash"}]) == 0
    assert "head moved" in capsys.readouterr().out


def test_decide_all_holds_a_pr_it_cannot_read(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(guard_cli, "pages", lambda path, **k: [{"number": 5}])

    def boom(path: str, *a: object, **k: object) -> object:
        raise OSError("down")

    monkeypatch.setattr(guard_cli, "api", boom)
    assert merge_cli.decide_all() == []
    assert "#5: held" in capsys.readouterr().out
