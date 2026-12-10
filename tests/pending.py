"""Pending acceptance criteria run as strict expected failures (docs/issues.md).

`tests/acceptance-pending.txt` lists criteria that aren't built yet, one per
line (for example `criterion_07`). A test under tests/acceptance/ whose name
contains a listed criterion is marked `xfail(strict=True)`: it must fail, and
an unexpected pass fails CI, so a builder removes its criterion from the list
in the PR that makes it pass. The list only ever shrinks; the reviewer checks.

A line may instead be one test's full title (`criterion_31 opened in a Safari
tab, ...`), pending only that test, for a criterion some of whose tests pass
before its issue is built (the app's Playwright titles). It matches exactly.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

VALID = re.compile(r"criterion_\d+(?: .+)?")
PENDING_FILE = Path(os.environ.get("NEWS_PENDING_FILE") or Path(__file__).with_name("acceptance-pending.txt"))


def load_pending(path: Path | None = None) -> set[str]:
    path = path or PENDING_FILE
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not VALID.fullmatch(line):
            raise ValueError(f"acceptance-pending.txt: not a criterion id: {line!r} (expected criterion_<n> or a test title)")
        out.add(line)
    return out


def is_pending(name: str, pending: set[str]) -> bool:
    """Whole-token match, so criterion_1 never matches criterion_10; a title line matches exactly."""
    return any(
        c == name if " " in c else re.search(rf"(?<![A-Za-z0-9]){re.escape(c)}(?![A-Za-z0-9])", name) is not None
        for c in pending
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    pending = load_pending()
    for item in items:
        if "tests/acceptance/" not in item.nodeid.replace("\\", "/"):
            continue
        if is_pending(item.name, pending):
            item.add_marker(pytest.mark.xfail(strict=True, reason="pending: in acceptance-pending.txt"))
