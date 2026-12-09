"""P10: usage analysis (docs/issues.md P10; contract pipeline/analysis/README.md).

Black-box tests from P10's criteria and the README contract. Synthetic data only:
the shared stats fixture (app/tests/fixtures/stats/) and files written to tmp_path.
Never a real export (the repo is public). Every test passes `today` explicitly,
so nothing depends on the clock.
"""

from __future__ import annotations

import json
import random
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from pipeline.analysis import (
    DAYS,
    AnalysisError,
    Stats,
    build_report,
    compute_stats,
    count_interventions,
    drop_off_points,
    load_events,
    verdict,
)
from pipeline.analysis.__main__ import main

REPO = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO / "app" / "tests" / "fixtures" / "stats"
EVENTS = FIXTURE_DIR / "events.jsonl"
EXPECTED: dict[str, Any] = json.loads((FIXTURE_DIR / "expected.json").read_text(encoding="utf-8"))
TODAY: str = EXPECTED["today"]  # 2026-12-17


def fixture_rows() -> list[dict[str, Any]]:
    return [json.loads(line) for line in EVENTS.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]], *, blank_lines: bool = False) -> Path:
    lines = [json.dumps(r) for r in rows]
    text = ("\n\n".join(lines) if blank_lines else "\n".join(lines)) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def overlapping_exports(tmp_path: Path) -> tuple[Path, Path]:
    """The first export was taken on 14 Dec (after the `export` event, row 35);
    the second later holds every stored event again, so rows 1-35 overlap."""
    rows = fixture_rows()
    first = write_jsonl(tmp_path / "export-2026-12-14.jsonl", rows[:35])
    second = write_jsonl(tmp_path / "export-2026-12-17.jsonl", rows)
    return first, second


def stats_with(opened: int, finished: int, median: float | None) -> Stats:
    return Stats(
        first_edition_date="2026-12-11",
        opened_mornings=opened,
        finished_editions=finished,
        median_minutes=median,
        dots=[],
        earliest_event_date="2026-12-11",
        last_export_date=None,
    )


def run_cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(argv)
    out, err = capsys.readouterr()
    return code, out, err


# --- Criterion 1: two overlapping exports -> each event counted once -----------------------------


def test_two_overlapping_exports_count_each_event_once(tmp_path: Path) -> None:
    first, second = overlapping_exports(tmp_path)
    events = load_events([first, second])
    ids = [e["event_id"] for e in events]
    assert len(ids) == 50
    assert len(set(ids)) == 50
    assert set(ids) == {r["event_id"] for r in fixture_rows()}


def test_two_overlapping_exports_order_of_files_does_not_matter(tmp_path: Path) -> None:
    first, second = overlapping_exports(tmp_path)
    assert load_events([first, second]) == load_events([second, first])


def test_two_overlapping_exports_same_file_twice_counts_once(tmp_path: Path) -> None:
    events = load_events([EVENTS, EVENTS])
    assert len(events) == 50


def test_two_overlapping_exports_sorted_by_ts_then_event_id(tmp_path: Path) -> None:
    rows = fixture_rows()
    shuffled = rows[:]
    random.Random(10).shuffle(shuffled)
    path = write_jsonl(tmp_path / "shuffled.jsonl", shuffled)
    events = load_events([path])
    assert [(e["ts"], e["event_id"]) for e in events] == sorted((r["ts"], r["event_id"]) for r in rows)


def test_two_overlapping_exports_keep_rows_unchanged(tmp_path: Path) -> None:
    first, second = overlapping_exports(tmp_path)
    by_id = {r["event_id"]: r for r in fixture_rows()}
    for e in load_events([first, second]):
        assert dict(e) == by_id[e["event_id"]]


def test_two_overlapping_exports_report_counts(tmp_path: Path) -> None:
    first, second = overlapping_exports(tmp_path)
    report = build_report([first, second], TODAY)
    assert report["events"] == 50
    assert report["duplicates_dropped"] == 35
    assert report["files"] == [str(first), str(second)]


def test_two_overlapping_exports_stats_equal_single_export(tmp_path: Path) -> None:
    first, second = overlapping_exports(tmp_path)
    assert compute_stats(load_events([first, second]), TODAY) == EXPECTED["stats"]


def test_two_overlapping_exports_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first, second = overlapping_exports(tmp_path)
    code, out, _ = run_cli([str(first), str(second), "--today", TODAY], capsys)
    assert code == 0
    report = json.loads(out)
    assert report["events"] == 50
    assert report["duplicates_dropped"] == 35
    assert report["stats"] == EXPECTED["stats"]


