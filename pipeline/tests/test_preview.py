"""O4: the preview helpers (pipeline/preview.py), black-box, from the issue and the step-0 contract.

Issue O4 criteria (docs/issues.md) and how this file covers them:

- O4-1 Check, "previews always use a non-production branch name": tests `test_o4_branch_*` and
  `test_o4_cli_branch_*` (the name is `pr-<number>`, built from the PR number only, always
  matching `^pr-[1-9][0-9]*$`, never `main`, at most MAX_BRANCH_CHARS, bad numbers refused).
  The workflow half of the check is in `test_deploy_workflows.py`.
- O4-2 Dry run, "an app PR gets a preview link with the sample edition": the link itself needs
  the owner's Pages project and secrets and only runs on a later app PR (O1b's O1-2). Here, tests
  `test_o4_sample_*`, `test_o4_write_*` and `test_o4_cli_sample_*` cover the offline half: the
  sample editions are schema-valid, plainly fake (`Sample:` headlines, `example.com` links), one
  per IST date for 7 days, and make a folder that `python -m pipeline.deploy --dry-run` accepts.

Fixed clock: every time is a literal with an offset; nothing reads the real clock. No network,
no secrets, no fetched text.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from pipeline import deploy, preview
from pipeline.deploy import EditionFile
from pipeline.edition import validate_edition

REPO = Path(__file__).resolve().parents[2]
IST = timezone(timedelta(hours=5, minutes=30))

# 23:08 UTC on 10 Dec is 04:38 IST on 11 Dec: the IST date is a day ahead of the UTC date.
NOW_UTC = datetime(2026, 12, 10, 23, 8, 0, tzinfo=UTC)
NOW_IST_DATE = date(2026, 12, 11)
# 10:00 UTC on 10 Dec is 15:30 IST on 10 Dec: same date in both zones.
MIDDAY_UTC = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
NAIVE = datetime(2026, 12, 10, 23, 8, 0)
NOW_ARG = "2026-12-10T23:08:00+00:00"  # the form `date -u +%Y-%m-%dT%H:%M:%S+00:00` prints

HEX_ID = re.compile(r"^[0-9a-f]+$")


def words(text: str) -> int:
    return len(text.split())


def run_main(argv: list[str]) -> tuple[int, str, str]:
    """Run `preview.main` in process; an argparse-style SystemExit counts as its exit code."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = preview.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def edition_files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def expected_names(first: date, days: int) -> list[str]:
    return [f"{(first + timedelta(days=i)).isoformat()}.v1.json" for i in range(days)]


# --- O4-1: preview branch name -------------------------------------------------------------------


@pytest.mark.parametrize(("pr", "name"), [(37, "pr-37"), (1, "pr-1"), (100, "pr-100"), (9999, "pr-9999")])
def test_o4_branch_is_pr_dash_number(pr: int, name: str) -> None:
    assert preview.preview_branch(pr) == name


@pytest.mark.parametrize("pr", [1, 2, 37, 101, 10**9, 10**24, 10**25 - 1])
def test_o4_branch_always_matches_preview_pattern_and_is_never_production(pr: int) -> None:
    name = preview.preview_branch(pr)
    assert preview.PREVIEW_BRANCH.fullmatch(name), name
    assert name != deploy.PRODUCTION_BRANCH
    assert name.startswith(preview.PREVIEW_BRANCH_PREFIX)
    assert name.isascii() and name == name.lower()
    assert len(name) <= preview.MAX_BRANCH_CHARS


def test_o4_branch_longest_allowed_number_fits_exactly() -> None:
    digits = preview.MAX_BRANCH_CHARS - len(preview.PREVIEW_BRANCH_PREFIX)
    largest = 10**digits - 1
    assert len(preview.preview_branch(largest)) == preview.MAX_BRANCH_CHARS


def test_o4_branch_refuses_a_number_that_makes_the_name_too_long() -> None:
    digits = preview.MAX_BRANCH_CHARS - len(preview.PREVIEW_BRANCH_PREFIX)
    with pytest.raises(ValueError):
        preview.preview_branch(10**digits)


