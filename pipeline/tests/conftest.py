"""Shared fixtures for the pipeline's unit tests."""
from __future__ import annotations

from pathlib import Path

import pytest

from pipeline import run


@pytest.fixture(autouse=True)
def _artifacts_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In-process CLI runs write the run's artifact folder (full text, P5) under the test's tmp
    folder, not the working directory. Subprocess runs (the acceptance scenario) use their own cwd."""
    monkeypatch.setattr(run, "ARTIFACTS", tmp_path / "artifacts")
