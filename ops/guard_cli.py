"""Runs the owner-label guard for one pull request event (issue H3).

Called by .github/workflows/guard.yml with main's copy of this repo checked
out. It never checks out or runs the pull request's code: it reads the PR's
file list from the API and, for a push, diffs two commit trees with git.

Exit 0 to pass, 1 to fail. When the label must go, it prints
`remove_label=true` to $GITHUB_OUTPUT for the workflow to act on.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request

from ops.guard import LABEL, Event, decide, escape

LIVE_KEY = re.compile(r"ANTHROPIC_API_KEY([^_]|$)", re.M)
MAY_NAME_LIVE_KEY = {"daily.yml", "secrets-check.yml", "guard.yml"}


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


def pr_files(number: int) -> tuple[str, ...]:
    paths: list[str] = []
    page = 1
    while True:
        batch = api(f"pulls/{number}/files?per_page=100&page={page}")
        assert isinstance(batch, list)
        for f in batch:
            paths.append(f["filename"])
            if f.get("previous_filename"):
                paths.append(f["previous_filename"])
        if len(batch) < 100:
            return tuple(paths)
        page += 1


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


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


def push_changed(before: str, after: str, number: int) -> tuple[str, ...] | None:
    if not (fetch(before, number) and fetch(after, number)):
        return None
    out = git("diff", "--no-renames", "--name-only", "-z", before, after)
    return tuple(p for p in out.split("\0") if p)


def live_key_offenders(head: str, number: int) -> list[str]:
    if not fetch(head, number):
        return ["(could not read the pull request's workflows)"]
    names = git("ls-tree", "--name-only", "-z", f"{head}:.github/workflows").split("\0")
    bad = []
    for name in filter(None, names):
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
    labels = {label["name"] for label in pr.get("labels", [])}
    action = ev.get("action", "")
    pushed = None
    if action == "synchronize":
        pushed = push_changed(ev.get("before", ""), ev.get("after", ""), number)
    decision = decide(
        Event(action=action, pr_changed=pr_files(number), labelled=LABEL in labels, push_changed=pushed)
    )
    for m in decision.messages:
        print(m)
    ok = decision.ok
    bad = live_key_offenders(pr["head"]["sha"], number)
    for name in bad:
        print(f"Only daily.yml may name ANTHROPIC_API_KEY, but this workflow does: {escape(name)}")
        ok = False
    if decision.remove_label and "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write("remove_label=true\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
