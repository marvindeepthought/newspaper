"""O5 dev-run spend in the month cap: the GitHub fetch side (docs/issues.md O5, criterion "Unit: the
meter's month total includes dev artifacts' cost.jsonl (read via the API in the job)"; TDD section 7
"Budget enforcement" step 2; contract: pipeline/devcost.py's module docstring and signatures).

Black-box from the contract. Every GitHub call goes to `FakeGitHub`, an in-memory `GitHubHTTP` that
maps the contract's paths to canned JSON and zip bytes, so no test opens a socket (pytest-socket is
on for the session). Fixed clock, synthetic cost rows only, no article text.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import devcost
from pipeline.devcost import (
    COST_ARTIFACT_PREFIX,
    MAX_ARTIFACT_BYTES,
    MAX_PAGES,
    PER_PAGE,
    DevArtifact,
    DevCostError,
)

UTC = timezone.utc  # noqa: UP017
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 10, 23, 30, tzinfo=UTC)  # 05:00 IST on 11 Dec
REPO = "example-owner/example-repo"
RUNS_PATH = f"/repos/{REPO}/actions/workflows/dev-run.yml/runs"
ARTIFACTS_PATH = re.compile(rf"/repos/{re.escape(REPO)}/actions/runs/(\d+)/artifacts")
ZIP_PATH = re.compile(rf"/repos/{re.escape(REPO)}/actions/artifacts/(\d+)/zip")
GITHUB_DEFAULT_PER_PAGE = 30


# ---------------------------------------------------------------- fakes and helpers


def cost_line(usd: Any, at: str = "2026-12-05T00:30:00+00:00", stage: str = "score") -> str:
    return json.dumps(
        {
            "stage": stage,
            "prompt_version": "score_v1",
            "model": "claude-haiku-5-5",
            "input_tokens": 1,
            "output_tokens": 1,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "usd": usd,
            "request_id": "req_fixture",
            "at": at,
        }
    )


def cost_bytes(*lines: str) -> bytes:
    return "".join(line + "\n" for line in lines).encode()


def make_zip(members: Mapping[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def run(run_id: int, status: str = "completed", conclusion: str | None = "success") -> dict[str, Any]:
    return {
        "id": run_id,
        "name": "dev-run",
        "status": status,
        "conclusion": conclusion,
        "run_attempt": 1,
        "created_at": "2026-12-05T00:00:00Z",
    }


def artifact(artifact_id: int, name: str, size: int = 100, expired: bool = False) -> dict[str, Any]:
    return {"id": artifact_id, "name": name, "expired": expired, "size_in_bytes": size}


class FakeGitHub:
    """`GitHubHTTP` over canned data. Pages by the request's own `page` and `per_page` (GitHub's
    default 30 when absent), so a client that skips `per_page=100` under-fetches and is caught."""

    def __init__(
        self,
        runs: list[dict[str, Any]] | None = None,
        artifacts: dict[int, list[dict[str, Any]]] | None = None,
        zips: dict[int, bytes] | None = None,
        endless_runs: bool = False,
        endless_artifacts: bool = False,
    ) -> None:
        self.runs = runs or []
        self.artifacts = artifacts or {}
        self.zips = zips or {}
        self.endless_runs = endless_runs
        self.endless_artifacts = endless_artifacts
        self.json_calls: list[tuple[str, dict[str, str]]] = []
        self.byte_calls: list[str] = []

    def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
        self.json_calls.append((path, dict(params)))
        page = int(params.get("page", "1"))
        per = int(params.get("per_page", str(GITHUB_DEFAULT_PER_PAGE)))
        if page > 50:
            raise AssertionError("client kept paging far past MAX_PAGES")
        if path == RUNS_PATH:
            if self.endless_runs:
                return {"total_count": 10**6, "workflow_runs": [run(page * 1000 + i) for i in range(per)]}
            return {"total_count": len(self.runs), "workflow_runs": self.runs[(page - 1) * per : page * per]}
        found = ARTIFACTS_PATH.fullmatch(path)
        if found:
            if self.endless_artifacts:
                items = [artifact(page * 1000 + i, f"{COST_ARTIFACT_PREFIX}-{i}") for i in range(per)]
                return {"total_count": 10**6, "artifacts": items}
            items = self.artifacts.get(int(found.group(1)), [])
            return {"total_count": len(items), "artifacts": items[(page - 1) * per : page * per]}
        raise AssertionError(f"unexpected GET {path} {dict(params)}")

    def get_bytes(self, path: str) -> bytes:
        self.byte_calls.append(path)
        found = ZIP_PATH.fullmatch(path)
        if not found or int(found.group(1)) not in self.zips:
            raise AssertionError(f"unexpected download {path}")
        return self.zips[int(found.group(1))]

    def json_paths(self, path: str) -> list[dict[str, str]]:
        return [params for p, params in self.json_calls if p == path]


def one_run_fake(members: Mapping[str, bytes], run_id: int = 501, artifact_id: int = 9001) -> FakeGitHub:
    data = make_zip(members)
    return FakeGitHub(
        runs=[run(run_id)],
        artifacts={run_id: [artifact(artifact_id, f"{COST_ARTIFACT_PREFIX}-1", size=len(data))]},
        zips={artifact_id: data},
    )


def nothing_written(out: Path) -> bool:
    return not out.exists() or not any(out.rglob("*"))


def dev_artifact(artifact_id: int = 9001, size: int = 100, expired: bool = False, run_id: int = 501) -> DevArtifact:
    return DevArtifact(
        run_id=run_id, artifact_id=artifact_id, name=f"{COST_ARTIFACT_PREFIX}-1", expired=expired, size_in_bytes=size
    )


# ---------------------------------------------------------------- criterion: month window


def test_month_window_month_start_is_midnight_utc_on_the_first() -> None:
    assert devcost.month_start(NOW) == datetime(2026, 12, 1, tzinfo=UTC)


def test_month_window_month_start_uses_the_utc_month_of_an_ist_time() -> None:
    """03:00 IST on 1 Dec is 21:30 UTC on 30 Nov: the month is November."""
    start = devcost.month_start(datetime(2026, 12, 1, 3, 0, tzinfo=IST))
    assert start == datetime(2026, 11, 1, tzinfo=UTC)
    assert start.utcoffset() == timedelta(0)


def test_month_window_month_start_refuses_a_naive_time() -> None:
    with pytest.raises(ValueError):
        devcost.month_start(datetime(2026, 12, 10, 23, 30))


@pytest.mark.parametrize(
    ("now", "since"),
    [
        (NOW, date(2026, 10, 31)),
        (datetime(2027, 1, 5, 1, 0, tzinfo=UTC), date(2026, 12, 1)),
        (datetime(2027, 3, 1, 0, 0, tzinfo=UTC), date(2027, 1, 29)),
        (datetime(2026, 12, 1, 3, 0, tzinfo=IST), date(2026, 10, 1)),
    ],
    ids=["mid-december", "january", "march-first", "ist-1-dec-is-november"],
)
def test_month_window_runs_since_is_31_days_before_the_month(now: datetime, since: date) -> None:
    """Review of PR 106: runs are listed by creation date, but a run created last month can be re-run this
    month (GitHub allows a re-run up to 30 days after the run), and its new `dev-cost-<attempt>` artifact
    holds this month's rows. 30 days, plus a day for a re-run that starts late on the last allowed day and
    settles after midnight, is 31 days before the first of the month. Rows outside the month are still
    dropped by their own `at` (month_usd)."""
    assert devcost.runs_since(now) == since


def test_month_window_lookback_covers_the_30_day_rerun_window() -> None:
    assert devcost.LOOKBACK >= timedelta(days=31)


def test_month_window_run_listing_asks_for_runs_created_since_the_lookback_date() -> None:
    fake = FakeGitHub(runs=[run(7)])
    devcost.list_dev_runs(fake, REPO, NOW)
    [params] = fake.json_paths(RUNS_PATH)
    assert params["created"] == ">=2026-10-31"
    assert params["per_page"] == str(PER_PAGE) == "100"
    assert params["page"] == "1"


# ---------------------------------------------------------------- criterion: paging


def test_paging_runs_reads_pages_until_one_has_fewer_than_100() -> None:
    fake = FakeGitHub(runs=[run(i) for i in range(1, 251)])
    assert devcost.list_dev_runs(fake, REPO, NOW) == list(range(1, 251))
    assert [p["page"] for p in fake.json_paths(RUNS_PATH)] == ["1", "2", "3"]


def test_paging_runs_exactly_100_reads_the_empty_second_page() -> None:
    fake = FakeGitHub(runs=[run(i) for i in range(1, 101)])
    assert devcost.list_dev_runs(fake, REPO, NOW) == list(range(1, 101))
    assert [p["page"] for p in fake.json_paths(RUNS_PATH)] == ["1", "2"]


def test_paging_runs_are_deduplicated_by_id_and_ascending() -> None:
    """A run started while paging shifts the list: GitHub then repeats a run on the next page."""
    runs = [run(i) for i in range(300, 200, -1)] + [run(300), run(150)]  # newest first, as GitHub lists them
    fake = FakeGitHub(runs=runs)
    assert devcost.list_dev_runs(fake, REPO, NOW) == [150, *range(201, 301)]


def test_paging_runs_no_runs_is_an_empty_list() -> None:
    assert devcost.list_dev_runs(FakeGitHub(), REPO, NOW) == []


def test_paging_runs_exactly_max_pages_is_allowed() -> None:
    count = (MAX_PAGES - 1) * PER_PAGE + 1
    fake = FakeGitHub(runs=[run(i) for i in range(1, count + 1)])
    assert len(devcost.list_dev_runs(fake, REPO, NOW)) == count


def test_paging_artifacts_read_every_page_and_deduplicate_by_id() -> None:
    items = [artifact(i, f"{COST_ARTIFACT_PREFIX}-{i}") for i in range(1, 131)] + [artifact(5, "dev-cost-5")]
    fake = FakeGitHub(artifacts={42: items})
    got = devcost.list_cost_artifacts(fake, REPO, 42)
    assert [a.artifact_id for a in got] == list(range(1, 131))
    calls = fake.json_paths(f"/repos/{REPO}/actions/runs/42/artifacts")
    assert [p["page"] for p in calls] == ["1", "2"]
    assert all(p["per_page"] == "100" for p in calls)


# ---------------------------------------------------------------- criterion: fail closed, too many pages


def test_fail_closed_too_many_run_pages_raises() -> None:
    fake = FakeGitHub(endless_runs=True)
    with pytest.raises(DevCostError):
        devcost.list_dev_runs(fake, REPO, NOW)
    assert len(fake.json_paths(RUNS_PATH)) <= MAX_PAGES + 1


def test_fail_closed_too_many_artifact_pages_raises() -> None:
    fake = FakeGitHub(endless_artifacts=True)
    with pytest.raises(DevCostError):
        devcost.list_cost_artifacts(fake, REPO, 42)
    assert len(fake.json_paths(f"/repos/{REPO}/actions/runs/42/artifacts")) <= MAX_PAGES + 1


def test_fail_closed_too_many_pages_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(FakeGitHub(endless_runs=True), REPO, NOW, out)
    assert nothing_written(out)


# ---------------------------------------------------------------- criterion: dev-cost name filtering


def test_name_filter_only_dev_cost_artifacts_are_listed() -> None:
    items = [
        artifact(11, "dev-cost-1", size=321),
        artifact(12, "dev-run-1"),
        artifact(13, "dev-recordings-1"),
        artifact(14, "cost"),
        artifact(15, "edition-dev-cost-1"),
    ]
    got = devcost.list_cost_artifacts(FakeGitHub(artifacts={42: items}), REPO, 42)
    assert got == [DevArtifact(run_id=42, artifact_id=11, name="dev-cost-1", expired=False, size_in_bytes=321)]


def test_name_filter_listing_is_ascending_by_id_and_keeps_expired_ones() -> None:
    items = [artifact(30, "dev-cost-2", expired=True), artifact(20, "dev-cost-1")]
    got = devcost.list_cost_artifacts(FakeGitHub(artifacts={42: items}), REPO, 42)
    assert [(a.artifact_id, a.expired) for a in got] == [(20, False), (30, True)]


def test_name_filter_fetch_downloads_only_cost_artifacts(tmp_path: Path) -> None:
    cost_zip = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    fake = FakeGitHub(
        runs=[run(42)],
        artifacts={
            42: [
                artifact(11, "dev-cost-1", size=len(cost_zip)),
                artifact(12, "dev-run-1"),
                artifact(13, "dev-recordings-1"),
            ]
        },
        zips={11: cost_zip},
    )
    devcost.fetch_dev_costs(fake, REPO, NOW, tmp_path / "out")
    assert fake.byte_calls == [f"/repos/{REPO}/actions/artifacts/11/zip"]


# ---------------------------------------------------------------- criterion: every attempt and every run counted


def test_every_attempt_each_dev_cost_attempt_of_a_rerun_is_fetched(tmp_path: Path) -> None:
    first = cost_bytes(cost_line(0.1))
    second = cost_bytes(cost_line(0.2), cost_line(0.05))
    z1, z2 = make_zip({"cost.jsonl": first}), make_zip({"cost.jsonl": second})
    fake = FakeGitHub(
        runs=[run(42)],
        artifacts={42: [artifact(71, "dev-cost-1", len(z1)), artifact(72, "dev-cost-2", len(z2))]},
        zips={71: z1, 72: z2},
    )
    out = tmp_path / "dev-costs"
    written = devcost.fetch_dev_costs(fake, REPO, NOW, out)
    assert written == [out / "42-71" / "cost.jsonl", out / "42-72" / "cost.jsonl"]
    assert (out / "42-71" / "cost.jsonl").read_bytes() == first
    assert (out / "42-72" / "cost.jsonl").read_bytes() == second


@pytest.mark.parametrize(
    ("status", "conclusion"),
    [
        ("completed", "success"),
        ("completed", "failure"),
        ("completed", "cancelled"),
        ("completed", "timed_out"),
        ("in_progress", None),
        ("queued", None),
    ],
)
def test_every_attempt_runs_of_any_status_are_listed(status: str, conclusion: str | None) -> None:
    fake = FakeGitHub(runs=[run(5, status, conclusion), run(6)])
    assert devcost.list_dev_runs(fake, REPO, NOW) == [5, 6]


def test_every_attempt_failed_and_cancelled_runs_cost_files_are_fetched(tmp_path: Path) -> None:
    zips = {900 + i: make_zip({"cost.jsonl": cost_bytes(cost_line(0.01 * (i + 1)))}) for i in range(3)}
    runs = [run(1, "completed", "failure"), run(2, "completed", "cancelled"), run(3, "completed", "timed_out")]
    fake = FakeGitHub(
        runs=runs,
        artifacts={i + 1: [artifact(900 + i, "dev-cost-1", len(zips[900 + i]))] for i in range(3)},
        zips=zips,
    )
    out = tmp_path / "dev-costs"
    written = devcost.fetch_dev_costs(fake, REPO, NOW, out)
    assert written == [out / "1-900" / "cost.jsonl", out / "2-901" / "cost.jsonl", out / "3-902" / "cost.jsonl"]


def test_every_attempt_a_run_without_a_cost_artifact_is_fine(tmp_path: Path) -> None:
    """The run doing the fetching (and one that failed before any call) has no dev-cost artifact."""
    z = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    fake = FakeGitHub(
        runs=[run(1), run(2, "in_progress", None)],
        artifacts={1: [artifact(10, "dev-cost-1", len(z))], 2: []},
        zips={10: z},
    )
    out = tmp_path / "dev-costs"
    assert devcost.fetch_dev_costs(fake, REPO, NOW, out) == [out / "1-10" / "cost.jsonl"]


def test_every_attempt_no_runs_writes_nothing_and_returns_empty(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    assert devcost.fetch_dev_costs(FakeGitHub(), REPO, NOW, out) == []
    assert nothing_written(out)


# ---------------------------------------------------------------- criterion: zip parsing


def test_zip_parsing_returns_every_cost_jsonl_at_any_depth_and_ignores_other_members() -> None:
    top = cost_bytes(cost_line(0.1))
    nested = cost_bytes(cost_line(0.2, stage="summarise"))
    data = make_zip({"cost.jsonl": top, "eval/cost.jsonl": nested, "log.jsonl": b"{}\n", "summary.txt": b"ok\n"})
    fake = FakeGitHub(zips={9001: data})
    got = devcost.read_cost_artifact(fake, REPO, dev_artifact(size=len(data)))
    assert got == {"cost.jsonl": top, "eval/cost.jsonl": nested}
    assert fake.byte_calls == [f"/repos/{REPO}/actions/artifacts/9001/zip"]


def test_zip_parsing_fetch_writes_each_member_byte_for_byte_under_run_and_artifact(tmp_path: Path) -> None:
    top = cost_bytes(cost_line(0.1), "", cost_line(0.25, at="2026-12-09T23:59:59+00:00"))
    nested = cost_bytes(cost_line(0.2))
    out = tmp_path / "dev-costs"
    written = devcost.fetch_dev_costs(one_run_fake({"cost.jsonl": top, "eval/cost.jsonl": nested}), REPO, NOW, out)
    assert written == [out / "501-9001" / "cost.jsonl", out / "501-9001" / "eval" / "cost.jsonl"]
    assert (out / "501-9001" / "cost.jsonl").read_bytes() == top
    assert (out / "501-9001" / "eval" / "cost.jsonl").read_bytes() == nested
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "501-9001/cost.jsonl",
        "501-9001/eval/cost.jsonl",
    ]


def test_zip_parsing_fetch_into_an_existing_empty_folder_is_allowed(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    out.mkdir()
    assert devcost.fetch_dev_costs(one_run_fake({"cost.jsonl": cost_bytes(cost_line(0.1))}), REPO, NOW, out) == [
        out / "501-9001" / "cost.jsonl"
    ]


def test_zip_parsing_fetch_into_a_non_empty_folder_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    out.mkdir()
    (out / "stale.txt").write_text("left over\n")
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(one_run_fake({"cost.jsonl": cost_bytes(cost_line(0.1))}), REPO, NOW, out)
    assert sorted(p.name for p in out.iterdir()) == ["stale.txt"]


# ---------------------------------------------------------------- criterion: fail closed, bad zip


def test_fail_closed_bytes_that_are_not_a_zip_raise() -> None:
    fake = FakeGitHub(zips={9001: b"this is not a zip file"})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(fake, REPO, dev_artifact(size=22))


def test_fail_closed_a_zip_without_cost_jsonl_raises() -> None:
    data = make_zip({"log.jsonl": b"{}\n", "costs.jsonl": cost_bytes(cost_line(0.1))})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: data}), REPO, dev_artifact(size=len(data)))


@pytest.mark.parametrize("name", ["../cost.jsonl", "a/../../cost.jsonl", "/abs/cost.jsonl"])
def test_fail_closed_a_member_path_that_escapes_raises(name: str) -> None:
    data = make_zip({name: cost_bytes(cost_line(0.1))})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: data}), REPO, dev_artifact(size=len(data)))


def test_fail_closed_bad_zip_in_a_later_artifact_leaves_nothing_readable(tmp_path: Path) -> None:
    good = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    fake = FakeGitHub(
        runs=[run(1), run(2)],
        artifacts={1: [artifact(10, "dev-cost-1", len(good))], 2: [artifact(20, "dev-cost-1", 9)]},
        zips={10: good, 20: b"not a zip"},
    )
    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(fake, REPO, NOW, out)
    assert nothing_written(out), "out is written only after every artifact is read and checked"


# ---------------------------------------------------------------- criterion: fail closed, expired artifact


def test_fail_closed_expired_artifact_raises() -> None:
    data = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: data}), REPO, dev_artifact(size=len(data), expired=True))


def test_fail_closed_expired_artifact_in_the_listing_fails_the_fetch(tmp_path: Path) -> None:
    good = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    fake = FakeGitHub(
        runs=[run(1), run(2)],
        artifacts={1: [artifact(10, "dev-cost-1", len(good))], 2: [artifact(20, "dev-cost-1", len(good), True)]},
        zips={10: good, 20: good},
    )
    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(fake, REPO, NOW, out)
    assert nothing_written(out)


# ---------------------------------------------------------------- criterion: fail closed, oversized file


def test_fail_closed_oversized_by_listed_size_raises() -> None:
    data = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: data}), REPO, dev_artifact(size=MAX_ARTIFACT_BYTES + 1))


def test_fail_closed_oversized_by_bytes_received_raises() -> None:
    """The listing says small, the download is not: the bytes received are checked too."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("cost.jsonl", cost_bytes(cost_line(0.1)))
        z.writestr("pad.bin", b"\0" * (MAX_ARTIFACT_BYTES + 1))
    huge = buf.getvalue()
    assert len(huge) > MAX_ARTIFACT_BYTES and zipfile.is_zipfile(io.BytesIO(huge))
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: huge}), REPO, dev_artifact(size=200))


