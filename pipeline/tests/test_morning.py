"""O8-1 and O8-2: the 06:57 IST morning check, `python -m pipeline.morning` (Role: test-author).

Black-box, from docs/issues.md O8 and pipeline/README.md, "Morning check (issue O8)". Sites are `file://`
folders under tmp, the clock is `--now`; no network.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from pipeline import morning

REPO = Path(__file__).resolve().parents[2]
FIRST = date(2026, 12, 19)
TODAY = "2026-12-27"
NOW = f"{TODAY}T06:57:00+05:30"


def add_date(data: Path, day: str, version: int = 1) -> None:
    (data / "editions").mkdir(parents=True, exist_ok=True)
    (data / "editions" / f"{day}.v{version}.json").write_text(json.dumps({"edition_date": day}))
    (data / "runs" / day / f"v{version}").mkdir(parents=True)


class World:
    """A data checkout holding every date from 19 Dec to yesterday, a live site and an empty gaps file."""

    def __init__(self, tmp: Path, today: str = TODAY) -> None:
        self.today = today
        self.data = tmp / "data"
        self.site = tmp / "site"
        self.gaps = tmp / "gaps.txt"
        (self.data / "editions").mkdir(parents=True)
        (self.data / "runs").mkdir()
        (self.site / "editions").mkdir(parents=True)
        self.gaps.write_text("")
        day = FIRST
        while day < date.fromisoformat(today):
            add_date(self.data, day.isoformat())
            day += timedelta(days=1)
        self.publish(json.dumps({"edition_date": today}))

    @property
    def live_file(self) -> Path:
        return self.site / "editions" / f"{self.today}.json"

    def publish(self, body: str) -> None:
        self.live_file.write_text(body)

    def edition(self, day: str, version: int = 1) -> Path:
        return self.data / "editions" / f"{day}.v{version}.json"

    def run(self, day: str, version: int = 1) -> Path:
        return self.data / "runs" / day / f"v{version}"

    def args(self, now: str = NOW, site: str | None = None) -> list[str]:
        return ["--now", now, "--data", str(self.data), "--site", site or self.site.as_uri(),
                "--gaps", str(self.gaps)]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def call(capsys: pytest.CaptureFixture[str], args: list[str]) -> tuple[int, str]:
    capsys.readouterr()
    try:
        code: object = morning.main(args)
    except SystemExit as e:  # argparse's usage errors
        code = e.code
    assert isinstance(code, int), code
    return code, capsys.readouterr().out


# ---------------------------------------------------------------- O8-1: today's edition


def test_o8_1_ok_when_todays_edition_is_live(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert call(capsys, world.args()) == (0, f"ok {TODAY}\n")


def test_o8_1_edition_not_live_when_the_file_is_missing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.live_file.unlink()
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}\n")


@pytest.mark.parametrize("body", ["{broken", "", "[]", "{}", '{"edition_date": "2026-12-26"}'])
def test_o8_1_edition_not_live_when_the_file_is_not_todays_edition(
    world: World, capsys: pytest.CaptureFixture[str], body: str
) -> None:
    world.publish(body)
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}\n")


@pytest.mark.parametrize("clock", ["00:01", "05:06", "06:57", "07:10", "11:40", "23:59"])
def test_o8_1_judged_at_any_clock_time(world: World, capsys: pytest.CaptureFixture[str], clock: str) -> None:
    now = f"{TODAY}T{clock}:00+05:30"
    assert call(capsys, world.args(now)) == (0, f"ok {TODAY}\n")
    world.live_file.unlink()
    assert call(capsys, world.args(now)) == (1, f"edition-not-live {TODAY}\n")


def test_o8_1_judged_whether_or_not_todays_run_folder_exists(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.live_file.unlink()
    assert not (world.data / "runs" / TODAY).exists()
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}\n")
    world.run(TODAY).mkdir(parents=True)
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}\n")


@pytest.mark.parametrize("now", ["2026-12-27T01:27:00+00:00", "2026-12-26T18:31:00+00:00"])
def test_o8_1_today_is_the_ist_date_of_now(world: World, capsys: pytest.CaptureFixture[str], now: str) -> None:
    assert call(capsys, world.args(now)) == (0, f"ok {TODAY}\n")


def test_o8_1_command_line_prints_one_line_and_sets_the_exit_code(world: World) -> None:
    def cli() -> tuple[int, str, str]:
        done = subprocess.run([sys.executable, "-m", "pipeline.morning", *world.args()], cwd=REPO, text=True,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True,
                              timeout=60, check=False)
        return done.returncode, done.stdout, done.stderr

    code, out, err = cli()
    assert (code, out) == (0, f"ok {TODAY}\n"), err
    world.live_file.unlink()
    code, out, err = cli()
    assert (code, out) == (1, f"edition-not-live {TODAY}\n"), err


@pytest.mark.parametrize(
    ("now", "site"),
    [("2026-12-27T06:57:00", None), ("not-a-time", None), (NOW, "http://paper.example.test"), (NOW, "paper")],
)
def test_o8_1_bad_now_or_site_is_a_usage_error(
    world: World, capsys: pytest.CaptureFixture[str], now: str, site: str | None
) -> None:
    assert call(capsys, world.args(now, site)) == (2, "")


# ---------------------------------------------------------------- O8-2: lost data


def test_o8_2_data_lost_when_an_edition_file_is_missing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.edition("2026-12-22").unlink()
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


def test_o8_2_data_lost_when_a_run_folder_is_missing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.run("2026-12-22").rmdir()
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


def test_o8_2_a_date_missing_both_is_named_once(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.edition("2026-12-22").unlink()
    world.run("2026-12-22").rmdir()
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


def test_o8_2_the_range_is_19_december_to_yesterday_in_ascending_order(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.run("2026-12-26").rmdir()
    world.edition("2026-12-22").unlink()
    world.edition("2026-12-19").unlink()
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-19, 2026-12-22, 2026-12-26\n")


def test_o8_2_today_and_dates_before_19_december_are_not_judged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_morning = World(tmp_path, today="2026-12-19")  # an empty data folder
    assert call(capsys, first_morning.args("2026-12-19T06:57:00+05:30")) == (0, "ok 2026-12-19\n")


def test_o8_2_the_range_crosses_the_year(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = World(tmp_path, today="2027-01-02")
    now = "2027-01-02T06:57:00+05:30"
    assert call(capsys, w.args(now)) == (0, "ok 2027-01-02\n")
    w.edition("2026-12-31").unlink()
    w.run("2027-01-01").rmdir()
    assert call(capsys, w.args(now)) == (1, "data-lost 2026-12-31, 2027-01-01\n")


def test_o8_2_a_later_version_counts(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.edition("2026-12-22").unlink()
    world.run("2026-12-22").rmdir()
    add_date(world.data, "2026-12-22", version=12)
    assert call(capsys, world.args()) == (0, f"ok {TODAY}\n")


@pytest.mark.parametrize("name", ["{d}.v0.json", "{d}.json", "{d}.v1.json.tmp", "{d}.vx.json"])
def test_o8_2_only_a_versioned_edition_file_counts(
    world: World, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    world.edition("2026-12-22").rename(world.data / "editions" / name.format(d="2026-12-22"))
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


@pytest.mark.parametrize("name", ["v0", "attempt-1"])
def test_o8_2_only_a_versioned_run_folder_counts(
    world: World, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    world.run("2026-12-22").rename(world.data / "runs" / "2026-12-22" / name)
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


def test_o8_2_a_run_that_is_a_file_does_not_count(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.run("2026-12-22").rmdir()
    world.run("2026-12-22").write_text("")
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")


def test_o8_2_dates_in_the_gaps_file_are_not_reported(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    for day in ("2026-12-20", "2026-12-22", "2026-12-24"):
        world.edition(day).unlink()
    world.gaps.write_text("# known gaps\n\n2026-12-20\n   \n# 2026-12-22\n2026-12-24\n")
    assert call(capsys, world.args()) == (1, "data-lost 2026-12-22\n")
    world.gaps.write_text("2026-12-20\n2026-12-22\n2026-12-24")
    assert call(capsys, world.args()) == (0, f"ok {TODAY}\n")


def test_o8_2_a_gap_never_excuses_todays_edition(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.live_file.unlink()
    world.gaps.write_text(f"{TODAY}\n")
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}\n")


@pytest.mark.parametrize("line", ["yesterday", "2026-13-01", "20261220", "2026-12-20 2026-12-21"])
def test_o8_2_any_other_gaps_line_is_an_error(
    world: World, capsys: pytest.CaptureFixture[str], line: str
) -> None:
    world.gaps.write_text(f"2026-12-20\n{line}\n")
    assert call(capsys, world.args()) == (2, "")


def test_o8_2_the_repos_gaps_file_is_readable(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    args = world.args()
    args[args.index("--gaps") + 1] = str(REPO / "config" / "known-gaps.txt")
    assert call(capsys, args) == (0, f"ok {TODAY}\n")


def test_o8_2_both_problems_on_one_line_edition_first(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.live_file.unlink()
    world.run("2026-12-20").rmdir()
    world.edition("2026-12-23").unlink()
    assert call(capsys, world.args()) == (1, f"edition-not-live {TODAY}; data-lost 2026-12-20, 2026-12-23\n")
