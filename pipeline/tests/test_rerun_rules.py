"""P8 rerun rules the owner approved on 10 Dec (card "Allow two small CLI rules for P8 reruns?", answer
"Yes, both"), written from the card's two rules, pipeline/README.md and the P8 contract in
pipeline/run.py's module docstring only.

Rule 1, version from `--out`. A plain run (no `--rerun`) takes its version from the `--out` folder name
`v<n>` (n >= 1, as `version_of` reads it): `--out <runs>/<date>/v2/` is version 2, with artifact folder
`artifacts/<date>/v2/` and edition `<editions>/<date>.v2.json`. So a crashed rerun's v2 is resumed by
running again, without `--rerun`, with `--out .../v2/`, and the resume makes no call already paid for.
An `--out` not named `v<n>` (`latest`, `out`, `v0`, `v01`) keeps today's behaviour: version 1, run
folder `--out` itself (test_stages_contract's `--out <tmp>/out` relies on this).

Rule 2, date check. When the folder directly above `--out` is named as an ISO date `YYYY-MM-DD` (the
`<runs>/<YYYY-MM-DD>/v<n>/` layout) and `--now`'s IST date differs from it, the run is refused before
anything is written: `RerunError`, exit 1, an `error: RerunError: <message>` console line, no file
written anywhere (no `summary.txt`, no `v<n+1>/`, no artifact folder, nothing published).
Reading taken here (the card left plain runs to the test author): the check applies to a plain run
whose `--out` is named `v<n>` under a date folder too, with the same error type, because resuming
a crashed v2 with the wrong `--now` would otherwise write a second edition date into that day's
folder. A plain run whose `--out` is not named `v<n>` keeps today's behaviour, so it is not checked.
With no date-named folder above `--out` there is nothing to compare, and the run is not refused.

Fixtures are synthetic (pipeline/tests/test_orchestrate.py's `Fixture`): made-up words on a made-up
host, never fetched article text. No test opens a socket; every model reply is a recorded file.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from pipeline import run
from pipeline.__main__ import main, parser
from pipeline.tests.test_orchestrate import DATE, NOW, Fixture, errors, jsonl, snapshot, stage_calls

NEXT_DATE = "2026-12-12"
PREV_DATE = "2026-12-10"
NOW_UTC_FORM = "2026-12-10T23:37:00+00:00"  # 05:07 IST on 11 Dec: matches DATE although its UTC date is 10 Dec
NOW_NEXT_DAY = "2026-12-12T05:07:00+05:30"  # IST date 12 Dec
NOW_UTC_SAME_DAY_IST_NEXT = "2026-12-11T20:00:00+00:00"  # UTC date 11 Dec, but 01:30 IST on 12 Dec


# --- helpers ----------------------------------------------------------------------------------------


def run_folder(fx: Fixture, n: int, day: str = DATE) -> Path:
    return fx.tmp / "runs" / day / f"v{n}"


def artifacts(fx: Fixture, n: int, day: str = DATE) -> Path:
    return fx.tmp / "artifacts" / day / f"v{n}"


def edition(fx: Fixture, name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((fx.editions / name).read_text(encoding="utf-8"))
    return data


def argv(fx: Fixture, out: Path, *extra: str, now: str = NOW) -> list[str]:
    """fx.argv with `--now` replaced (fx.argv always passes the fixture's NOW)."""
    args = fx.argv(out, *extra)
    i = args.index("--now")
    args[i + 1] = now
    return args


def assert_refused(caplog: pytest.LogCaptureFixture, tmp_path: Path, before: dict[str, bytes]) -> None:
    assert snapshot(tmp_path) == before, "no file written anywhere"
    assert any(m.startswith("error: RerunError: ") for m in errors(caplog)), errors(caplog)


def crashed_rerun_v2(fx: Fixture, kill_after: str) -> None:
    """v1 published, then `--rerun` killed after `kill_after`: v2 exists, unfinished and unpublished."""
    assert main(fx.argv(fx.v1)) == 0
    fx.drop_cluster_and_score()
    assert main(fx.argv(fx.v1, "--rerun", "--kill-after", kill_after)) == 9
    assert fx.v2.is_dir()
    assert not (fx.v2 / "summary.txt").exists()
    assert fx.published() == [f"{DATE}.v1.json"]


# --- rule 1: a plain run's version comes from the --out folder name ---------------------------------------


@pytest.mark.parametrize("n", [1, 2, 12])
def test_rule1_context_plain_run_version_from_out_folder_name(tmp_path: Path, n: int) -> None:
    out = tmp_path / "runs" / DATE / f"v{n}"
    args = parser().parse_args(["run", "--now", NOW, "--feeds", str(tmp_path / "feeds"), "--out", str(out),
                                "--replies", str(tmp_path / "replies")])
    ctx = run.context(args)
    assert ctx.edition_version == n
    assert ctx.out_dir == out
    assert ctx.artifacts_dir == run.ARTIFACTS / DATE / f"v{n}"


def test_rule1_context_plain_run_out_with_trailing_slash(tmp_path: Path) -> None:
    out = tmp_path / "runs" / DATE / "v2"
    args = parser().parse_args(["run", "--now", NOW, "--feeds", str(tmp_path / "feeds"), "--out", str(out) + "/",
                                "--replies", str(tmp_path / "replies")])
    ctx = run.context(args)
    assert ctx.edition_version == 2
    assert ctx.artifacts_dir == run.ARTIFACTS / DATE / "v2"


@pytest.mark.parametrize("n", [1, 2, 12])
def test_rule1_plain_run_with_out_v_n_is_version_n_artifacts_and_edition_follow(tmp_path: Path, n: int) -> None:
    fx = Fixture(tmp_path)
    out = run_folder(fx, n)

    assert main(fx.argv(out)) == 0

    assert fx.published() == [f"{DATE}.v{n}.json"]
    published = edition(fx, f"{DATE}.v{n}.json")
    assert published["edition_version"] == n
    assert published["edition_date"] == DATE
    assert json.loads((out / "edition.json").read_text(encoding="utf-8"))["edition_version"] == n
    assert (out / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert (artifacts(fx, n) / "full_text.json").exists(), "full text in the version's own artifact folder"
    assert sorted(p.name for p in (tmp_path / "artifacts" / DATE).iterdir()) == [f"v{n}"]
    assert sorted(p.name for p in out.parent.iterdir()) == [f"v{n}"], "no other version folder"


def test_rule1_plain_run_v2_beside_a_finished_v1_leaves_v1(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    v1_files = snapshot(fx.v1)
    v1_edition = (fx.editions / f"{DATE}.v1.json").read_bytes()

    assert main(fx.argv(fx.v2)) == 0

    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert edition(fx, f"{DATE}.v2.json")["edition_version"] == 2
    assert (fx.editions / f"{DATE}.v1.json").read_bytes() == v1_edition
    assert snapshot(fx.v1) == v1_files


# --- rule 1: resuming a crashed rerun's v2 ----------------------------------------------------------------


def test_rule1_resume_crashed_rerun_v2_after_summarise_makes_no_call_and_publishes_v2(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    crashed_rerun_v2(fx, "summarise")
    v1_files = snapshot(fx.v1)
    v1_artifacts = snapshot(artifacts(fx, 1))
    v1_edition = (fx.editions / f"{DATE}.v1.json").read_bytes()
    paid = (fx.v2 / "cost.jsonl").read_bytes()
    assert sorted(stage_calls(fx.v2)) == ["summarise"] * 6
    for p in fx.replies.iterdir():
        p.unlink()  # any model call now fails
    dump = tmp_path / "dump"

    assert main(fx.argv(fx.v2, "--dump-requests", str(dump))) == 0

    assert (fx.v2 / "cost.jsonl").read_bytes() == paid, "no call already paid for is made again"
    assert list(dump.glob("*.json")) == [], "no request sent"
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert edition(fx, f"{DATE}.v2.json")["edition_version"] == 2
    assert (fx.editions / f"{DATE}.v1.json").read_bytes() == v1_edition
    assert (fx.v2 / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert snapshot(fx.v1) == v1_files, "nothing in v1/ is written"
    assert snapshot(artifacts(fx, 1)) == v1_artifacts
    assert sorted(p.name for p in fx.v1.parent.iterdir()) == ["v1", "v2"], "no v3"


def test_rule1_resume_crashed_rerun_v2_after_select_sends_only_summarise(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    crashed_rerun_v2(fx, "select")
    v1_files = snapshot(fx.v1)
    assert stage_calls(fx.v2) == []
    dump = tmp_path / "dump"

    assert main(fx.argv(fx.v2, "--dump-requests", str(dump))) == 0

    calls = stage_calls(fx.v2)
    assert sorted(calls) == ["summarise"] * 6, "no cluster or score call: v2's copied state is reused"
    assert sorted(p.name for p in dump.glob("*.json")) == sorted(f"summarise-{sid}.json" for sid in fx.ids)
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    published = edition(fx, f"{DATE}.v2.json")
    assert published["edition_version"] == 2
    assert sorted(s["id"] for s in published["stories"]) == sorted(fx.ids)
    assert (artifacts(fx, 2) / "full_text.json").exists(), "full text in v2's artifact folder"
    assert snapshot(fx.v1) == v1_files
    assert sorted(p.name for p in fx.v1.parent.iterdir()) == ["v1", "v2"]


def test_rule1_resume_crashed_rerun_v2_after_full_text_reuses_v2_artifact(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    crashed_rerun_v2(fx, "full_text")
    full_text = (artifacts(fx, 2) / "full_text.json").read_bytes()
    v1_artifacts = snapshot(artifacts(fx, 1))

    assert main(fx.argv(fx.v2)) == 0

    assert (artifacts(fx, 2) / "full_text.json").read_bytes() == full_text
    assert snapshot(artifacts(fx, 1)) == v1_artifacts, "v1's artifact folder is not the resumed run's"
    assert sorted(stage_calls(fx.v2)) == ["summarise"] * 6
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]


def test_rule1_resume_twice_after_publishing_v2_makes_no_call_and_keeps_the_file(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    crashed_rerun_v2(fx, "summarise")
    assert main(fx.argv(fx.v2)) == 0
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    published = (fx.editions / f"{DATE}.v2.json").read_bytes()
    paid = (fx.v2 / "cost.jsonl").read_bytes()
    for p in fx.replies.iterdir():
        p.unlink()

    assert main(fx.argv(fx.v2)) == 0

    assert (fx.editions / f"{DATE}.v2.json").read_bytes() == published
    assert (fx.v2 / "cost.jsonl").read_bytes() == paid
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]


# --- rule 1: an --out not named v<n> keeps today's behaviour ------------------------------------------------


@pytest.mark.parametrize("name", ["latest", "out", "v0", "v01"])
def test_rule1_context_out_not_named_v_n_is_version_1(tmp_path: Path, name: str) -> None:
    out = tmp_path / "runs" / DATE / name
    args = parser().parse_args(["run", "--now", NOW, "--feeds", str(tmp_path / "feeds"), "--out", str(out),
                                "--replies", str(tmp_path / "replies")])
    ctx = run.context(args)
    assert ctx.edition_version == 1
    assert ctx.out_dir == out
    assert ctx.artifacts_dir == run.ARTIFACTS / DATE / "v1"


@pytest.mark.parametrize("name", ["latest", "v0", "v01"])
def test_rule1_plain_run_out_not_named_v_n_is_version_1_in_out(tmp_path: Path, name: str) -> None:
    fx = Fixture(tmp_path)
    out = tmp_path / "runs" / DATE / name

    assert main(fx.argv(out)) == 0

    assert fx.published() == [f"{DATE}.v1.json"]
    assert edition(fx, f"{DATE}.v1.json")["edition_version"] == 1
    assert (out / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert (artifacts(fx, 1) / "full_text.json").exists()
    assert sorted(p.name for p in out.parent.iterdir()) == [name], "no v<n> folder made"


def test_rule1_plain_run_out_not_under_a_date_folder_is_version_1_and_not_refused(tmp_path: Path) -> None:
    # Like test_stages_contract's --out <tmp>/out: no date folder above it. One level deeper, so the
    # meter's month scan (<out>/../../) stays inside this test's tmp folder.
    fx = Fixture(tmp_path)
    out = tmp_path / "work" / "out"

    assert main(fx.argv(out)) == 0

    assert (out / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert fx.published() == [f"{DATE}.v1.json"]
    assert (artifacts(fx, 1) / "full_text.json").exists()


def test_rule1_plain_run_out_not_named_v_n_under_another_date_is_not_refused(tmp_path: Path) -> None:
    # Not named v<n>: today's behaviour, so no date check either.
    fx = Fixture(tmp_path)
    out = tmp_path / "runs" / PREV_DATE / "latest"

    assert main(fx.argv(out)) == 0

    assert fx.published() == [f"{DATE}.v1.json"]


def test_rule1_plain_run_v_n_not_under_a_date_folder_is_version_n(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    out = tmp_path / "work" / "v3"

    assert main(fx.argv(out)) == 0

    assert fx.published() == [f"{DATE}.v3.json"]
    assert edition(fx, f"{DATE}.v3.json")["edition_version"] == 3
    assert (artifacts(fx, 3) / "full_text.json").exists()


# --- rule 2: a rerun whose --now IST date differs from the date folder is refused -------------------------


@pytest.mark.parametrize("now", [NOW_NEXT_DAY, NOW_UTC_SAME_DAY_IST_NEXT, "2026-12-10T05:07:00+05:30"],
                         ids=["next-day", "utc-same-day-ist-next", "previous-day"])
def test_rule2_rerun_with_now_date_not_the_date_folder_is_refused_writing_nothing(
        tmp_path: Path, caplog: pytest.LogCaptureFixture, now: str) -> None:
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    fx.drop_cluster_and_score()
    before = snapshot(tmp_path)
    caplog.clear()
    caplog.set_level(logging.INFO)

    assert main(argv(fx, fx.v1, "--rerun", now=now)) == 1

    assert_refused(caplog, tmp_path, before)
    assert not fx.v2.exists(), "no v<n+1>"
    assert not artifacts(fx, 2).exists()
    assert not (fx.v1.parent.parent / NEXT_DATE).exists()
    assert sorted(p.name for p in fx.v1.parent.iterdir()) == ["v1"]
    assert fx.published() == [f"{DATE}.v1.json"]


@pytest.mark.parametrize("from_stage", ["fetch", "summarise"])
def test_rule2_rerun_with_from_and_a_date_mismatch_is_refused(
        tmp_path: Path, caplog: pytest.LogCaptureFixture, from_stage: str) -> None:
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    before = snapshot(tmp_path)
    caplog.clear()

    assert main(argv(fx, fx.v1, "--rerun", "--from", from_stage, now=NOW_NEXT_DAY)) == 1

    assert_refused(caplog, tmp_path, before)
    assert not fx.v2.exists()


def test_rule2_rerun_date_mismatch_raises_rerun_error_type(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # The console line names the exception type: RerunError, as for every other rerun planning error.
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    caplog.clear()
    assert main(argv(fx, fx.v1, "--rerun", now=NOW_NEXT_DAY)) == 1
    lines = [m for m in errors(caplog) if m.startswith("error: ")]
    assert lines and all(m.startswith("error: RerunError: ") for m in lines), lines


@pytest.mark.parametrize("now", [NOW, NOW_UTC_FORM, "2026-12-11T00:00:00+05:30", "2026-12-11T23:59:00+05:30"],
                         ids=["ist", "utc-form", "ist-midnight", "ist-last-minute"])
def test_rule2_rerun_with_matching_ist_date_passes(tmp_path: Path, now: str) -> None:
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    fx.drop_cluster_and_score()

    assert main(argv(fx, fx.v1, "--rerun", now=now)) == 0

    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert edition(fx, f"{DATE}.v2.json")["edition_version"] == 2


def test_rule2_rerun_not_under_a_date_folder_is_not_refused(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    v1 = tmp_path / "work" / "v1"
    assert main(fx.argv(v1)) == 0
    fx.drop_cluster_and_score()

    assert main(fx.argv(v1, "--rerun")) == 0

    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert (tmp_path / "work" / "v2" / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"


# --- rule 2, plain runs (reading taken here: yes, same check, same error type) ------------------------------


@pytest.mark.parametrize("n", [1, 2])
@pytest.mark.parametrize("now", [NOW_NEXT_DAY, NOW_UTC_SAME_DAY_IST_NEXT], ids=["next-day", "utc-same-day-ist-next"])
def test_rule2_plain_run_with_now_date_not_the_date_folder_is_refused_writing_nothing(
        tmp_path: Path, caplog: pytest.LogCaptureFixture, n: int, now: str) -> None:
    fx = Fixture(tmp_path)
    out = run_folder(fx, n)
    before = snapshot(tmp_path)
    caplog.set_level(logging.INFO)

    assert main(argv(fx, out, now=now)) == 1

    assert_refused(caplog, tmp_path, before)
    assert not out.exists(), "the run folder is not created"
    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "artifacts").exists()
    assert fx.published() == []


def test_rule2_resume_of_crashed_v2_with_the_wrong_date_is_refused_and_v2_untouched(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    fx = Fixture(tmp_path)
    crashed_rerun_v2(fx, "select")
    before = snapshot(tmp_path)
    caplog.clear()

    assert main(argv(fx, fx.v2, now=NOW_NEXT_DAY)) == 1

    assert_refused(caplog, tmp_path, before)
    assert not (fx.v2 / "summary.txt").exists(), "no summary.txt in v2"
    assert fx.published() == [f"{DATE}.v1.json"]


def test_rule2_plain_run_with_matching_ist_date_in_utc_form_passes(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)

    assert main(argv(fx, fx.v1, now=NOW_UTC_FORM)) == 0

    assert fx.published() == [f"{DATE}.v1.json"]
    assert (fx.v1 / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"


def test_rule2_plain_run_refusal_leaves_other_versions_and_editions(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # A finished v1 for 10 Dec, then a plain run into 10 Dec's v1 at 05:07 IST on 11 Dec: refused, nothing
    # written, so the 10 Dec folder never gets a second edition date.
    fx = Fixture(tmp_path)
    out = run_folder(fx, 1, PREV_DATE)
    out.mkdir(parents=True)
    (out / "summary.txt").write_text("ok 6 stories\n", encoding="utf-8")
    before = snapshot(tmp_path)
    caplog.clear()

    assert main(fx.argv(out)) == 1

    assert_refused(caplog, tmp_path, before)
    assert jsonl(out / "cost.jsonl") == []