def test_fail_closed_oversized_artifact_fails_the_fetch(tmp_path: Path) -> None:
    data = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1))})
    fake = FakeGitHub(
        runs=[run(1)], artifacts={1: [artifact(10, "dev-cost-1", MAX_ARTIFACT_BYTES + 1)]}, zips={10: data}
    )
    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(fake, REPO, NOW, out)
    assert nothing_written(out)


def test_fail_closed_api_error_propagates_and_writes_nothing(tmp_path: Path) -> None:
    class Failing(FakeGitHub):
        def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
            if ARTIFACTS_PATH.fullmatch(path):
                raise DevCostError("GET artifacts: 502")
            return super().get_json(path, params)

    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(Failing(runs=[run(1)]), REPO, NOW, out)
    assert nothing_written(out)


# ---------------------------------------------------------------- criterion: strict rows


def test_strict_rows_parse_every_non_blank_line() -> None:
    data = cost_bytes(cost_line(0.1), "", "   ", cost_line(0.2, at="2026-12-09T23:00:00+00:00"))
    rows = devcost.parse_rows(data, "dev-costs/501-9001/cost.jsonl")
    assert [r.usd for r in rows] == [0.1, 0.2]
    assert rows[1].at == datetime(2026, 12, 9, 23, 0, tzinfo=UTC)