def test_overlapping_exports_blank_lines_skipped(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "blanks.jsonl", fixture_rows(), blank_lines=True)
    assert len(load_events([path])) == 50


def test_overlapping_exports_same_id_different_row_raises(tmp_path: Path) -> None:
    rows = fixture_rows()
    changed = dict(rows[3])
    changed["ts"] = changed["ts"] + 1
    first = write_jsonl(tmp_path / "a.jsonl", rows)
    second = write_jsonl(tmp_path / "b.jsonl", [changed])
    with pytest.raises(AnalysisError):
        load_events([first, second])


def test_overlapping_exports_non_object_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps(fixture_rows()[0]) + "\n[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(AnalysisError):
        load_events([path])


def test_overlapping_exports_invalid_json_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps(fixture_rows()[0]) + "\n{not json\n", encoding="utf-8")
    with pytest.raises(AnalysisError):
        load_events([path])


@pytest.mark.parametrize("key", ["event_id", "name", "ts"])
def test_overlapping_exports_row_missing_key_raises(tmp_path: Path, key: str) -> None:
    row = dict(fixture_rows()[0])
    del row[key]
    path = write_jsonl(tmp_path / "missing.jsonl", [row])
    with pytest.raises(AnalysisError):
        load_events([path])


def test_overlapping_exports_cli_analysis_error_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text("[1, 2, 3]\n", encoding="utf-8")
    code, out, err = run_cli([str(path), "--today", TODAY], capsys)
    assert code == 1
    assert out == ""
    assert len(err.strip().splitlines()) == 1


def test_overlapping_exports_cli_missing_file_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli([str(tmp_path / "nope.jsonl"), "--today", TODAY], capsys)
    assert code == 1
    assert out == ""
    assert len(err.strip().splitlines()) == 1


# --- Criterion 2: the A5 stats fixture -> same numbers as the stats screen test ------------------


def test_stats_fixture_matches_stats_screen() -> None:
    assert compute_stats(load_events([EVENTS]), TODAY) == EXPECTED["stats"]


def test_stats_fixture_three_finished_two_opened_two_missed() -> None:
    stats = compute_stats(load_events([EVENTS]), TODAY)
    states = [d["state"] for d in stats["dots"]]
    assert len(states) == DAYS
    assert states.count("finished") == 3
    assert states.count("opened") == 2
    assert states.count("missed") == 2
    assert states.count("upcoming") == 14
    assert stats["opened_mornings"] == 5
    assert stats["finished_editions"] == 3
    assert stats["median_minutes"] == 8


def test_stats_fixture_unordered_input_same_numbers() -> None:
    rows = fixture_rows()
    random.Random(21).shuffle(rows)
    assert compute_stats(rows, TODAY) == EXPECTED["stats"]  # type: ignore[arg-type]


def test_stats_fixture_no_events() -> None:
    stats = compute_stats([], TODAY)
    assert stats["first_edition_date"] is None
    assert stats["opened_mornings"] == 0
    assert stats["finished_editions"] == 0
    assert stats["median_minutes"] is None
    assert stats["earliest_event_date"] is None
    assert stats["last_export_date"] is None


def test_stats_fixture_minutes_per_edition() -> None:
    # 11 Dec 07:30-07:36 = 6; 14 Dec 07:30-07:42 = 12; 17 Dec 07:30-07:34 plus a 10-minute gap
    # capped at 2, plus 07:44-07:46 = 8. Median 8.
    report = build_report([EVENTS], TODAY)
    assert report["minutes_per_edition"] == {"2026-12-11": 6.0, "2026-12-14": 12.0, "2026-12-17": 8.0}


def test_stats_fixture_drop_off_points() -> None:
    assert drop_off_points(load_events([EVENTS])) == {"2026-12-12": 3, "2026-12-15": 2}


def test_stats_fixture_report() -> None:
    report = build_report([EVENTS], TODAY)
    assert report["files"] == [str(EVENTS)]
    assert report["events"] == 50
    assert report["duplicates_dropped"] == 0
    assert report["today"] == TODAY
    assert report["stats"] == EXPECTED["stats"]
    assert report["drop_off"] == {"2026-12-12": 3, "2026-12-15": 2}
    assert report["run_complete"] is False
    assert report["verdict"] == "stop"
    assert report["prediction_met"] is False
    assert report["interventions"] is None


