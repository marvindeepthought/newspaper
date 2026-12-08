"""Glue tests for ops/guard_cli.py (workflow_run design). Pure rules: test_guard.py."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from ops import guard_cli

A = "a" * 40
B = "b" * 40
C = "c" * 40
T = datetime(2026, 12, 8, 20, 0, 0, tzinfo=UTC)


def run(sha: str, created: str, pr: int = 7) -> dict[str, object]:
    return {"head_sha": sha, "created_at": created, "pull_requests": [{"number": pr}]}


def lab(name: str, at: str) -> dict[str, object]:
    return {"event": "labeled", "label": {"name": name}, "created_at": at}


def test_label_time_is_latest_owner_label():
    tl: list[dict[str, object]] = [
        lab("approved-by-owner", "2026-12-08T19:00:00Z"),
        lab("approved-by-owner", "2026-12-08T20:00:00Z"),
        lab("ready", "2026-12-08T21:00:00Z"),
        {"event": "unlabeled", "label": {"name": "approved-by-owner"}, "created_at": "2026-12-08T22:00:00Z"},
    ]
    assert guard_cli.label_time(tl) == T


def test_label_time_none_without_label_event():
    assert guard_cli.label_time([lab("ready", "2026-12-08T20:00:00Z")]) is None


def test_labelled_sha_takes_first_run_at_label_time():
    runs = [run(A, "2026-12-08T19:59:00Z"), run(B, "2026-12-08T20:00:02Z"), run(C, "2026-12-08T20:01:00Z")]
    assert guard_cli.labelled_sha(7, T, runs) == B


def test_labelled_sha_ignores_other_prs_and_late_runs():
    runs = [run(A, "2026-12-08T20:00:01Z", pr=8), run(B, "2026-12-08T20:30:00Z")]
    assert guard_cli.labelled_sha(7, T, runs) is None


def test_labelled_sha_matches_by_branch_when_run_lists_no_pr():
    pr: dict[str, object] = {"head": {"ref": "claude/x", "repo": {"full_name": "o/r"}}}
    mine: dict[str, object] = {"head_sha": A, "created_at": "2026-12-08T20:00:01Z", "pull_requests": [],
            "head_branch": "claude/x", "head_repository": {"full_name": "o/r"}}
    fork: dict[str, object] = dict(
        mine, head_sha=B, head_repository={"full_name": "evil/r"}, created_at="2026-12-08T20:00:00Z"
    )
    other: dict[str, object] = dict(mine, head_sha=C, head_branch="claude/y", created_at="2026-12-08T20:00:00Z")
    assert guard_cli.labelled_sha(7, T, [fork, other, mine], pr) == A
    assert guard_cli.labelled_sha(7, T, [fork, other], pr) is None
    gone: dict[str, object] = {"head": {"ref": "claude/x", "repo": None}}
    assert guard_cli.labelled_sha(7, T, [dict(mine, head_repository=None)], gone) is None


def test_labelled_sha_ignores_bad_sha_and_no_label():
    assert guard_cli.labelled_sha(7, T, [run("main", "2026-12-08T20:00:01Z")]) is None
    assert guard_cli.labelled_sha(7, None, [run(A, "2026-12-08T20:00:01Z")]) is None


def test_find_prs_merges_payload_and_commit_lookup(monkeypatch):
    monkeypatch.setattr(guard_cli, "api", lambda path, *a, **k: [
        {"state": "closed", "number": 3, "head": {"sha": A}},
        {"state": "open", "number": 9, "head": {"sha": A}},
        {"state": "open", "number": 10, "head": {"sha": B}},  # stacked PR that only contains the commit
    ])
    assert guard_cli.find_prs({"pull_requests": [{"number": 12}], "head_sha": A}) == [9, 12]


def test_labelled_sha_prefers_run_nearest_label_time():
    runs = [run(A, "2026-12-08T20:00:01Z"), run(B, "2026-12-08T20:00:04Z")]
    assert guard_cli.labelled_sha(7, T, runs) == A
    runs = [run(A, "2026-12-08T19:59:58Z"), run(B, "2026-12-08T20:00:03Z")]
    assert guard_cli.labelled_sha(7, T, runs) == A


def _main(monkeypatch: Any, tmp_path: Any, prs: Any, judged: Any) -> tuple[int, list[tuple[str, str]]]:
    statuses: list[tuple[str, str]] = []
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": {"head_sha": A, "pull_requests": []}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")

    def api(path: str, method: str = "GET", body: object = None) -> object:
        if path.startswith("commits/"):
            return [{"state": "open", "number": n, "head": {"sha": A}} for n in prs]
        if path.startswith("pulls/"):
            return prs[int(path.split("/")[1])]
        raise AssertionError(path)

    monkeypatch.setattr(guard_cli, "api", api)
    monkeypatch.setattr(guard_cli, "set_status", lambda sha, state, text: statuses.append((state, text)))
    monkeypatch.setattr(guard_cli, "judge", lambda n, h, pr: judged[n])
    monkeypatch.setattr(guard_cli, "rate_pr", lambda n, pr: ("high", ["test"]))
    monkeypatch.setattr(guard_cli, "set_risk", lambda sha, level, why: statuses.append(("risk", level)))
    code = guard_cli.main()
    return code, statuses


def pr(base: str, sha: str = A) -> dict[str, object]:
    return {"state": "open", "base": {"ref": base}, "head": {"sha": sha}}


def test_main_ignores_pr_into_other_branch_and_fails_main_pr(monkeypatch, tmp_path):
    prs = {1: pr("main"), 2: pr("stack")}
    code, st = _main(monkeypatch, tmp_path, prs, {1: (False, False, ["needs label"]), 2: (True, False, [])})
    assert code == 1 and st[0][0] == "pending"
    assert st[-2] == ("failure", "#1: needs label") and st[-1] == ("risk", "high")


def test_main_any_failing_main_pr_fails(monkeypatch, tmp_path):
    prs = {1: pr("main"), 2: pr("main")}
    code, st = _main(monkeypatch, tmp_path, prs, {1: (True, False, []), 2: (False, False, ["x"])})
    assert code == 1 and st[-2][0] == "failure"


def test_main_no_main_pr_passes(monkeypatch, tmp_path):
    code, st = _main(monkeypatch, tmp_path, {2: pr("stack")}, {})
    assert code == 0 and st[-1][0] == "success"


def test_main_moved_head_leaves_pending(monkeypatch, tmp_path):
    code, st = _main(monkeypatch, tmp_path, {1: pr("main", B)}, {})
    assert code == 0 and st == [("pending", "Guard running"), ("risk", "high")]


def test_same_commit_means_nothing_changed():
    assert guard_cli.changed_between(A, A, 7) == ()


def test_unknown_commit_means_unknown():
    assert guard_cli.changed_between(None, A, 7) is None


def test_added_lines_reads_patches_and_flags_missing_ones():
    files: list[dict[str, object]] = [
        {"filename": "a.py", "patch": "@@ -1 +1,2 @@\n-x\n+y\n+z", "additions": 2},
        {"filename": "img.png", "additions": 0, "status": "added"},
    ]
    assert guard_cli.added_lines(files) == ("y", "z", guard_cli.UNREADABLE)


def test_ready_issue_reads_issue_line(monkeypatch):
    issues = [{"title": "M1 Risk label by rule"}, {"title": "P4 Select", "pull_request": {}}]
    monkeypatch.setattr(guard_cli, "pages", lambda path, **k: issues)
    assert guard_cli.ready_issue({"body": "Does a thing.\n\nIssue: M1\n"})
    assert not guard_cli.ready_issue({"body": "Issue: P4"})
    assert not guard_cli.ready_issue({"body": "Issue: M2"})
    assert not guard_cli.ready_issue({"body": "Closes #46"})


def test_ready_issue_error_means_not_ready(monkeypatch):
    def boom(path: str, **k: object) -> list[dict[str, object]]:
        raise OSError("down")

    monkeypatch.setattr(guard_cli, "pages", boom)
    assert not guard_cli.ready_issue({"body": "Issue: M1"})


def test_weakened_tests_flags_deletions_and_lost_asserts():
    files: list[dict[str, object]] = [
        {"filename": "pipeline/tests/test_a.py", "status": "removed"},
        {"filename": "pipeline/tests/test_b.py", "status": "modified", "patch": "-    assert x == 1\n+    pass"},
        {"filename": "pipeline/tests/test_c.py", "status": "added", "patch": "+    assert y"},
        {"filename": "pipeline/x.py", "status": "modified", "patch": "-assert z"},
    ]
    assert guard_cli.weakened_tests(files) == [
        "removes a test file: pipeline/tests/test_a.py",
        "removes an assertion: pipeline/tests/test_b.py",
    ]


def test_launched_defaults_to_true_when_missing(tmp_path):
    assert guard_cli.launched(str(tmp_path / "none.yaml"))
    f = tmp_path / "launch.yaml"
    f.write_text("launched: false\n")
    assert not guard_cli.launched(str(f))
    f.write_text("launched: true\n")
    assert guard_cli.launched(str(f))


def test_rate_pr_low_only_for_plain_code_with_ready_issue(monkeypatch, tmp_path):
    f = tmp_path / "launch.yaml"
    f.write_text("launched: false\n")
    monkeypatch.setattr(guard_cli, "LAUNCH_FILE", str(f))
    monkeypatch.setattr(guard_cli, "launched", lambda path=str(f): False)
    monkeypatch.setattr(guard_cli, "ready_issue", lambda pr: True)
    monkeypatch.setattr(guard_cli, "file_list", lambda n, e: [{"filename": "pipeline/x.py", "patch": "+a = 1"}])
    assert guard_cli.rate_pr(1, {}) == ("low", [])
    monkeypatch.setattr(guard_cli, "file_list", lambda n, e: [{"filename": "ops/risk.py", "patch": "+return 'low'"}])
    level, why = guard_cli.rate_pr(1, {})
    assert level == "high" and "high-risk path: ops/risk.py" in why


def test_new_content_patterns_rate_high():
    from ops import risk

    for line in ['key = "AKIAABCDEFGHIJKLMNOP"', "-----BEGIN RSA PRIVATE KEY-----", 'xdescribe("x", () => {})',
                 "pytest.importorskip('x')", "url = 'wss://feed.example.lk/x'", "host = '10.0.0.1'",
                 "fetch('//cdn.example.news/a')"]:
        c = risk.Change(("pipeline/x.py",), (line,), ready_issue=True)
        assert risk.rate(c) == "high", line
    for p in ("pipeline/pyproject.toml", "app/src/vite.config.ts", "pipeline/.env.local"):
        assert risk.rate(risk.Change((p,), (), ready_issue=True)) == "high", p
    assert risk.rate(risk.Change(("pipeline/tests/test_new.py",), ("assert 1",), ready_issue=True)) == "low"