@pytest.mark.parametrize("pr", [0, -1, -37])
def test_o4_branch_refuses_numbers_below_one(pr: int) -> None:
    with pytest.raises(ValueError):
        preview.preview_branch(pr)


@pytest.mark.parametrize("pr", [True, False, "37", "main", 37.0, None])
def test_o4_branch_refuses_non_int_and_bool(pr: Any) -> None:
    with pytest.raises(ValueError):
        preview.preview_branch(pr)


def test_o4_branch_pattern_never_admits_main() -> None:
    # The module's own pattern is the second line of defence: no name it admits is production.
    assert preview.PREVIEW_BRANCH.fullmatch(deploy.PRODUCTION_BRANCH) is None
    assert preview.PREVIEW_BRANCH.fullmatch("pr-0") is None
    assert preview.PREVIEW_BRANCH.fullmatch("pr-037") is None
    # And it is actually used: a call is needed for this test to mean anything against the stub.
    assert preview.preview_branch(37) == "pr-37"


# --- O4-2: one sample edition --------------------------------------------------------------------


def make_sample(day: date = NOW_IST_DATE, published_at: datetime = NOW_UTC) -> dict[str, Any]:
    return preview.sample_edition(day, published_at)


def test_o4_sample_edition_is_schema_valid() -> None:
    edition = make_sample()
    assert validate_edition(edition) == []


def test_o4_sample_edition_passes_deploy_check_once_written(tmp_path: Path) -> None:
    edition = make_sample()
    path = tmp_path / f"{NOW_IST_DATE.isoformat()}.v1.json"
    path.write_text(json.dumps(edition), encoding="utf-8")
    assert deploy.check_edition(EditionFile(NOW_IST_DATE, 1, path)) == []


def test_o4_sample_edition_top_level_fields() -> None:
    edition = make_sample()
    assert edition["schema_version"] == 1
    assert edition["edition_date"] == "2026-12-11"
    assert edition["edition_version"] == 1
    assert datetime.fromisoformat(edition["published_at"]) == NOW_UTC
    assert datetime.fromisoformat(edition["published_at"]).utcoffset() is not None


def test_o4_sample_edition_published_at_keeps_the_given_instant_in_another_zone() -> None:
    at = NOW_UTC.astimezone(IST)
    edition = make_sample(published_at=at)
    assert validate_edition(edition) == []
    assert datetime.fromisoformat(edition["published_at"]) == at


def test_o4_sample_edition_refuses_naive_published_at() -> None:
    with pytest.raises(ValueError):
        preview.sample_edition(NOW_IST_DATE, NAIVE)


def test_o4_sample_edition_has_sample_stories_count_ordered_by_score() -> None:
    stories = make_sample()["stories"]
    assert len(stories) == preview.SAMPLE_STORIES
    assert len(stories) >= 5  # the PRD's floor, so the deck is not "thin"
    scores = [s["score"] for s in stories]
    assert scores == sorted(scores, reverse=True)


def test_o4_sample_edition_covers_at_least_three_topics() -> None:
    topics = {s["topic"] for s in make_sample()["stories"]}
    assert len(topics) >= 3


def test_o4_sample_edition_ids_unique_lower_hex() -> None:
    ids = [s["id"] for s in make_sample()["stories"]]
    assert len(set(ids)) == len(ids)
    for i in ids:
        assert HEX_ID.fullmatch(i), i


def test_o4_sample_edition_every_headline_says_sample() -> None:
    for s in make_sample()["stories"]:
        assert s["headline"].startswith(preview.SAMPLE_HEADLINE_PREFIX), s["headline"]
    assert preview.SAMPLE_HEADLINE_PREFIX == "Sample:"


def test_o4_sample_edition_every_link_is_on_example_com() -> None:
    assert preview.SAMPLE_HOST == "example.com"
    for s in make_sample()["stories"]:
        assert len(s["sources"]) == 1, s["sources"]
        url = urlsplit(s["sources"][0]["url"])
        assert url.scheme == "https", s["sources"][0]["url"]
        assert url.hostname == preview.SAMPLE_HOST, s["sources"][0]["url"]


