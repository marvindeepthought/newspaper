"""Risk rating for pull requests (issue M1, docs/gates.md merge policy).

`rate(change)` returns "high" or "low". Anything it can't classify is high.
It is always run from main's copy (like the guard), so a pull request that
edits this file is rated by the old rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Exact paths that stay low risk even inside a high-risk folder. docs/known-limits.md holds descriptive
# notes every builder PR adds (definition of done), not specs (his card, 9 Dec).
LOW_EXCEPTIONS: tuple[str, ...] = ("docs/known-limits.md",)

# Paths that always make a PR high risk. Entries ending in "/" are folders.
HIGH_PATHS: tuple[str, ...] = (
    ".github/",
    ".claude/",
    "tests/",
    "pipeline/eval/",
    "pipeline/prompts/",
    "pipeline/meter",
    "pipeline/models",
    "pipeline/publish",
    "pipeline/data_branch",
    "config/",
    "docs/",
    "ops/",
    "CLAUDE.md",
    "interventions.md",
    "pyproject.toml",
    "requirements-ci.in",
    "requirements-ci.txt",
    "app/package.json",
    "app/package-lock.json",
    "app/vite.config.ts",
    "app/playwright.config.ts",
    "app/eslint.config.js",
    "app/tsconfig.json",
    "app/public/",
    "app/src/sw",
    "app/src/events",
    "app/src/export",
)
HIGH_NAMES = re.compile(
    r"(^|/)(conftest\.py|.*\.lock|.*lock\.json|requirements.*\.(txt|in)|setup\.(py|cfg)|pyproject\.toml|package\.json"
    r"|tsconfig.*\.json|(vite|vitest|playwright|eslint)\.config\.\w+|\.env.*)$"
)
TEST_FILE = re.compile(r"(^|/)tests?/|(^|/)fixtures/|(^|/)test_[^/]*$|_test\.py$|\.(test|spec)\.\w+$")
LOW_PREFIXES: tuple[str, ...] = ("pipeline/", "app/src/")

URL = re.compile(
    r"[a-z][a-z0-9+.-]*://|(^|[\s'\"(])//[a-z0-9-]+\.|\b\d{1,3}(\.\d{1,3}){3}\b"
    r"|\b[a-z0-9-]+\.(com|org|net|io|dev|in|uk|lk|news|ai|app|co|me|info|xyz)\b",
    re.I,
)
SECRET = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|sk-ant-|ghp_|gho_|github_pat_|AKIA[0-9A-Z]{16}|xox[abprs]-"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY)",
    re.I,
)
SKIP = re.compile(
    r"(pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail|importorskip)\(|expectedFailure|unittest\.skip|\.skip\(|\.only\("
    r"|\.fixme\(|\.todo\(|test\.fail\(|\bx(it|describe|test)\(|it\.skip|describe\.skip)"
)


@dataclass(frozen=True)
class Change:
    """A pull request as the rater sees it.

    paths: every changed path, both sides of renames and deletes.
    added_lines: the lines the PR adds (without the leading "+").
    ready_issue: whether the PR names an issue that carries `ready`.
    launched: main's launched flag; after launch everything is high.
    """

    paths: tuple[str, ...]
    added_lines: tuple[str, ...]
    ready_issue: bool
    launched: bool = False


def _high_path(path: str) -> bool:
    if path in LOW_EXCEPTIONS:
        return False
    if HIGH_NAMES.search(path):
        return True
    for entry in HIGH_PATHS:
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
        elif path == entry or path.startswith(entry):
            return True
    return False


def reasons(change: Change) -> list[str]:
    """Every reason the change is high risk; empty means low."""
    out: list[str] = []
    if change.launched:
        out.append("the product has launched")
    if not change.ready_issue:
        out.append("no linked ready issue")
    if not change.paths:
        out.append("no changed paths")
    for p in change.paths:
        if _high_path(p):
            out.append(f"high-risk path: {p}")
        elif not p.startswith(LOW_PREFIXES) and p not in LOW_EXCEPTIONS:
            out.append(f"unclassified path: {p}")
    for line in change.added_lines:
        if URL.search(line):
            out.append("adds a URL or host")
            break
    for line in change.added_lines:
        if SECRET.search(line):
            out.append("adds a secret-like string")
            break
    for line in change.added_lines:
        if SKIP.search(line):
            out.append("adds a skip, only or expected-failure marker")
            break
    return out


def rate(change: Change) -> str:
    return "high" if reasons(change) else "low"
