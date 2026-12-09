"""Posts the reviewer's verdict on the PR, pinned to the reviewed commit (issue M5).

🆕 9 Dec: the agents' proxy now refuses every write under statuses/, so the
verdict is a PR comment that starts with a hidden marker,
`<!-- reviewer-verdict sha=<SHA> state=<success|failure|error> -->`. The merger
reads only markers on comments by the repository owner's account (which the
agents post as), for the PR's current head SHA. The older text below says
"status"; read it as this comment.

The reviewer agent (.claude/agents/reviewer.md) ends its run with

    python -m ops.review_status <PR number> <reviewed SHA> <report file>

where the reviewed SHA is `git rev-parse HEAD` in the reviewer's checkout. It
reads the report's verdict, reads the PR's current head SHA from the API and,
only if that head is the reviewed SHA, posts one commit status there. If the
PR has moved on, nothing is posted and it exits 1: the verdict is for code that
is no longer the head, so the new head needs a fresh review. A commit status,
not a check run: the agents' GitHub access is refused every write under
check-runs, and statuses work with the same token.

Agents post as the owner's account, so this status is a convention, not a gate
(docs/known-limits.md).

Exit 0 when the status was posted (whatever the verdict), 1 on a usage error,
a head mismatch or an API error.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Literal

State = Literal["success", "failure", "error"]

CONTEXT = "reviewer"
DEFAULT_REPO = "marvindeepthought/newspaper"
MAX_DESCRIPTION = 140  # GitHub's limit for a status description

_SHA = re.compile(r"[0-9a-f]{40}")
_MARK = "*_`"  # markdown emphasis and code markup
_COLON = r"verdict[*_`]*\s*:[*_`]*\s*"
_APPROVE = re.compile(_COLON + r"approve", re.I)
_CHANGES = re.compile(_COLON + r"changes needed\s*\(\s*(\d+)\s*blocking\s*\)", re.I)
# A section heading: "## Blocking", "**Blocking:**", "- **Blocking:** none", "Non-blocking findings:".
# Without a leading "#" it needs a colon, so a bullet like "- Blocking I/O in x.py" is not a heading.
_HEADING = re.compile(
    r"\s*(?:[-*+]\s+)?(?P<hash>#+\s*)?[*_]*\s*(?P<name>non-?\s?blocking|blocking)(?:\s+findings)?"
    r"[*_]*\s*(?P<colon>:)?[*_]*\s*(?P<rest>.*)",
    re.I,
)
_BULLET = re.compile(r"(?P<indent>\s*)(?:[-*+]|\d+[.)])\s+(?P<text>.*)")
_NONE = re.compile(r"(?:none|nothing|n/?a|no blocking findings?)", re.I)

MISMATCH = "verdict does not match findings"


def _unmark(line: str) -> str:
    """Strips markdown markup and a full stop from the ends of a line, never from inside it."""
    prev = None
    s = line
    while s != prev:
        prev = s
        s = s.strip().strip(_MARK)
        if s.endswith("."):
            s = s[:-1]
    return s


def _heading(line: str) -> tuple[str, str] | None:
    """("blocking" or "non-blocking", text after the heading) if `line` is a section heading."""
    m = _HEADING.fullmatch(line)
    if not m or not (m.group("hash") or m.group("colon")):
        return None
    name = "blocking" if m.group("name").lower() == "blocking" else "non-blocking"
    return name, m.group("rest")


def blocking_items(lines: list[str]) -> int | None:
    """Number of items listed under the report's Blocking section, or None if it has none.

    Counts the outermost bullets until the next heading or the verdict line; a
    lone "none" doesn't count. Text on the heading line itself ("Blocking: none",
    "Blocking: x.py:3 is wrong") counts as one item unless it says none.
    """
    start = None
    for i, ln in enumerate(lines):
        h = _heading(ln)
        if h and h[0] == "blocking":
            start = i
            inline = _unmark(h[1])
            break
    if start is None:
        return None
    items: list[tuple[int, str]] = []
    if inline:
        items.append((-1, inline))
    for ln in lines[start + 1 :]:
        if _heading(ln) or ln.lstrip().startswith("#") or re.match(r"\s*[*_`]*\s*verdict", ln, re.I):
            break
        b = _BULLET.fullmatch(ln)
        if b:
            items.append((len(b.group("indent").expandtabs(4)), _unmark(b.group("text"))))
    if not items:
        return 0
    top = min(indent for indent, _ in items)
    return sum(1 for indent, text in items if indent == top and not _NONE.fullmatch(text))


def status_for(verdict_text: str) -> tuple[State, str]:
    """The commit status for a reviewer report.

    Only the report's last non-empty line counts, as the role file says the
    report ends with it. Markdown markup and a full stop at its ends are
    ignored. Anything else, including "changes needed (0 blocking)", is an
    error, so a malformed report never reads as an approval. If the report has
    a Blocking section, the verdict must agree with it: approve only with no
    items, "changes needed (n blocking)" only with n items.
    """
    lines = [ln for ln in verdict_text.splitlines() if ln.strip()]
    if not lines:
        return "error", "no verdict found"
    last = _unmark(lines[-1])
    listed = blocking_items(lines[:-1])
    if _APPROVE.fullmatch(last):
        if listed:
            return "error", MISMATCH
        return "success", "Reviewer approved: no blocking findings"
    m = _CHANGES.fullmatch(last)
    if m and int(m.group(1)) > 0:
        n = int(m.group(1))
        if listed is not None and listed != n:
            return "error", MISMATCH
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
    if not _SHA.fullmatch(sha):
        raise ValueError(f"unexpected head SHA for PR {number}")
    return sha


class HeadMoved(Exception):
    """The PR's head is no longer the reviewed commit."""


