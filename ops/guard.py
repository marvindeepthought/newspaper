"""Owner-label guard (issue H3, TDD section 9, docs/gates.md G4).

Contract only: every function raises NotImplementedError until built.

The guard runs from main's copy of this file, never the pull request's, so a
pull request that edits the guard cannot pass itself. It is called by a
workflow with the pull request event's facts and answers three questions:

1. Which changed paths are protected? (`protected`)
2. Should the run pass, and should the approved-by-owner label be removed?
   (`decide`)
3. How to print untrusted text safely in the CI log? (`escape`)

Limits: agents post as the owner's GitHub account, so the guard stops
mistakes, not a determined cheater. The owner's review and merge cover the
rest. See docs/known-limits.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LABEL = "approved-by-owner"

# Paths that need the owner's label. A path is protected when it equals an
# entry or starts with an entry that ends in "/".
PROTECTED: tuple[str, ...] = (
    ".github/",
    "tests/acceptance/",
    "pipeline/eval/heldout/",
    "pipeline/eval/bars.yaml",
    "config/testset/",
    "ops/guard.py",
)


@dataclass(frozen=True)
class Event:
    """What the workflow passes in for one pull request event.

    action: the pull_request event action ("opened", "synchronize",
        "reopened", "labeled", "unlabeled", ...).
    pr_changed: every path changed between the pull request's base and its
        head (both sides of a rename included).
    push_changed: for "synchronize" only, every path whose content differs
        between the previous head and the new head (a tree diff, so it works
        for force-pushes too). None when not known; the guard then treats the
        push as touching a protected path.
    labelled: whether the label is on the pull request now.
    """

    action: str
    pr_changed: tuple[str, ...]
    labelled: bool
    push_changed: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Decision:
    ok: bool
    remove_label: bool
    messages: tuple[str, ...] = field(default_factory=tuple)


def protected(paths: tuple[str, ...] | list[str]) -> list[str]:
    """Return the protected paths among `paths`, sorted, without duplicates."""
    raise NotImplementedError


def decide(event: Event) -> Decision:
    """Decide one event.

    Rules:
    - No protected path changed in the pull request: pass; never remove the label.
    - Protected paths changed and the label is absent: fail, naming each path.
    - A "synchronize" push whose own changes touch a protected path (or are
      unknown) while the label is present: the label no longer covers the new
      commit, so fail and remove it; the owner labels again after looking.
    - Protected paths changed and the label is present otherwise: pass.
    Every path named in a message goes through `escape`.
    """
    raise NotImplementedError


def escape(text: str) -> str:
    """Make untrusted text safe to print in a GitHub Actions log.

    Neutralise workflow commands (lines starting with "::"), carriage returns,
    newlines and other control characters, so a file name or commit subject
    can't inject a log command or fake a log line.
    """
    raise NotImplementedError
