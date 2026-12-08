"""Runs the owner-label guard for one pull request (issues H3, guard rebuild).

Two workflows: `guard-trigger.yml` runs on every pull request event and does
nothing; when it completes, `guard.yml` runs on `workflow_run`, which always
uses main's copy of the workflow and of this script. It never checks out or
runs the pull request's code: it reads the PR from the API and diffs commit
trees with git. It reports a commit status `guard` on the PR's head commit.

Which commit the owner's label covers: the PR timeline gives the time of the
latest `labeled approved-by-owner` event (set by GitHub). The label event also
triggers `guard-trigger.yml`; that run's head_sha (set by GitHub) is the head
the label was given on. A PR can't fake either value.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta

from ops.guard import LABEL, Event, decide, escape

LIVE_KEY = re.compile(
    r"ANTHROPIC_API_KEY([^_]|$)|toJSON\(\s*secrets\s*\)|secrets\s*\[|secrets:\s*inherit", re.M
)
MAY_NAME_LIVE_KEY = {"daily.yml", "secrets-check.yml"}
MAX_FILES = 3000  # the pull request files API stops here
TRIGGER_WORKFLOW = "guard-trigger.yml"
MAIN = "main"
CONTEXT = "guard"
LABEL_WINDOW = timedelta(minutes=5)
SHA = re.compile(r"[0-9a-f]{40}")


class GuardError(Exception):
    pass


def repo() -> str:
    return os.environ["GITHUB_REPOSITORY"]


def api(path: str, method: str = "GET", body: dict[str, object] | None = None) -> object:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo()}/{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def pages(path: str, key: str | None = None, limit: int = 30) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, limit + 1):
        data = api(f"{path}{sep}per_page=100&page={page}")
        batch = data.get(key, []) if key and isinstance(data, dict) else data
        assert isinstance(batch, list)
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def pr_files(number: int, expected: int) -> tuple[str, ...]:
    if expected >= MAX_FILES:
        raise GuardError(f"the pull request changes {expected} files; the guard can read at most {MAX_FILES - 1}")
    files = pages(f"pulls/{number}/files")
    if len(files) < expected:
        raise GuardError(f"read {len(files)} of {expected} changed files")
    paths: list[str] = []
    for f in files:
        paths.append(str(f["filename"]))
        if f.get("previous_filename"):
            paths.append(str(f["previous_filename"]))
    return tuple(paths)


def _time(value: object) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def label_time(timeline: list[dict[str, object]]) -> datetime | None:
    """Time of the latest `labeled approved-by-owner` event, from the PR timeline."""
    times = []
    for e in timeline:
        label = e.get("label")
        if e.get("event") == "labeled" and isinstance(label, dict) and label.get("name") == LABEL:
            times.append(_time(e["created_at"]))
    return max(times) if times else None


def labelled_sha(number: int, when: datetime | None, runs: list[dict[str, object]]) -> str | None:
    """The head the label was given on: the first trigger run for this PR at or after `when`."""
    if when is None:
        return None
    best: tuple[datetime, str] | None = None
    for run in runs:
        prs = run.get("pull_requests")
        if not isinstance(prs, list) or not any(isinstance(p, dict) and p.get("number") == number for p in prs):
            continue
        created = _time(run.get("created_at"))
        sha = str(run.get("head_sha", ""))
        if not SHA.fullmatch(sha) or not (when - timedelta(seconds=5) <= created <= when + LABEL_WINDOW):
            continue
        if best is None or created < best[0]:
            best = (created, sha)
    return best[1] if best else None


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, errors="replace"
    ).stdout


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
        return []
    bad = []
    for entry in filter(None, listing.split("\0")):
        meta, name = entry.split("\t", 1)
        if meta.split()[1] != "blob":
            bad.append(name)
            continue
        if name in MAY_NAME_LIVE_KEY or not name.endswith((".yml", ".yaml")):
            continue
        if LIVE_KEY.search(git("show", f"{head}:.github/workflows/{name}")):
            bad.append(name)
    return bad


def find_pr(run: dict[str, object]) -> int | None:
    prs = run.get("pull_requests")
    if isinstance(prs, list):
        for p in prs:
            if isinstance(p, dict) and isinstance(p.get("number"), int):
                return int(p["number"])
    # Fork PRs leave pull_requests empty; ask which open PR has this head.
    found = api(f"commits/{run.get('head_sha')}/pulls")
    if isinstance(found, list):
        for p in found:
            if isinstance(p, dict) and p.get("state") == "open" and isinstance(p.get("number"), int):
                return int(p["number"])
    return None


def set_status(sha: str, state: str, text: str) -> None:
    api(f"statuses/{sha}", "POST", {"state": state, "context": CONTEXT, "description": text[:140]})


def judge(number: int, head: str) -> tuple[bool, bool, list[str]]:
    """Return (ok, remove_label, messages) for PR `number` at `head`."""
    pr = api(f"pulls/{number}")
    assert isinstance(pr, dict)
    labels = {str(label["name"]) for label in pages(f"issues/{number}/labels")}
    labelled = LABEL in labels
    since = None
    if labelled:
        when = label_time(pages(f"issues/{number}/timeline"))
        runs = pages(f"actions/workflows/{TRIGGER_WORKFLOW}/runs?event=pull_request", key="workflow_runs", limit=10)
        since = changed_between(labelled_sha(number, when, runs), head, number)
    decision = decide(
        Event(
            action="workflow_run",
            pr_changed=pr_files(number, int(pr.get("changed_files", 0))),
            labelled=labelled,
            since_label=since,
            into_main=pr["base"]["ref"] == MAIN,
        )
    )
    messages = list(decision.messages)
    ok = decision.ok
    for name in live_key_offenders(head, number):
        messages.append(
            f"Only daily.yml may name the live key or pass all secrets, but this workflow does: {escape(name)}"
        )
        ok = False
    return ok, decision.remove_label, messages


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"]) as f:
        ev = json.load(f)
    run = ev["workflow_run"]
    head = str(run["head_sha"])
    if not SHA.fullmatch(head):
        print("Guard: the triggering run has no valid head commit.")
        return 1
    number = find_pr(run)
    if number is None:
        print("Guard: no open pull request for this commit; nothing to judge.")
        return 0
    pr = api(f"pulls/{number}")
    assert isinstance(pr, dict)
    if pr["head"]["sha"] != head:
        print("Guard: the pull request has moved on; a newer run judges the new head.")
        return 0
    set_status(head, "pending", "Guard running")
    try:
        ok, remove_label, messages = judge(number, head)
    except Exception as e:  # fail closed, one line, no secrets
        set_status(head, "error", "Guard could not decide")
        print(f"Guard could not decide: {escape(type(e).__name__)}: {escape(str(e))[:300]}")
        return 1
    if remove_label:
        try:
            api(f"issues/{number}/labels/{LABEL}", "DELETE")
        except Exception as e:
            messages.append(f"Could not remove the stale label: {escape(type(e).__name__)}")
            ok = False
    for m in messages:
        print(m)
    set_status(head, "success" if ok else "failure", messages[0] if messages else "Guard")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GuardError as e:
        print(f"Guard could not decide: {escape(str(e))}")
        sys.exit(1)
