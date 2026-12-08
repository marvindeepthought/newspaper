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
    "ops/",
)


@dataclass(frozen=True)
class Event:
    """What the workflow passes in for one pull request event.

    action: the pull_request event action ("opened", "synchronize",
        "reopened", "labeled", "unlabeled", "edited", ...).
    pr_changed: every path changed between the pull request's base and its
        head (both sides of a rename included).
    labelled: whether the label is on the pull request now (read live, not
        from the event payload).
    since_label: every path whose content differs between the commit the
        label was given on and the current head (a tree diff). Empty when the
        head is that commit. None when that commit is not known or can't be
        read; the guard then treats the label as stale.
    into_main: whether the pull request's base branch is main.
    """

    action: str
    pr_changed: tuple[str, ...]
    labelled: bool
    since_label: tuple[str, ...] | None = None
    into_main: bool = True


@dataclass(frozen=True)
class Decision:
    ok: bool
    remove_label: bool
    messages: tuple[str, ...] = field(default_factory=tuple)


def _is_protected(path: str) -> bool:
    for entry in PROTECTED:
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
        elif path == entry:
            return True
    return False


def protected(paths: tuple[str, ...] | list[str]) -> list[str]:
    """Return the protected paths among `paths`, sorted, without duplicates."""
    return sorted({p for p in paths if _is_protected(p)})


def decide(event: Event) -> Decision:
    """Decide one event.

    Rules, in order:
    - Not into main: pass (the guard runs again if the base is changed to main).
    - No protected path changed in the pull request: pass; never remove the label.
    - Protected paths changed and the label is absent: fail, naming each path.
    - Label present but `since_label` is None, or names a protected path: the
      label no longer covers the head, so fail and remove it; the owner
      labels again after looking. Name each such path.
    - Otherwise (label present, nothing protected changed since it was given): pass.
    Every path named in a message goes through `escape`, and every message is
    one line.
    """
    if not event.into_main:
        return Decision(ok=True, remove_label=False, messages=("Not a pull request into main.",))
    changed = protected(event.pr_changed)
    if not changed:
        return Decision(ok=True, remove_label=False, messages=("No protected paths changed.",))
    if not event.labelled:
        return Decision(
            ok=False,
            remove_label=False,
            messages=tuple(
                f"Protected path changed without the {LABEL} label: {escape(p)}" for p in changed
            ),
        )
    if event.since_label is None:
        return Decision(
            ok=False,
            remove_label=True,
            messages=(
                f"The commit the {LABEL} label was given on is unknown; the label was "
                "removed and the owner must label again.",
            ),
        )
    stale = protected(event.since_label)
    if stale:
        return Decision(
            ok=False,
            remove_label=True,
            messages=tuple(
                f"A protected path changed after the {LABEL} label was given; the label "
                f"was removed and the owner must label again: {escape(p)}"
                for p in stale
            ),
        )
    return Decision(
        ok=True,
        remove_label=False,
        messages=tuple(f"Protected path changed with the {LABEL} label: {escape(p)}" for p in changed),
    )


def escape(text: str) -> str:
    """Make untrusted text safe to print in a GitHub Actions log.

    Neutralise workflow commands (lines starting with "::"), carriage returns,
    newlines and other control characters, so a file name or commit subject
    can't inject a log command or fake a log line.
    """
    out = "".join(
        f"\\x{ord(c):02x}" if ord(c) < 0x20 or ord(c) == 0x7F else c for c in text
    )
    if out.lstrip().startswith("::"):
        out = "[escaped] " + out
    return out
