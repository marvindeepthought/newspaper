"""Posts the reviewer's verdict as a `reviewer` commit status on a PR's head (issue M5).

The reviewer agent (.claude/agents/reviewer.md) ends its run with

    python -m ops.review_status <PR number> <report file>

which reads the report's last line, reads the PR's current head SHA from the
API and posts one commit status there. A commit status, not a check run: the
agents' GitHub access is refused every write under check-runs, and statuses
work with the same token. The status is pinned to the SHA it was read for, so
a later push leaves the new head with no `reviewer` status until the reviewer
runs again.

Agents post as the owner's account, so this status is a convention, not a gate
(docs/known-limits.md).

Exit 0 when the status was posted (whatever the verdict), 1 on a usage or API
error.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from typing import Literal

State = Literal["success", "failure", "error"]

CONTEXT = "reviewer"
DEFAULT_REPO = "marvindeepthought/newspaper"
MAX_DESCRIPTION = 140  # GitHub's limit for a status description

_APPROVE = re.compile(r"verdict:\s*approve", re.I)
_CHANGES = re.compile(r"verdict:\s*changes needed\s*\(\s*(\d+)\s*blocking\s*\)", re.I)


def status_for(verdict_text: str) -> tuple[State, str]:
    """The commit status for a reviewer report.

    Only the report's last non-empty line counts, as the role file says the
    report ends with it. Markdown emphasis and a trailing full stop are
    ignored. Anything else, including "changes needed (0 blocking)", is an
    error, so a malformed report never reads as an approval.
    """
    lines = [ln for ln in verdict_text.splitlines() if ln.strip()]
    if lines:
        last = re.sub(r"[*_`]", "", lines[-1]).strip().rstrip(".").strip()
        if _APPROVE.fullmatch(last):
            return "success", "Reviewer approved: no blocking findings"
        m = _CHANGES.fullmatch(last)
        if m and int(m.group(1)) > 0:
            n = int(m.group(1))
            return "failure", f"Reviewer: changes needed ({n} blocking)"[:MAX_DESCRIPTION]
    return "error", "no verdict found"


def token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok
    return subprocess.run(["gh", "auth", "token"], check=True, capture_output=True, text=True).stdout.strip()


def api(method: str, path: str, body: dict[str, str] | None = None) -> object:
    repo = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token()}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def head_sha(number: int) -> str:
    pr = api("GET", f"pulls/{number}")
    assert isinstance(pr, dict)
    sha = str(pr["head"]["sha"])
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"unexpected head SHA for PR {number}: {sha!r}")
    return sha


def post(number: int, report: str) -> tuple[str, State, str]:
    """Posts the status for `report` on PR `number`'s current head; returns (sha, state, description)."""
    state, description = status_for(report)
    sha = head_sha(number)
    repo = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)
    api(
        "POST",
        f"statuses/{sha}",
        {
            "state": state,
            "context": CONTEXT,
            "description": description,
            "target_url": f"https://github.com/{repo}/pull/{number}",
        },
    )
    return sha, state, description


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[0].isdigit():
        print("usage: python -m ops.review_status <PR number> <report file>", file=sys.stderr)
        return 1
    with open(argv[1], encoding="utf-8") as f:
        report = f.read()
    sha, state, description = post(int(argv[0]), report)
    print(f"{CONTEXT}: {state} on {sha} ({description})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
