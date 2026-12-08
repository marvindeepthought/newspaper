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

from ops import risk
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


def file_list(number: int, expected: int) -> list[dict[str, object]]:
    if expected >= MAX_FILES:
        raise GuardError(f"the pull request changes {expected} files; the guard can read at most {MAX_FILES - 1}")
    files = pages(f"pulls/{number}/files")
    if len(files) < expected:
        raise GuardError(f"read {len(files)} of {expected} changed files")
    return files


def paths_of(files: list[dict[str, object]]) -> tuple[str, ...]:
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


def _repo_name(obj: object) -> str:
    return str(obj.get("full_name", "")) if isinstance(obj, dict) else ""


def run_is_for(run: dict[str, object], number: int, pr: dict[str, object]) -> bool:
    """Whether a trigger run belongs to this PR. Runs listed through the API often have an empty
    pull_requests list (seen live on 8 Dec), so the PR's head branch and repo are matched too."""
    prs = run.get("pull_requests")
    if isinstance(prs, list) and any(isinstance(p, dict) and p.get("number") == number for p in prs):
        return True
    head = pr.get("head")
    if not isinstance(head, dict) or not head.get("ref"):
        return False
    mine, theirs = _repo_name(head.get("repo")), _repo_name(run.get("head_repository"))
    return bool(mine) and mine == theirs and run.get("head_branch") == head.get("ref")


def labelled_sha(
    number: int, when: datetime | None, runs: list[dict[str, object]], pr: dict[str, object] | None = None
) -> str | None:
    """The head the label was given on: the trigger run for this PR created nearest to `when`."""
    if when is None:
        return None
    best: tuple[datetime, str] | None = None
    for run in runs:
        if not run_is_for(run, number, pr or {}):
            continue
        created = _time(run.get("created_at"))
        sha = str(run.get("head_sha", ""))
        if not SHA.fullmatch(sha) or not (when - timedelta(seconds=5) <= created <= when + LABEL_WINDOW):
            continue
        if best is None or abs(created - when) < abs(best[0] - when):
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


def base_ref(pr: dict[str, object]) -> str:
    base = pr.get("base")
    return str(base.get("ref")) if isinstance(base, dict) else ""


def head_sha(pr: dict[str, object]) -> str:
    head = pr.get("head")
    return str(head.get("sha")) if isinstance(head, dict) else ""


def find_prs(run: dict[str, object]) -> list[int]:
    """Open PRs into main whose head is the run's commit (a status is per commit, so judge them all)."""
    numbers: set[int] = set()
    prs = run.get("pull_requests")
    if isinstance(prs, list):
        numbers.update(int(p["number"]) for p in prs if isinstance(p, dict) and isinstance(p.get("number"), int))
    # Fork PRs leave pull_requests empty, and other PRs may share the head commit. The lookup also lists
    # PRs that merely contain the commit (a stacked PR), so keep only those whose head it is.
    found = api(f"commits/{run.get('head_sha')}/pulls")
    if isinstance(found, list):
        for p in found:
            if (
                isinstance(p, dict)
                and p.get("state") == "open"
                and isinstance(p.get("number"), int)
                and head_sha(p) == run.get("head_sha")
            ):
                numbers.add(int(p["number"]))
    return sorted(numbers)


ISSUE_LINE = re.compile(r"^\s*Issue:\s*([A-Za-z]\d+[a-z]?)\s*$", re.M)
ASSERTION = re.compile(r"\bassert\b|\bexpect\(|\.toBe|\.toEqual|pytest\.raises")
LAUNCH_FILE = "config/launch.yaml"
UNREADABLE = "(a file's diff could not be read)"


