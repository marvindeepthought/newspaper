"""PRD section 12, criterion 35 (run-missing part): no run by the check time raises an alert.

pipeline/README.md "Watchdog": `python -m ops.watchdog --now <ts> --data <dir> --site <url>`.
Before 07:11 IST it exits 1 and prints `missing-run <date>` when `runs/<date>/v*/` is
absent, and otherwise exits 0 with `ok <date>` (the positive control). The PRD's
6:00 AM check is 6:11 IST (TDD section 11). The site is a local
`file://` folder, so nothing leaves the machine. Synthetic fixtures only.
"""
from __future__ import annotations

from pathlib import Path

from tests.acceptance.pipeline.scenario import DATE, YESTERDAY, run_module


def test_criterion_35_no_run_by_the_check_time_raises_run_missing_alert(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "runs" / YESTERDAY / "v1").mkdir(parents=True)  # yesterday ran; today hasn't
    (data / "runs" / YESTERDAY / "v1" / "summary.txt").write_text("ok 6 stories\n", encoding="utf-8")
    site = tmp_path / "site"
    (site / "editions").mkdir(parents=True)

    r = run_module(
        "ops.watchdog",
        ["--now", "2026-12-11T06:11:00+05:30", "--data", str(data), "--site", site.as_uri()],
        cwd=tmp_path / "cwd",
    )

    assert r.returncode == 1, r.describe()
    assert r.stdout.strip() == f"missing-run {DATE}", r.describe()


def test_criterion_35_run_present_by_the_check_time_is_ok_with_no_alert(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "runs" / DATE / "v1").mkdir(parents=True)  # today's run folder exists
    (data / "runs" / DATE / "v1" / "summary.txt").write_text("ok 6 stories\n", encoding="utf-8")
    site = tmp_path / "site"
    (site / "editions").mkdir(parents=True)

    r = run_module(
        "ops.watchdog",
        ["--now", "2026-12-11T06:11:00+05:30", "--data", str(data), "--site", site.as_uri()],
        cwd=tmp_path / "cwd",
    )

    assert r.returncode == 0, r.describe()
    assert r.stdout.strip() == f"ok {DATE}", r.describe()
