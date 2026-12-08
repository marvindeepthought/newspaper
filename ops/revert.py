"""Undo a merged pull request with a revert PR (issue M4, docs/rollback.md).

`python -m ops.revert <PR number>` finds the PR's merge commit, makes a branch
`claude/revert-pr-<N>` from main with that commit reverted, pushes it and
opens a pull request. Nothing is force-pushed and history is never rewritten;
the revert PR goes through the same checks and merge rules as any other.
"""
from __future__ import annotations

import json
import subprocess
import sys


def git(*args: str, cwd: str = ".") -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def revert_commit(merge_sha: str, branch: str, base: str = "origin/main", cwd: str = ".") -> str:
    """Create `branch` from `base` with `merge_sha` reverted; return the new commit SHA.

    A merge commit (two parents) is reverted against its first parent; a squash
    or rebase commit (one parent) is reverted directly.
    """
    parents = git("rev-list", "--parents", "-n", "1", merge_sha, cwd=cwd).split()[1:]
    git("checkout", "-q", "-B", branch, base, cwd=cwd)
    args = ["revert", "--no-edit"]
    if len(parents) > 1:
        args += ["-m", "1"]
    git(*args, merge_sha, cwd=cwd)
    return git("rev-parse", "HEAD", cwd=cwd)


def gh(*args: str, body: str | None = None) -> str:
    return subprocess.run(["gh", "api", *args], input=body, check=True, capture_output=True, text=True).stdout


def main(argv: list[str]) -> int:
    number = int(argv[1])
    repo = json.loads(gh("repos/{owner}/{repo}"))["full_name"]
    pr = json.loads(gh(f"repos/{repo}/pulls/{number}"))
    if not pr.get("merged"):
        print(f"PR {number} is not merged; nothing to revert.")
        return 1
    branch = f"claude/revert-pr-{number}"
    git("fetch", "-q", "origin", "main")
    revert_commit(pr["merge_commit_sha"], branch)
    git("push", "-q", "-u", "origin", branch)
    payload = json.dumps(
        {
            "title": f"Revert PR {number}: {pr['title']}",
            "head": branch,
            "base": "main",
            "body": f"Reverts PR {number} (merge commit {pr['merge_commit_sha']}). See docs/rollback.md.",
        }
    )
    out = json.loads(gh(f"repos/{repo}/pulls", "--input", "-", body=payload))
    print(out["html_url"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
