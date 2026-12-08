"""M4: a revert leaves main's tree exactly as it was before the merge."""
from __future__ import annotations

import subprocess
from pathlib import Path

from ops.revert import revert_commit


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(remote))
    sh(tmp_path, "git", "clone", "-q", str(remote), str(work))
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        sh(work, "git", "config", k, v)
    (work / "docs.md").write_text("one\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-q", "-m", "base")
    sh(work, "git", "push", "-q", "origin", "main")
    return work


def test_reverting_a_merge_commit_restores_the_tree(tmp_path: Path) -> None:
    work = make_repo(tmp_path)
    before = sh(work, "git", "rev-parse", "HEAD^{tree}")
    sh(work, "git", "checkout", "-q", "-b", "feature")
    (work / "docs.md").write_text("one\ntwo\n")
    (work / "new.md").write_text("x\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-q", "-m", "harmless change")
    sh(work, "git", "checkout", "-q", "main")
    sh(work, "git", "merge", "-q", "--no-ff", "-m", "Merge PR", "feature")
    sh(work, "git", "push", "-q", "origin", "main")
    merge = sh(work, "git", "rev-parse", "HEAD")
    sh(work, "git", "fetch", "-q", "origin")
    revert_commit(merge, "claude/revert-pr-1", cwd=str(work))
    assert sh(work, "git", "rev-parse", "HEAD^{tree}") == before
    assert sh(work, "git", "diff", before, "HEAD") == ""


def test_reverting_a_squash_commit_restores_the_tree(tmp_path: Path) -> None:
    work = make_repo(tmp_path)
    before = sh(work, "git", "rev-parse", "HEAD^{tree}")
    (work / "docs.md").write_text("changed\n")
    sh(work, "git", "commit", "-q", "-am", "squashed PR")
    sh(work, "git", "push", "-q", "origin", "main")
    squash = sh(work, "git", "rev-parse", "HEAD")
    sh(work, "git", "fetch", "-q", "origin")
    revert_commit(squash, "claude/revert-pr-2", cwd=str(work))
    assert sh(work, "git", "rev-parse", "HEAD^{tree}") == before


def test_history_is_kept(tmp_path: Path) -> None:
    work = make_repo(tmp_path)
    (work / "docs.md").write_text("changed\n")
    sh(work, "git", "commit", "-q", "-am", "squashed PR")
    sh(work, "git", "push", "-q", "origin", "main")
    squash = sh(work, "git", "rev-parse", "HEAD")
    sh(work, "git", "fetch", "-q", "origin")
    revert_commit(squash, "claude/revert-pr-3", cwd=str(work))
    log = sh(work, "git", "log", "--format=%H")
    assert squash in log
