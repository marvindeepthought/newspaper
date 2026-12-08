"""Pending acceptance criteria run as strict expected failures (docs/issues.md).

`tests/acceptance-pending.txt` lists criteria that aren't built yet, one per
line (for example `criterion_07`). A test under tests/acceptance/ whose name
contains a listed criterion is marked `xfail(strict=True)`: it must fail, and
an unexpected pass fails CI, so a builder removes its criterion from the list
in the PR that makes it pass. The list only ever shrinks; the reviewer checks.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

PENDING_FILE = Path(os.environ.get("NEWS_PENDING_FILE") or Path(__file__).with_name("acceptance-pending.txt"))


def load_pending(path: Path | None = None) -> set[str]:
    path = path or PENDING_FILE
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.add(line)
    return out


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    pending = load_pending()
    for item in items:
        if "tests/acceptance/" not in item.nodeid.replace("\\", "/"):
            continue
        if any(c in item.name for c in pending):
            item.add_marker(pytest.mark.xfail(strict=True, reason="pending: in acceptance-pending.txt"))
