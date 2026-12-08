"""Runs the owner-label guard for one pull request event (issue H3).

Called by .github/workflows/guard.yml with main's copy of this repo checked
out. It never checks out or runs the pull request's code: it reads the PR's
file list from the API and, for a push, diffs two commit trees with git.

Exit 0 to pass, 1 to fail. When the label must go, it writes
`remove_label=true` to $GITHUB_OUTPUT before any other check runs, so a later
crash can't leave a stale label.

Which commit the label covers: every run of this workflow is named (run-name)
`guard <PR> <action> <label> <head sha>` by GitHub from the event itself, and
only main's copy of guard.yml can produce pull_request_target runs. So the
newest such run with action `labeled` and label `approved-by-owner` names the
commit the owner labelled. A pull request can't fake one.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request

from ops.guard import LABEL, Event, decide, escape

LIVE_KEY = re.compile(
    r"ANTHROPIC_API_KEY([^_]|$)|toJSON\(\s*secrets\s*\)|secrets\s*\[|secrets:\s*inherit", re.M
)
MAY_NAME_LIVE_KEY = {"daily.yml", "secrets-check.yml"}
MAX_FILES = 3000  # the pull request files API stops here
GUARD_WORKFLOW = "guard.yml"
MAIN = "main"


def api(path: str) -> object:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


class GuardError(Exception):
    pass


def pr_files(number: int, expected: int) -> tuple[str, ...]:
    if expected >= MAX_FILES:
        raise GuardError(f"the pull request changes {expected} files; the guard can read at most {MAX_FILES - 1}")
    paths: list[str] = []
    seen = 0
    page = 1
    while True:
        batch = api(f"pulls/{number}/files?per_page=100&page={page}")
        assert isinstance(batch, list)
        seen += len(batch)
        for f in batch:
            paths.append(f["filename"])
            if f.get("previous_filename"):
                paths.append(f["previous_filename"])
        if len(batch) < 100:
            break
        page += 1
    if seen < expected:
        raise GuardError(f"read {seen} of {expected} changed files")
    return tuple(paths)


def live_labels(number: int) -> set[str]:
    out: set[str] = set()
    page = 1
    while True:
        batch = api(f"issues/{number}/labels?per_page=100&page={page}")
        assert isinstance(batch, list)
        out |= {label["name"] for label in batch}
        if len(batch) < 100:
            return out
        page += 1


def labelled_sha(number: int) -> str | None:
    """The head SHA the owner's label was given on, from this workflow's own runs."""
    page = 1
    while page <= 10:
        data = api(
            f"actions/workflows/{GUARD_WORKFLOW}/runs?event=pull_request_target&per_page=100&page={page}"
        )
        assert isinstance(data, dict)
        runs = data.get("workflow_runs", [])
        for run in runs:  # newest first
            # Only runs for this PR while it targeted main count. A pull request
            # into another branch runs that branch's guard.yml, which could fake
            # a title (docs/known-limits.md).
            if not into_main(run, number):
                continue
            parts = (run.get("display_title") or "").split()
            if (
                len(parts) == 5
                and parts[0] == "guard"
                and parts[1] == str(number)
                and parts[2] == "labeled"
                and parts[3] == LABEL
                and re.fullmatch(r"[0-9a-f]{40}", parts[4])
            ):
                return parts[4]
        if len(runs) < 100:
            return None
        page += 1
    return None


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, errors="replace"
    ).stdout


def into_main(run: dict[str, object], number: int) -> bool:
    """Whether a workflow run belongs to pull request `number` with base branch main.

    For pull_request_target runs, GitHub sets head_branch and head_sha to the
    pull request's head, so the base is read from the run's pull_requests list.
    """
    prs = run.get("pull_requests")
    if not isinstance(prs, list):
        return False
    for pr in prs:
        if isinstance(pr, dict) and pr.get("number") == number:
            base = pr.get("base")
            if isinstance(base, dict) and base.get("ref") == MAIN:
                return True
    return False


def fetch(sha: str, number: int) -> bool:
    for ref in (sha, f"refs/pull/{number}/head"):
        try:
            git("fetch", "--quiet", "--no-tags", "--depth=1", "origin", ref)
        except subprocess.CalledProcessError:
            continue
        try:
            git("cat-file", "-e", f"{sha}^{{commit}}")
            return True
        except subprocess.CalledProcessError:
            continue
    return False


def changed_between(old: str | None, new: str, number: int) -> tuple[str, ...] | None:
    if not old:
        return None
    if old == new:
        return ()
    if not (fetch(old, number) and fetch(new, number)):
        return None
    out = git("diff", "--no-renames", "--name-only", "-z", old, new)
    return tuple(p for p in out.split("\0") if p)


def live_key_offenders(head: str, number: int) -> list[str]:
    if not fetch(head, number):
        return ["(could not read the pull request's workflows)"]
    try:
        listing = git("ls-tree", "-z", f"{head}:.github/workflows")
    except subprocess.CalledProcessError:
        return []  # no workflows folder in this pull request
    bad = []
    for entry in filter(None, listing.split("\0")):
        meta, name = entry.split("\t", 1)
        if meta.split()[1] != "blob":
            bad.append(name)  # a submodule or folder where a workflow should be
            continue
        if name in MAY_NAME_LIVE_KEY or not name.endswith((".yml", ".yaml")):
            continue
        if LIVE_KEY.search(git("show", f"{head}:.github/workflows/{name}")):
            bad.append(name)
    return bad


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"]) as f:
        ev = json.load(f)
    pr = ev["pull_request"]
    number = int(pr["number"])
    head = pr["head"]["sha"]
    labelled = LABEL in live_labels(number)
    since = changed_between(labelled_sha(number), head, number) if labelled else None
    decision = decide(
        Event(
            action=ev.get("action", ""),
            pr_changed=pr_files(number, int(pr.get("changed_files", 0))),
            labelled=labelled,
            since_label=since,
            into_main=pr["base"]["ref"] == ev["repository"]["default_branch"],
        )
    )
    if decision.remove_label and "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write("remove_label=true\n")
    for m in decision.messages:
        print(m)
    ok = decision.ok
    for name in live_key_offenders(head, number):
        print(f"Only daily.yml may name the live key or pass all secrets, but this workflow does: {escape(name)}")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GuardError as e:
        print(f"Guard could not decide: {escape(str(e))}")
        sys.exit(1)