def test_o4_sample_edition_no_other_host_anywhere() -> None:
    # No real news site's address is in the sample, in any field.
    text = json.dumps(make_sample())
    hosts = {urlsplit(u).hostname for u in re.findall(r"https?://[^\s\"']+", text)}
    assert hosts == {preview.SAMPLE_HOST}


def test_o4_sample_edition_summaries_are_50_to_70_words() -> None:
    for s in make_sample()["stories"]:
        assert 50 <= words(s["summary"]) <= 70, s["summary"]


def test_o4_sample_edition_exactly_one_thin_card() -> None:
    whys = [s["why"] for s in make_sample()["stories"]]
    assert whys.count(None) == 1
    for w in whys:
        if w is not None:
            assert isinstance(w, str) and w.strip()


def test_o4_sample_edition_exactly_one_update() -> None:
    flags = [s["is_update"] for s in make_sample()["stories"]]
    assert all(isinstance(f, bool) for f in flags)
    assert flags.count(True) == 1


def test_o4_sample_edition_is_deterministic() -> None:
    assert make_sample() == make_sample()


def test_o4_sample_edition_only_the_date_differs_between_days() -> None:
    a = make_sample(date(2026, 12, 11))
    b = make_sample(date(2026, 12, 12))
    assert a["edition_date"] == "2026-12-11"
    assert b["edition_date"] == "2026-12-12"
    a_rest = {k: v for k, v in a.items() if k != "edition_date"}
    b_rest = {k: v for k, v in b.items() if k != "edition_date"}
    assert a_rest == b_rest


def test_o4_sample_edition_is_json_ready() -> None:
    edition = make_sample()
    assert json.loads(json.dumps(edition)) == edition


# --- O4-2: the sample-editions folder ------------------------------------------------------------


def test_o4_write_seven_ist_dates_from_now(tmp_path: Path) -> None:
    out = tmp_path / "editions"
    paths = preview.write_sample_editions(out, NOW_UTC)
    assert preview.SAMPLE_DAYS == 7
    assert [p.name for p in paths] == expected_names(NOW_IST_DATE, 7)
    assert edition_files(out) == expected_names(NOW_IST_DATE, 7)
    assert all(p.parent == out for p in paths)


def test_o4_write_first_date_is_ist_not_utc(tmp_path: Path) -> None:
    # 23:08 UTC on 10 Dec: the UTC date is 10 Dec, the IST date (the one the app shows) is 11 Dec.
    paths = preview.write_sample_editions(tmp_path / "e", NOW_UTC)
    assert paths[0].name == "2026-12-11.v1.json"
    assert paths[-1].name == "2026-12-17.v1.json"


def test_o4_write_same_instant_in_ist_gives_same_dates(tmp_path: Path) -> None:
    a = preview.write_sample_editions(tmp_path / "a", NOW_UTC)
    b = preview.write_sample_editions(tmp_path / "b", NOW_UTC.astimezone(IST))
    assert [p.name for p in a] == [p.name for p in b]


def test_o4_write_midday_utc_keeps_the_same_date(tmp_path: Path) -> None:
    paths = preview.write_sample_editions(tmp_path / "e", MIDDAY_UTC)
    assert [p.name for p in paths] == expected_names(date(2026, 12, 10), 7)


def test_o4_write_crosses_month_and_year(tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 2, 0, 0, tzinfo=UTC)  # 07:30 IST, 29 Dec
    paths = preview.write_sample_editions(tmp_path / "e", now)
    assert [p.name for p in paths] == [
        "2026-12-29.v1.json", "2026-12-30.v1.json", "2026-12-31.v1.json",
        "2027-01-01.v1.json", "2027-01-02.v1.json", "2027-01-03.v1.json", "2027-01-04.v1.json",
    ]


@pytest.mark.parametrize("days", [1, 3])
def test_o4_write_honours_days(tmp_path: Path, days: int) -> None:
    paths = preview.write_sample_editions(tmp_path / "e", NOW_UTC, days)
    assert [p.name for p in paths] == expected_names(NOW_IST_DATE, days)