def test_stats_fixture_run_complete_on_21st_dot() -> None:
    assert build_report([EVENTS], "2026-12-30")["run_complete"] is False
    assert build_report([EVENTS], "2026-12-31")["run_complete"] is True
    assert build_report([EVENTS], "2027-01-01")["run_complete"] is True


def test_stats_fixture_cli(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run_cli([str(EVENTS), "--today", TODAY], capsys)
    assert code == 0
    report = json.loads(out)
    assert report["stats"] == EXPECTED["stats"]
    assert report["today"] == TODAY
    assert report["verdict"] == "stop"
    assert report["drop_off"] == {"2026-12-12": 3, "2026-12-15": 2}
    assert report["minutes_per_edition"] == {"2026-12-11": 6.0, "2026-12-14": 12.0, "2026-12-17": 8.0}
    assert report["interventions"] is None


@pytest.mark.parametrize(
    ("opened", "finished", "median", "expected"),
    [
        (0, 0, None, "stop"),
        (9, 9, 5.0, "stop"),
        (10, 10, 5.0, "tune"),
        (14, 14, 5.0, "tune"),
        (15, 11, 10.0, "keep"),
        (20, 14, 9.5, "keep"),  # exactly 70%
        (15, 10, 5.0, "tune"),  # 66.7% finished
        (15, 15, 10.1, "tune"),  # median over 10
        (15, 0, None, "tune"),  # opened enough, never finished
        (21, 21, 4.0, "keep"),
    ],
)
def test_stats_fixture_verdict_prd_8_4(opened: int, finished: int, median: float | None, expected: str) -> None:
    assert verdict(stats_with(opened, finished, median)) == expected


# --- Criterion 3: interventions count reads interventions.md, counting only rows marked counted --

INTERVENTIONS = """# Interventions log

Prose that mentions counted: 9 outside the table must not count.

| Date | What happened | Why an agent couldn't | Stage |
| --- | --- | --- | --- |
| 2026-12-08 | Created the repo | needs his login | setup (planned ask, not counted) |
| 2026-12-08 | Added feed hosts | blocked | 7 eval set (unplanned, counted: 1) |
| 2026-12-10 | Pasted an error | can't read it | 12 first PR (unplanned, counted: 2) |
| 2026-12-12 | Stored a key | needs his login | M2 (planned ask, not counted) |
| 2026-12-15 | Fixed a deploy | blocked | O1 (unplanned, counted: 7) |
| 2026-12-20 | Re-prompted a run | stuck | L1 (unplanned, counted: 4) |
"""


def write_interventions(tmp_path: Path) -> Path:
    path = tmp_path / "interventions.md"
    path.write_text(INTERVENTIONS, encoding="utf-8")
    return path


def test_interventions_count_only_rows_marked_counted(tmp_path: Path) -> None:
    assert count_interventions(write_interventions(tmp_path)) == 4


def test_interventions_count_since_until_inclusive(tmp_path: Path) -> None:
    path = write_interventions(tmp_path)
    assert count_interventions(path, since=date(2026, 12, 10)) == 3
    assert count_interventions(path, until=date(2026, 12, 15)) == 3
    assert count_interventions(path, since=date(2026, 12, 10), until=date(2026, 12, 15)) == 2
    assert count_interventions(path, since=date(2026, 12, 11), until=date(2026, 12, 14)) == 0


def test_interventions_count_empty_table(tmp_path: Path) -> None:
    path = tmp_path / "interventions.md"
    path.write_text(
        "# Interventions log\n\n| Date | What happened | Why an agent couldn't | Stage |\n| --- | --- | --- | --- |\n",
        encoding="utf-8",
    )
    assert count_interventions(path) == 0


def test_interventions_count_reads_repo_root_file() -> None:
    # The log is append-only; its 8 Dec rows are fixed: 3 counted, 2 "not counted".
    path = REPO / "interventions.md"
    assert count_interventions(path, since=date(2026, 12, 8), until=date(2026, 12, 8)) == 3


def test_interventions_count_in_report(tmp_path: Path) -> None:
    path = write_interventions(tmp_path)
    report = build_report([EVENTS], TODAY, interventions=path, since=date(2026, 12, 10), until=date(2026, 12, 15))
    assert report["interventions"] == 2


def test_interventions_count_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_interventions(tmp_path)
    argv = [
        str(EVENTS),
        "--today",
        TODAY,
        "--interventions",
        str(path),
        "--since",
        "2026-12-10",
        "--until",
        "2026-12-15",
    ]
    code, out, _ = run_cli(argv, capsys)
    assert code == 0
    assert json.loads(out)["interventions"] == 2
