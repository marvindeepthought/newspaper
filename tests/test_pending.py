"""The pending-list rule (issue H2): listed criteria must fail; a pass fails the run."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(tmp_path: Path, body: str, pending: str) -> subprocess.CompletedProcess[str]:
    acc = tmp_path / "tests" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_planted.py").write_text(body)
    pend = tmp_path / "pending.txt"
    pend.write_text(pending)
    env = {**os.environ, "NEWS_PENDING_FILE": str(pend), "PYTHONPATH": str(ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "tests.pending", "-o", "addopts=", "--rootdir", str(tmp_path),
         str(tmp_path / "tests")],
        capture_output=True, text=True, env=env, cwd=tmp_path,
    )


def test_pending_test_that_fails_is_xfail(tmp_path: Path) -> None:
    r = run(tmp_path, "def test_criterion_07():\n    raise NotImplementedError\n", "criterion_07\n")
    assert r.returncode == 0, r.stdout
    assert "1 xfailed" in r.stdout


def test_pending_test_that_passes_fails_the_run(tmp_path: Path) -> None:
    r = run(tmp_path, "def test_criterion_07():\n    pass\n", "criterion_07\n")
    assert r.returncode != 0
    assert "XPASS(strict)" in r.stdout or "1 failed" in r.stdout


def test_unlisted_failing_test_fails_the_run(tmp_path: Path) -> None:
    r = run(tmp_path, "def test_criterion_07():\n    raise NotImplementedError\n", "# nothing pending\n")
    assert r.returncode != 0


def test_comments_and_blank_lines_ignored(tmp_path: Path) -> None:
    r = run(tmp_path, "def test_criterion_07():\n    pass\n", "\n# criterion_07\n")
    assert r.returncode == 0


def test_whole_token_match() -> None:
    from tests.pending import is_pending

    assert is_pending("test_criterion_1_selects", {"criterion_1"})
    assert not is_pending("test_criterion_10_selects", {"criterion_1"})


def test_bad_line_is_rejected(tmp_path: Path) -> None:
    import pytest

    from tests.pending import load_pending

    f = tmp_path / "p.txt"
    f.write_text("criterion\n")
    with pytest.raises(ValueError):
        load_pending(f)


def test_title_line_matches_only_that_test(tmp_path: Path) -> None:
    from tests.pending import is_pending, load_pending

    f = tmp_path / "p.txt"
    f.write_text("criterion_31 dismissed, the install hint never shows again\n")
    pending = load_pending(f)
    assert is_pending("criterion_31 dismissed, the install hint never shows again", pending)
    assert not is_pending("criterion_31 opened from the Home Screen, no install hint shows", pending)
    assert not is_pending("test_criterion_31_anything", pending)


def test_title_line_names_one_pytest_test(tmp_path: Path) -> None:
    body = "def test_criterion_3_fetch():\n    pass\n\ndef test_criterion_3_publish():\n    raise NotImplementedError\n"
    r = run(tmp_path, body, "criterion_3 test_criterion_3_publish\n")
    assert r.returncode == 0, r.stdout
    assert "1 passed, 1 xfailed" in r.stdout


def test_pytest_title_line_needs_its_criterion() -> None:
    from tests.pending import is_pending

    assert is_pending("test_criterion_3_publish", {"criterion_3 test_criterion_3_publish"})
    assert not is_pending("test_criterion_3_publish", {"criterion_4 test_criterion_3_publish"})
    assert not is_pending("test_criterion_3_fetch", {"criterion_3 test_criterion_3_publish"})


def test_directory_of_entry_files_is_read(tmp_path: Path) -> None:
    from tests.pending import load_pending

    d = tmp_path / "acceptance-pending"
    d.mkdir()
    (d / "criterion_07.txt").write_text("criterion_07\n")
    (d / "criterion_3--x.txt").write_text("criterion_3 test_criterion_3_x\n")
    (d / "notes.md").write_text("criterion_99\n")
    assert load_pending(d) == {"criterion_07", "criterion_3 test_criterion_3_x"}


def test_repo_pending_directory_loads() -> None:
    from tests.pending import PENDING_FILE, load_pending

    assert PENDING_FILE.is_dir()
    load_pending()  # parses; may be empty once every entry has passed