def test_strict_rows_empty_file_is_no_rows() -> None:
    assert devcost.parse_rows(b"", "w") == []


BAD_LINES = [
    pytest.param("{not json", id="not-json"),
    pytest.param(cost_line(-0.01), id="negative-usd"),
    pytest.param(cost_line(0.1).replace("0.1", "NaN"), id="nan-usd"),
    pytest.param(cost_line(0.1).replace("0.1", "Infinity"), id="inf-usd"),
    pytest.param(cost_line("0.1"), id="usd-as-string"),
    pytest.param(json.dumps({k: v for k, v in json.loads(cost_line(0.1)).items() if k != "at"}), id="missing-at"),
    pytest.param(json.dumps({**json.loads(cost_line(0.1)), "input_tokens": -1}), id="negative-tokens"),
    pytest.param(json.dumps({**json.loads(cost_line(0.1)), "stage": "nonsense"}), id="unknown-stage"),
]


@pytest.mark.parametrize("bad", BAD_LINES)
def test_strict_rows_one_bad_row_raises_naming_where_and_the_line(bad: str) -> None:
    where = "dev-costs/run-x/cost.jsonl"
    data = cost_bytes(cost_line(0.1), bad, cost_line(0.3))
    with pytest.raises(DevCostError) as info:
        devcost.parse_rows(data, where)
    message = str(info.value)
    assert where in message
    assert re.search(r"(?<!\d)2(?!\d)", message.replace(where, "")), f"line number 2 not named: {message}"


