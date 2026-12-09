"""Glue for the merge enforcer (issue M2). Runs only from main (merger.yml).

`python -m ops.merge_cli decide` judges every open PR into main with main's own
guard and risk code and writes the PRs to merge (number and checked head SHA)
to GITHUB_OUTPUT as `merge=<json>`. It prints every reason a PR is held, so a
disabled enforcer still works as a dry run.

`python -m ops.merge_cli merge '<json>'` merges each one with MERGER_TOKEN (the
merger app's token), pinned to the checked SHA, after checking the head again.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

from ops import guard_cli
from ops.guard import escape
from ops.merge import PRState, decide, merge_body

EXPECTED_FILE = "ops/expected-checks.txt"
SWITCH_FILE = "config/automerge.yaml"


def expected(path: str = EXPECTED_FILE) -> tuple[str, ...]:
    try:
        with open(path) as f:
            lines = [line.strip() for line in f]
    except OSError:
        return ()
    return tuple(line for line in lines if line and not line.startswith("#"))


def enabled(path: str = SWITCH_FILE) -> bool:
    """Off unless main's file says exactly `enabled: true`."""
    try:
        with open(path) as f:
            return re.search(r"^enabled:\s*true\s*$", f.read(), re.M) is not None
    except OSError:
        return False


def latest_conclusions(runs: list[dict[str, object]]) -> dict[str, str]:
    """Workflow name -> conclusion of its newest pull_request run ('' while running)."""
    newest: dict[str, tuple[str, str]] = {}
    for run in runs:
        if run.get("event") != "pull_request":
            continue
        name, created = str(run.get("name", "")), str(run.get("created_at", ""))
        if name not in newest or created > newest[name][0]:
            newest[name] = (created, str(run.get("conclusion") or ""))
    return {name: c for name, (_, c) in newest.items()}


VERDICT = re.compile(r"\A<!-- reviewer-verdict sha=([0-9a-f]{40}) state=(success|failure|error) -->")


def reviewer_state(comments: object, head: str, owner: str) -> str | None:
    """The newest reviewer verdict for `head`, from comments by the repo owner's account (which agents
    post as; strangers can comment on a public repo, so other authors never count)."""
    found: tuple[str, str] | None = None
    if not isinstance(comments, list):
        return None
    for c in comments:
        if not isinstance(c, dict):
            continue
        user = c.get("user")
        if not isinstance(user, dict) or str(user.get("login", "")).lower() != owner.lower():
            continue
        if c.get("updated_at") not in (None, c.get("created_at")):
            continue  # an edited verdict never counts; post a new one
        m = VERDICT.match(str(c.get("body") or ""))
        if m and m.group(1) == head:
            created = str(c.get("created_at", ""))
            if found is None or created >= found[0]:
                found = (created, m.group(2))
    return found[1] if found else None


def gather(number: int, pr: dict[str, object]) -> PRState:
    head = guard_cli.head_sha(pr)
    ok, _, _ = guard_cli.judge(number, head, pr)
    level, _ = guard_cli.rate_pr(number, pr)
    runs = guard_cli.pages(f"actions/runs?head_sha={head}&event=pull_request", key="workflow_runs", limit=3)
    compare = guard_cli.api(f"compare/main...{head}")
    behind = int(str(compare.get("behind_by", 1))) if isinstance(compare, dict) else 1
    mergeable = pr.get("mergeable")
    again = guard_cli.api(f"pulls/{number}")  # a push during the reads above must hold the PR
    return PRState(
        number=number,
        head_sha=guard_cli.head_sha(again) if isinstance(again, dict) else "",
        checked_sha=head,
        risk=level,
        guard_ok=ok,
        checks=latest_conclusions(runs),
        expected=expected(),
        behind_by=behind,
        mergeable=mergeable if isinstance(mergeable, bool) else None,
        reviewer=reviewer_state(
            guard_cli.pages(f"issues/{number}/comments", limit=10), head, guard_cli.repo().split("/")[0]
        ),
        draft=bool(pr.get("draft")),
        base=guard_cli.base_ref(pr),
        enabled=enabled(),
    )


def decide_all() -> list[dict[str, object]]:
    picks: list[dict[str, object]] = []
    for item in guard_cli.pages("pulls?state=open&base=main", limit=3):
        number = int(str(item["number"]))
        try:
            pr = guard_cli.api(f"pulls/{number}")  # the single-PR read carries `mergeable`
            assert isinstance(pr, dict)
            state = gather(number, pr)
        except Exception as e:  # one bad PR never stops the others; it just isn't merged
            print(f"#{number}: held: could not read its state ({escape(type(e).__name__)})")
            continue
        verdict = decide(state)
        if verdict.merge:
            print(f"#{number}: merge at {state.checked_sha}")
            picks.append({"number": number, **merge_body(state)})
        else:
            print(f"#{number}: held: " + "; ".join(escape(r) for r in verdict.reasons))
    return picks


def merge_all(picks: list[dict[str, object]]) -> int:
    token = os.environ["MERGER_TOKEN"]
    failed = 0
    for p in picks:
        number, sha = int(str(p["number"])), str(p["sha"])
        pr = guard_cli.api(f"pulls/{number}")
        if not isinstance(pr, dict) or pr.get("state") != "open" or guard_cli.head_sha(pr) != sha:
            print(f"#{number}: skipped, its head moved or it closed since the check")
            continue
        req = urllib.request.Request(
            f"https://api.github.com/repos/{guard_cli.repo()}/pulls/{number}/merge",
            method="PUT",
            data=json.dumps({"sha": sha, "merge_method": str(p.get("merge_method", "squash"))}).encode(),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30):
                print(f"#{number}: merged at {sha}")
        except Exception as e:  # GitHub refuses if the head moved (sha pin) or a rule blocks it
            print(f"#{number}: merge refused ({escape(type(e).__name__)}: {escape(str(e))[:200]})")
            failed += 1
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["decide"]:
        picks = decide_all()
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a") as f:
                f.write(f"merge={json.dumps(picks)}\n")
        return 0
    if argv[:1] == ["merge"] and len(argv) == 2:
        data = json.loads(argv[1])
        return merge_all(data if isinstance(data, list) else [])
    print("usage: python -m ops.merge_cli decide | merge '<json>'")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
