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
    reviewer: state of the `reviewer` commit status on checked_sha, or None.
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
    raise NotImplementedError


def merge_body(state: PRState) -> dict[str, str]:
    """Body for PUT /pulls/{n}/merge: squash, pinned to the checked head SHA."""
    raise NotImplementedError