def post(number: int, sha: str, report: str) -> tuple[State, str]:
    """Posts the status for `report` on `sha` if it is still PR `number`'s head; returns (state, description)."""
    state, description = status_for(report)
    head = head_sha(number)
    if head != sha:
        raise HeadMoved(f"PR {number} head is {head}, not the reviewed {sha}; posted nothing, review the new head")
    api("POST", f"issues/{number}/comments", {"body": comment_body(sha, state, description, report)})
    return state, description


MAX_REPORT = 60000  # GitHub caps a comment at 65,536 characters


def comment_body(sha: str, state: str, description: str, report: str) -> str:
    text = report if len(report) <= MAX_REPORT else report[:MAX_REPORT] + "\n\n(report cut at 60,000 characters)"
    return (
        f"<!-- reviewer-verdict sha={sha} state={state} -->\n"
        f"**Reviewer verdict for `{sha[:7]}`: {state}** ({description})\n\n"
        f"<details><summary>Full report</summary>\n\n{text}\n\n</details>"
    )


USAGE = "usage: python -m ops.review_status <PR number> <reviewed SHA> <report file>"


def main(argv: list[str]) -> int:
    if len(argv) != 3 or not argv[0].isdigit() or not _SHA.fullmatch(argv[1].lower()):
        print(USAGE + " (SHA: 40 hex characters, from git rev-parse HEAD)", file=sys.stderr)
        return 1
    number, sha = int(argv[0]), argv[1].lower()
    try:
        with open(argv[2], encoding="utf-8") as f:
            report = f.read()
        state, description = post(number, sha, report)
    except HeadMoved as e:
        print(f"not posted: {e}", file=sys.stderr)
        return 1
    except urllib.error.HTTPError as e:  # before URLError, its base class; never print headers or body
        print(f"not posted: GitHub API returned HTTP {e.code}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"not posted: could not reach GitHub ({type(e.reason).__name__})", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"not posted: gh auth token failed (exit {e.returncode})", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"not posted: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"{CONTEXT}: {state} on {sha} ({description})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
