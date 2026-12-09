"""Merge enforcer rules (issue M2). Pure: no network, no git.

`decide(state)` says whether one pull request may be merged by the merger app,
and why not. The workflow (`.github/workflows/merger.yml`, main's copy only)
gathers the state with main's own guard and risk code, so a pull request can't
influence the verdict, and merges with `merge_body(state)`, which pins the
head SHA that was checked.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class PRState:
    """Everything the enforcer knows about one pull request.

    head_sha: the PR head, read again just before deciding.
    checked_sha: the head every other field was read on.
    risk: main's risk rule at checked_sha, "low" or "high" (anything else counts as high).
    guard_ok: main's guard verdict at checked_sha.
    checks: workflow name -> conclusion of its latest pull_request run on checked_sha.
    expected: workflow names listed in main's ops/expected-checks.txt.
    behind_by: commits on main that the head lacks.
    mergeable: GitHub's mergeable flag; None while GitHub is still computing it.
    reviewer: the newest unedited reviewer-verdict comment for checked_sha (success/failure/error), or None.
    draft: the PR is a draft.
    base: the PR's base branch.
    enabled: main's config/automerge.yaml says auto-merge is on.
    """

    number: int
    head_sha: str
    checked_sha: str
    risk: str
    guard_ok: bool
    checks: Mapping[str, str] = field(default_factory=dict)
    expected: tuple[str, ...] = ()
    behind_by: int = 0
    mergeable: bool | None = None
    reviewer: str | None = None
    draft: bool = False
    base: str = "main"
    enabled: bool = False


@dataclass(frozen=True)
class Verdict:
    merge: bool
    reasons: tuple[str, ...]  # every reason not to merge; empty when merge is True


def decide(state: PRState) -> Verdict:
    why: list[str] = []
    if not state.enabled:
        why.append("auto-merge is off (config/automerge.yaml)")
    if state.base != "main":
        why.append(f"base is {state.base}, not main")
    if state.draft:
        why.append("draft")
    if state.risk != "low":
        why.append(f"risk is {state.risk or 'unknown'}, not low")
    if not state.guard_ok:
        why.append("guard fails")
    if not state.expected:
        why.append("no expected checks listed (ops/expected-checks.txt)")
    for name in state.expected:
        got = state.checks.get(name)
        if got != "success":
            why.append(f"check {name} is {got or 'missing'}")
    if state.behind_by != 0:
        why.append(f"{state.behind_by} commits behind main")
    if state.mergeable is not True:
        why.append("not mergeable" if state.mergeable is False else "mergeable state unknown")
    if state.reviewer != "success":
        why.append(f"reviewer status is {state.reviewer or 'missing'}")
    if state.head_sha != state.checked_sha:
        why.append("pushed after the checks")
    return Verdict(merge=not why, reasons=tuple(why))


def merge_body(state: PRState) -> dict[str, str]:
    """Body for PUT /pulls/{n}/merge: squash, pinned to the checked head SHA."""
    return {"sha": state.checked_sha, "merge_method": "squash"}
