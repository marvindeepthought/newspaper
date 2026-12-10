"""Pending acceptance criteria run as strict expected failures (docs/issues.md).

`tests/acceptance-pending/` lists criteria that aren't built yet, one file per entry,
one line each (for example `criterion_07`). A test under tests/acceptance/ whose name
contains a listed criterion is marked `xfail(strict=True)`: it must fail, and
an unexpected pass fails CI, so a builder removes its criterion from the list
in the PR that makes it pass. The list only ever shrinks; the reviewer checks.

A line may instead be one test's full title (`criterion_31 opened in a Safari
tab, ...`), pending only that test, for a criterion some of whose tests pass
before its issue is built (the app's Playwright titles). It matches exactly. For a
pytest test the title is its name after the criterion id (`criterion_3 test_criterion_3_...`),
for a criterion whose issue builds some of its tests while others wait on later issues.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

VALID = re.compile(r"criterion_\d+(?: .+)?")
# tests/acceptance-pending/ holds one file per pending entry, so parallel PRs that each remove
# an entry delete different files and never conflict (10 Dec).
PENDING_FILE = Path(os.environ.get("NEWS_PENDING_FILE") or Path(__file__).with_name("acceptance-pending"))


def load_pending(path: Path | None = None) -> set[str]:
    path = path or PENDING_FILE
    if not path.exists():
        return set()
    out = set()
    text = "\n".join(f.read_text() for f in sorted(path.glob("*.txt"))) if path.is_dir() else path.read_text()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not VALID.fullmatch(line):
            raise ValueError(f"pending list: not a criterion id or test title: {line!r}")
        out.add(line)
    return out


def _has_token(name: str, criterion: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(criterion)}(?![A-Za-z0-9])", name) is not None


def _title_matches(line: str, name: str) -> bool:
    """A title line matches its test exactly: the Playwright title (the whole line), or a pytest
    test's name written after the criterion id (`criterion_3 test_criterion_3_...`)."""
    criterion, rest = line.split(" ", 1)
    return line == name or (rest == name and _has_token(name, criterion))


def is_pending(name: str, pending: set[str]) -> bool:
    """Whole-token match, so criterion_1 never matches criterion_10; a title line matches exactly."""
    return any(_title_matches(c, name) if " " in c else _has_token(name, c) for c in pending)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    pending = load_pending()
    for item in items:
        if "tests/acceptance/" not in item.nodeid.replace("\\", "/"):
            continue
        if is_pending(item.name, pending):
            item.add_marker(pytest.mark.xfail(strict=True, reason="pending: in tests/acceptance-pending/"))