def test_o4_write_file_holds_sample_edition_for_its_day(tmp_path: Path) -> None:
    paths = preview.write_sample_editions(tmp_path / "e", NOW_UTC)
    for i, p in enumerate(paths):
        day = NOW_IST_DATE + timedelta(days=i)
        body = json.loads(p.read_bytes().decode("utf-8"))
        assert body == preview.sample_edition(day, NOW_UTC)


def test_o4_write_every_file_passes_deploy_check(tmp_path: Path) -> None:
    out = tmp_path / "e"
    preview.write_sample_editions(out, NOW_UTC)
    found = deploy.find_editions(out)
    assert len(found) == 7
    for f in found:
        assert f.version == 1
        assert deploy.check_edition(f) == []


def test_o4_write_folder_is_accepted_by_deploy_dry_run(tmp_path: Path) -> None:
    app_dist = tmp_path / "dist"
    app_dist.mkdir()
    (app_dist / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    editions = tmp_path / "editions"
    preview.write_sample_editions(editions, NOW_UTC)
    code = deploy.main([
        "--app-dist", str(app_dist), "--editions", str(editions), "--out", str(tmp_path / "site"),
        "--project", "made-up-preview-proj", "--branch", preview.preview_branch(37), "--dry-run",
    ])
    assert code == deploy.EXIT_OK
    served = sorted(p.name for p in (tmp_path / "site" / deploy.SITE_EDITIONS_DIR).iterdir())
    assert served == [n.replace(".v1.json", ".json") for n in expected_names(NOW_IST_DATE, 7)]


def test_o4_write_creates_missing_folder(tmp_path: Path) -> None:
    out = tmp_path / "new"
    assert not out.exists()
    preview.write_sample_editions(out, NOW_UTC)
    assert out.is_dir()


def test_o4_write_accepts_existing_empty_folder(tmp_path: Path) -> None:
    out = tmp_path / "empty"
    out.mkdir()
    paths = preview.write_sample_editions(out, NOW_UTC)
    assert len(paths) == 7


def test_o4_write_refuses_non_empty_folder_and_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "full"
    out.mkdir()
    (out / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        preview.write_sample_editions(out, NOW_UTC)
    assert edition_files(out) == ["keep.txt"]
    assert (out / "keep.txt").read_text(encoding="utf-8") == "x"


def test_o4_write_refuses_a_file_in_place_of_the_folder(tmp_path: Path) -> None:
    out = tmp_path / "afile"
    out.write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        preview.write_sample_editions(out, NOW_UTC)
    assert out.read_text(encoding="utf-8") == "x"


@pytest.mark.parametrize("days", [0, -1])
def test_o4_write_refuses_days_below_one_and_writes_nothing(tmp_path: Path, days: int) -> None:
    out = tmp_path / "e"
    with pytest.raises(ValueError):
        preview.write_sample_editions(out, NOW_UTC, days)
    assert not out.exists() or edition_files(out) == []


def test_o4_write_refuses_naive_now_and_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "e"
    with pytest.raises(ValueError):
        preview.write_sample_editions(out, NAIVE)
    assert not out.exists() or edition_files(out) == []


# --- CLI -----------------------------------------------------------------------------------------


def test_o4_cli_branch_prints_only_the_name() -> None:
    code, out, _ = run_main(["branch", "--pr", "37"])
    assert code == preview.EXIT_OK == 0
    assert out.splitlines() == ["pr-37"]


@pytest.mark.parametrize("bad", ["0", "-3", "abc", "1.5", "", "main", "0x25"])
def test_o4_cli_branch_bad_number_exits_2_and_prints_no_name(bad: str) -> None:
    code, out, _ = run_main(["branch", "--pr", bad])
    assert code == preview.EXIT_USAGE == 2
    assert out.strip() == ""


def test_o4_cli_branch_too_long_number_exits_2() -> None:
    digits = preview.MAX_BRANCH_CHARS - len(preview.PREVIEW_BRANCH_PREFIX)
    code, out, _ = run_main(["branch", "--pr", str(10**digits)])
    assert code == 2
    assert out.strip() == ""


def test_o4_cli_branch_missing_pr_exits_2() -> None:
    code, out, _ = run_main(["branch"])
    assert code == 2
    assert out.strip() == ""


def test_o4_cli_unknown_command_exits_2() -> None:
    code, _, _ = run_main(["deploy-production"])
    assert code == 2


def test_o4_cli_sample_editions_writes_seven_and_prints_the_folder(tmp_path: Path) -> None:
    out_dir = tmp_path / "editions"
    code, out, _ = run_main(["sample-editions", "--now", NOW_ARG, "--out", str(out_dir)])
    assert code == 0
    lines = out.splitlines()
    assert len(lines) == 1
    assert Path(lines[0]).resolve() == out_dir.resolve()
    assert edition_files(out_dir) == expected_names(NOW_IST_DATE, 7)


def test_o4_cli_sample_editions_honours_days(tmp_path: Path) -> None:
    out_dir = tmp_path / "editions"
    code, _, _ = run_main(["sample-editions", "--now", NOW_ARG, "--out", str(out_dir), "--days", "3"])
    assert code == 0
    assert edition_files(out_dir) == expected_names(NOW_IST_DATE, 3)


def test_o4_cli_sample_editions_content_matches_library(tmp_path: Path) -> None:
    out_dir = tmp_path / "editions"
    code, _, _ = run_main(["sample-editions", "--now", NOW_ARG, "--out", str(out_dir)])
    assert code == 0
    first = json.loads((out_dir / "2026-12-11.v1.json").read_text(encoding="utf-8"))
    assert first == preview.sample_edition(NOW_IST_DATE, NOW_UTC)


@pytest.mark.parametrize(
    "extra",
    [
        ["--now", "2026-12-10T23:08:00"],  # no offset
        ["--now", "yesterday"],
        ["--now", NOW_ARG, "--days", "0"],
        ["--now", NOW_ARG, "--days", "seven"],
        [],  # no --now
    ],
    ids=["naive-now", "garbage-now", "days-0", "days-word", "no-now"],
)
def test_o4_cli_sample_editions_bad_arguments_exit_2_and_write_nothing(tmp_path: Path, extra: list[str]) -> None:
    out_dir = tmp_path / "editions"
    code, out, _ = run_main(["sample-editions", "--out", str(out_dir), *extra])
    assert code == 2
    assert out.strip() == ""
    assert not out_dir.exists() or edition_files(out_dir) == []


def test_o4_cli_sample_editions_non_empty_out_exits_2_and_writes_nothing(tmp_path: Path) -> None:
    out_dir = tmp_path / "editions"
    out_dir.mkdir()
    (out_dir / "keep.txt").write_text("x", encoding="utf-8")
    code, out, _ = run_main(["sample-editions", "--now", NOW_ARG, "--out", str(out_dir)])
    assert code == 2
    assert out.strip() == ""
    assert edition_files(out_dir) == ["keep.txt"]


def run_module(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pipeline.preview", *args],
        cwd=cwd, capture_output=True, text=True, timeout=60, check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO)},
    )


def test_o4_cli_module_branch_as_the_workflow_calls_it(tmp_path: Path) -> None:
    # preview.yml: BRANCH="$(python -m pipeline.preview branch --pr "$PR_NUMBER")"
    proc = run_module(["branch", "--pr", "37"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "pr-37\n"


def test_o4_cli_module_sample_editions_as_the_workflow_calls_it(tmp_path: Path) -> None:
    out_dir = tmp_path / "editions"
    proc = run_module(["sample-editions", "--now", NOW_ARG, "--out", str(out_dir)], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert edition_files(out_dir) == expected_names(NOW_IST_DATE, 7)


def test_o4_cli_module_bad_pr_exits_2(tmp_path: Path) -> None:
    proc = run_module(["branch", "--pr", "main"], tmp_path)
    assert proc.returncode == 2
    assert proc.stdout.strip() == ""