def added_lines(files: list[dict[str, object]]) -> tuple[str, ...]:
    """Lines the PR adds, from the API's patches. A file with no patch (binary or too big) adds a marker
    that risk.py can't classify, so it rates high."""
    out: list[str] = []
    for f in files:
        patch = f.get("patch")
        if not isinstance(patch, str):
            if int(str(f.get("additions", 0))) > 0 or f.get("status") in ("added", "renamed"):
                out.append(UNREADABLE)
            continue
        out.extend(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
    return tuple(out)


def weakened_tests(files: list[dict[str, object]]) -> list[str]:
    """Test files deleted, or test files losing an assertion. Adding tests stays low risk."""
    out: list[str] = []
    for f in files:
        name = str(f.get("filename", ""))
        old = str(f.get("previous_filename") or name)
        if not (risk.TEST_FILE.search(name) or risk.TEST_FILE.search(old)):
            continue
        if f.get("status") in ("removed", "renamed") and risk.TEST_FILE.search(old):
            if f.get("status") == "removed" or not risk.TEST_FILE.search(name):
                out.append(f"removes a test file: {old}")
                continue
        patch = f.get("patch")
        if not isinstance(patch, str):
            continue
        if any(ASSERTION.search(line) for line in patch.splitlines() if line.startswith("-")):
            out.append(f"removes an assertion: {name}")
    return out


def ready_issue(pr: dict[str, object]) -> bool:
    """True if the PR body's `Issue: <ID>` line names an open issue carrying `ready` (title starts with the ID).
    Any error counts as not ready."""
    m = ISSUE_LINE.search(str(pr.get("body") or ""))
    if not m:
        return False
    want = m.group(1).upper()
    try:
        issues = pages("issues?labels=ready&state=open", limit=5)
    except Exception:
        return False
    return any(
        "pull_request" not in i and str(i.get("title", "")).split(" ", 1)[0].upper() == want for i in issues
    )


def launched(path: str = LAUNCH_FILE) -> bool:
    """main's launch flag. Missing or unreadable means launched, so everything rates high."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        return True
    return re.search(r"^launched:\s*false\s*$", text, re.M) is None


def rate_pr(number: int, pr: dict[str, object]) -> tuple[str, list[str]]:
    files = file_list(number, int(str(pr.get("changed_files", 0))))
    added = added_lines(files)
    change = risk.Change(paths_of(files), added, ready_issue(pr), launched())
    why = risk.reasons(change) + weakened_tests(files)
    if UNREADABLE in added:
        why.append("a file's diff could not be read")
    return ("high" if why else "low"), why


def set_risk(sha: str, level: str, why: list[str]) -> None:
    text = f"{level}: {'; '.join(why)}" if why else level
    body: dict[str, object] = {
        "state": "success",
        "context": "risk",
        "description": text[:140],
        "target_url": run_url(),
    }
    api(f"statuses/{sha}", "POST", body)


def run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{repo()}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"


def set_status(sha: str, state: str, text: str) -> None:
    api(
        f"statuses/{sha}",
        "POST",
        {"state": state, "context": CONTEXT, "description": text[:140], "target_url": run_url()},
    )


def judge(number: int, head: str, pr: dict[str, object]) -> tuple[bool, bool, list[str]]:
    """Return (ok, remove_label, messages) for PR `number` at `head`."""
    labels = {str(label["name"]) for label in pages(f"issues/{number}/labels")}
    labelled = LABEL in labels
    since = None
    if labelled:
        when = label_time(pages(f"issues/{number}/timeline"))
        runs = pages(f"actions/workflows/{TRIGGER_WORKFLOW}/runs?event=pull_request", key="workflow_runs", limit=10)
        since = changed_between(labelled_sha(number, when, runs, pr), head, number)
    decision = decide(
        Event(
            action="workflow_run",
            pr_changed=paths_of(file_list(number, int(str(pr.get("changed_files", 0))))),
            labelled=labelled,
            since_label=since,
            into_main=True,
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
    # Pending first, so no earlier verdict stands while this run decides.
    set_status(head, "pending", "Guard running")
    set_risk(head, "high", ["rating in progress"])
    try:
        prs: list[tuple[int, dict[str, object]]] = []
        for number in find_prs(run):
            pr = api(f"pulls/{number}")
            if isinstance(pr, dict) and pr.get("state") == "open" and base_ref(pr) == MAIN:
                prs.append((number, pr))
        if not prs:
            # Not a PR into main: the status is only for PRs into main.
            set_status(head, "success", "No open pull request into main at this commit")
            print("Guard: no open pull request into main at this commit; nothing to judge.")
            return 0
        if any(head_sha(pr) != head for _, pr in prs):
            # A newer push exists; its own run decides. Leave pending, which blocks a merge of this commit.
            print("Guard: a pull request has moved on; a newer run judges the new head.")
            return 0
        verdicts = [(number, *judge(number, head, pr)) for number, pr in prs]
    except Exception as e:  # fail closed, one line, no secrets
        set_status(head, "error", "Guard could not decide")
        print(f"Guard could not decide: {escape(type(e).__name__)}: {escape(str(e))[:300]}")
        return 1
    ok_all = True
    first = ""
    for number, ok, remove_label, messages in verdicts:
        if remove_label:
            try:
                api(f"issues/{number}/labels/{LABEL}", "DELETE")
            except Exception as e:
                messages.append(f"Could not remove the stale label: {escape(type(e).__name__)}")
                ok = False
        for m in messages:
            print(f"#{number}: {m}")
        if not ok:
            ok_all = False
            first = first or (f"#{number}: {messages[0]}" if messages else f"#{number} failed")
    set_status(head, "success" if ok_all else "failure", first or "Guard passed")
    # M1: the risk rating, from main's copy of ops/risk.py. High if any PR on this commit rates high.
    try:
        rated = [rate_pr(number, pr) for number, pr in prs]
    except Exception as e:
        rated = [("high", [f"could not rate: {escape(type(e).__name__)}"])]
    high = [r for r in rated if r[0] != "low"]
    try:
        set_risk(head, "high" if high else "low", high[0][1] if high else [])
    except Exception as e:
        print(f"Could not post the risk rating: {escape(type(e).__name__)}")
        ok_all = False
    return 0 if ok_all else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GuardError as e:
        print(f"Guard could not decide: {escape(str(e))}")
        sys.exit(1)