@pytest.mark.parametrize("bad", BAD_LINES)
def test_strict_rows_a_bad_row_in_an_artifact_is_never_skipped(bad: str) -> None:
    data = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1), bad)})
    with pytest.raises(DevCostError):
        devcost.read_cost_artifact(FakeGitHub(zips={9001: data}), REPO, dev_artifact(size=len(data)))


def test_strict_rows_a_bad_row_fails_the_fetch_and_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    with pytest.raises(DevCostError):
        devcost.fetch_dev_costs(one_run_fake({"cost.jsonl": cost_bytes(cost_line(-1))}), REPO, NOW, out)
    assert nothing_written(out)


# ---------------------------------------------------------------- criterion: the fetch CLI


def cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    http: Any,
    environ: Mapping[str, str] | None = None,
    now: str = "2026-12-11T05:00:00+05:30",
) -> tuple[int, list[str], list[str]]:
    env = {"GITHUB_REPOSITORY": REPO} if environ is None else environ
    code = devcost.main(["fetch", "--now", now, "--out", str(tmp_path / "dev-costs")], http=http, environ=env)
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err.splitlines()


def test_cli_fetch_prints_files_and_month_dev_usd(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Two files; $0.10 + $0.20 in December; the $5 row on 30 Nov (in the lookback) isn't December's."""
    z1 = make_zip({"cost.jsonl": cost_bytes(cost_line(0.1), cost_line(5.0, at="2026-11-30T22:00:00+00:00"))})
    z2 = make_zip({"cost.jsonl": cost_bytes(cost_line(0.2, at="2026-12-10T22:00:00+00:00"))})
    fake = FakeGitHub(
        runs=[run(1), run(2)],
        artifacts={1: [artifact(10, "dev-cost-1", len(z1))], 2: [artifact(20, "dev-cost-1", len(z2))]},
        zips={10: z1, 20: z2},
    )
    code, out, err = cli(tmp_path, capsys, fake)
    assert code == 0, err
    assert out == ["dev-costs 2 $0.3000"]
    assert (tmp_path / "dev-costs" / "1-10" / "cost.jsonl").exists()
    assert fake.json_paths(RUNS_PATH)[0]["created"] == ">=2026-10-31"


def test_cli_fetch_with_no_dev_runs_prints_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(tmp_path, capsys, FakeGitHub())
    assert (code, out) == (0, ["dev-costs 0 $0.0000"])


def test_cli_fetch_dev_cost_error_is_exit_1_with_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = cli(tmp_path, capsys, FakeGitHub(endless_runs=True))
    assert code == 1
    assert out == []
    assert len(err) == 1 and err[0].startswith("error: DevCostError: "), err


def test_cli_fetch_missing_repository_variable_is_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = cli(tmp_path, capsys, FakeGitHub(), environ={})
    assert code == 1
    assert len(err) == 1 and err[0].startswith("error: "), err


def test_cli_fetch_missing_token_without_a_client_is_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = cli(tmp_path, capsys, None, environ={"GITHUB_REPOSITORY": REPO})
    assert code == 1
    assert len(err) == 1 and err[0].startswith("error: "), err


def test_cli_fetch_now_without_an_offset_is_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = cli(tmp_path, capsys, FakeGitHub(), now="2026-12-11T05:00:00")
    assert code == 1
    assert len(err) == 1 and err[0].startswith("error: "), err


# -------------------------------------------------- criterion: re-runs of last month's runs (PR 106 review)


class CreatedFilterGitHub(FakeGitHub):
    """Like GitHub: the runs listing honours `created=>=YYYY-MM-DD` against each run's own `created_at`."""

    def get_json(self, path: str, params: Mapping[str, str]) -> Mapping[str, object]:
        if path != RUNS_PATH:
            return super().get_json(path, params)
        self.json_calls.append((path, dict(params)))
        since = params.get("created", "")
        assert since.startswith(">="), f"runs listed without a created>= filter: {dict(params)}"
        keep = [r for r in self.runs if str(r["created_at"])[:10] >= since[2:]]
        page, per = int(params.get("page", "1")), int(params.get("per_page", str(GITHUB_DEFAULT_PER_PAGE)))
        return {"total_count": len(keep), "workflow_runs": keep[(page - 1) * per : page * per]}


def created_run(run_id: int, created_at: str, attempt: int = 1) -> dict[str, Any]:
    return {**run(run_id), "created_at": created_at, "run_attempt": attempt, "updated_at": "2026-12-09T10:00:00Z"}


def rerun_fake() -> FakeGitHub:
    """Run 7 was created 11 Nov ($0.40 in November) and re-run on 9 Dec ($0.25 in December, attempt 2).
    Run 6 was created 20 Oct, too old to be re-run in December; its rows are October's."""
    first = make_zip({"cost.jsonl": cost_bytes(cost_line(0.4, at="2026-11-11T01:00:00+00:00"))})
    second = make_zip({"cost.jsonl": cost_bytes(cost_line(0.25, at="2026-12-09T10:00:00+00:00"))})
    old = make_zip({"cost.jsonl": cost_bytes(cost_line(3.0, at="2026-10-20T01:00:00+00:00"))})
    return CreatedFilterGitHub(
        runs=[created_run(7, "2026-11-11T00:55:00Z", attempt=2), created_run(6, "2026-10-20T00:55:00Z")],
        artifacts={
            7: [artifact(71, "dev-cost-1", len(first)), artifact(72, "dev-cost-2", len(second))],
            6: [artifact(61, "dev-cost-1", len(old))],
        },
        zips={71: first, 72: second, 61: old},
    )


def test_rerun_a_run_created_last_month_and_rerun_this_month_is_listed() -> None:
    assert devcost.list_dev_runs(rerun_fake(), REPO, NOW) == [7]


def test_rerun_last_months_run_has_its_new_attempt_fetched(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    written = devcost.fetch_dev_costs(rerun_fake(), REPO, NOW, out)
    assert out / "7-72" / "cost.jsonl" in written, written


def test_rerun_this_months_attempt_counts_and_last_months_rows_do_not(tmp_path: Path) -> None:
    out = tmp_path / "dev-costs"
    devcost.fetch_dev_costs(rerun_fake(), REPO, NOW, out)
    assert devcost.month_usd([out], NOW) == pytest.approx(0.25)


def test_rerun_cli_month_dev_usd_includes_the_rerun(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = cli(tmp_path, capsys, rerun_fake())
    assert code == 0, err
    assert out == ["dev-costs 2 $0.2500"]


def test_rerun_on_the_first_of_the_month_a_run_from_31_days_back_is_listed() -> None:
    """1 Dec 00:10 UTC: a run created 30 Oct can no longer be re-run, but one created 1 Nov 00:05 can (until
    1 Dec 00:05), and its re-run's rows are December's."""
    fake = CreatedFilterGitHub(
        runs=[created_run(9, "2026-11-01T00:05:00Z"), created_run(8, "2026-10-30T23:00:00Z")],
    )
    got = devcost.list_dev_runs(fake, REPO, datetime(2026, 12, 1, 0, 10, tzinfo=UTC))
    assert 9 in got
    assert 8 not in got
