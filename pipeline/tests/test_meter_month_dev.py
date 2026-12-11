"""O5: the meter's month total includes dev artifacts' cost.jsonl (docs/issues.md O5, criterion
"Unit: the meter's month total includes dev artifacts' `cost.jsonl`"; TDD section 7 "Budget
enforcement" step 2; Locked 4 Dec: $15 a month). Contract: `devcost.month_usd` and
`Meter(extra_cost_roots=...)` (pipeline/devcost.py "How the total combines", pipeline/meter.py
"Caps").

Layout as in dev-run.yml: the run's own runs folder `dev/runs/`, the fetched artifacts `dev-costs/`
and the data branch's prod rows `data/runs/`. Fixed clock, synthetic rows, no network.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import devcost
from pipeline.meter import CostCapError, Meter, MeterError, ModelPrice, PriceTable, Rates

UTC = timezone.utc  # noqa: UP017
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 10, 23, 30, tzinfo=UTC)
HAIKU = "claude-haiku-5-5"
PRICES = PriceTable(
    source="https://platform.claude.com/docs/en/about-claude/pricing",
    fetched=date(2026, 12, 9),
    models={
        HAIKU: ModelPrice(
            standard=Rates(input=0.10, output=0.50, cache_write_5m=0.125, cache_write_1h=0.20, cache_read=0.01),
            long_context_above=100_000,
            long_context=Rates(input=0.50, output=2.50, cache_write_5m=0.625, cache_write_1h=1.00, cache_read=0.05),
        )
    },
)
# Worst case for 1,000 counted tokens and max_tokens M: 1,000 x $0.20/M (1h cache write) + M x $0.50/M.
WORST_0_3002 = 600_000  # $0.3002
WORST_0_6002 = 1_200_000  # $0.6002
SUMMARY = re.compile(r"cost-cap (run|month): \$(\d+\.\d{4}) \+ \$(\d+\.\d{4}) > \$(\d+\.\d{4})")


def cost_line(usd: float, at: str = "2026-12-05T00:30:00+00:00") -> str:
    return json.dumps(
        {
            "stage": "score",
            "prompt_version": "score_v1",
            "model": HAIKU,
            "input_tokens": 1,
            "output_tokens": 1,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "usd": usd,
            "request_id": "req_fixture",
            "at": at,
        }
    )


def write_costs(folder: Path, *lines: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "cost.jsonl"
    p.write_text("".join(line + "\n" for line in lines))
    return p


class FakeTransport:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def count_tokens(self, request: Mapping[str, object]) -> int:
        return 1_000

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        self.sent.append(reply_name)
        return {
            "content": [{"type": "text", "text": "{}"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1_000, "output_tokens": 200},
            "request_id": "req_t",
        }


def request(max_tokens: int) -> dict[str, Any]:
    return {
        "model": HAIKU,
        "max_tokens": max_tokens,
        "system": "You score clusters.",
        "messages": [{"role": "user", "content": "synthetic cluster list"}],
    }


class Layout:
    """dev-run.yml's folders under tmp: this run, earlier dev artifacts, the data branch's prod runs."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.runs = tmp / "dev" / "runs"
        self.out = self.runs / "2026-12-11" / "v1"
        self.out.mkdir(parents=True)
        self.dev_costs = tmp / "dev-costs"
        self.data_runs = tmp / "data" / "runs"

    def fill(self) -> Layout:
        """December (UTC): prod $9.00, dev $5.00, this run $0.25 = $14.25; plus rows that don't count."""
        write_costs(
            self.data_runs / "2026-12-01" / "v1",
            cost_line(4.0, "2026-12-01T00:30:00+00:00"),
            cost_line(7.0, "2026-12-01T05:20:00+05:30"),  # 23:50 UTC on 30 Nov
        )
        write_costs(self.data_runs / "2026-12-08" / "v2", cost_line(5.0, "2026-12-08T00:40:00+00:00"))
        write_costs(self.data_runs / "2026-11-20" / "v1", cost_line(8.0, "2026-11-20T00:30:00+00:00"))
        write_costs(
            self.dev_costs / "501-9001",
            cost_line(3.0, "2026-12-02T10:00:00+00:00"),
            cost_line(6.0, "2026-11-30T22:00:00+00:00"),  # lookback day: November
        )
        write_costs(self.dev_costs / "502-9002" / "eval", cost_line(2.0, "2026-12-09T12:00:00+00:00"))
        write_costs(self.out, cost_line(0.25, "2026-12-10T23:00:00+00:00"))
        return self

    def roots(self) -> list[Path]:
        return [self.runs, self.dev_costs, self.data_runs]

    def meter(
        self, transport: Any = None, clock: Callable[[], datetime] | None = None, extra: list[Path] | None = None
    ) -> Meter:
        return Meter(
            out_dir=self.out,
            prices=PRICES,
            transport=transport or FakeTransport(),
            clock=clock or (lambda: NOW),
            extra_cost_roots=[self.dev_costs, self.data_runs] if extra is None else extra,
        )


# ---------------------------------------------------------------- criterion: month_usd across roots


def test_month_usd_sums_this_run_dev_artifacts_and_prod_rows_in_the_utc_month(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert devcost.month_usd(lay.roots(), NOW) == pytest.approx(9.0 + 5.0 + 0.25)


def test_month_usd_uses_the_utc_month_of_now(tmp_path: Path) -> None:
    """03:00 IST on 1 Dec is 21:30 UTC on 30 Nov: November's rows are $7 + $8 + $6."""
    lay = Layout(tmp_path).fill()
    assert devcost.month_usd(lay.roots(), datetime(2026, 12, 1, 3, 0, tzinfo=IST)) == pytest.approx(21.0)


def test_month_usd_reads_cost_jsonl_at_any_depth(tmp_path: Path) -> None:
    write_costs(tmp_path / "a" / "b" / "c" / "d", cost_line(1.5))
    assert devcost.month_usd([tmp_path / "a"], NOW) == pytest.approx(1.5)


def test_month_usd_a_missing_root_counts_zero(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert devcost.month_usd([*lay.roots(), tmp_path / "nope"], NOW) == pytest.approx(14.25)
    assert devcost.month_usd([tmp_path / "nope"], NOW) == 0.0


def test_month_usd_no_roots_is_zero() -> None:
    assert devcost.month_usd([], NOW) == 0.0


# ---------------------------------------------------------------- criterion: each file counted once


def test_each_file_once_the_same_root_twice(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert devcost.month_usd([*lay.roots(), lay.dev_costs, lay.data_runs], NOW) == pytest.approx(14.25)


def test_each_file_once_a_root_inside_another(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert devcost.month_usd([lay.runs, tmp_path / "data", lay.data_runs, lay.dev_costs], NOW) == pytest.approx(14.25)


def test_each_file_once_the_same_folder_by_another_spelling(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    other = lay.dev_costs / ".." / "dev-costs" / "."
    assert devcost.month_usd([*lay.roots(), other], NOW) == pytest.approx(14.25)


def test_each_file_once_a_symlinked_root(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    link = tmp_path / "linked-dev-costs"
    link.symlink_to(lay.dev_costs, target_is_directory=True)
    assert devcost.month_usd([*lay.roots(), link], NOW) == pytest.approx(14.25)


def test_each_file_once_two_files_with_equal_rows_both_count(tmp_path: Path) -> None:
    """Counted once means per file, not per row: two attempts with identical rows are two charges."""
    write_costs(tmp_path / "dev-costs" / "1-10", cost_line(1.0))
    write_costs(tmp_path / "dev-costs" / "1-11", cost_line(1.0))
    assert devcost.month_usd([tmp_path / "dev-costs"], NOW) == pytest.approx(2.0)


def test_each_file_once_bad_row_in_any_root_raises(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    write_costs(lay.dev_costs / "503-9003", cost_line(1.0), "{not json")
    with pytest.raises(MeterError):
        devcost.month_usd(lay.roots(), NOW)


def test_each_file_once_negative_usd_in_an_extra_root_raises(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    write_costs(lay.data_runs / "2026-12-09" / "v1", cost_line(-1.0))
    with pytest.raises(MeterError):
        devcost.month_usd(lay.roots(), NOW)


# ---------------------------------------------------------------- criterion: Meter.month_spent with extra roots


def test_meter_month_spent_includes_extra_cost_roots(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert lay.meter().month_spent() == pytest.approx(14.25)


def test_meter_month_spent_with_only_the_dev_costs_root(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert lay.meter(extra=[lay.dev_costs]).month_spent() == pytest.approx(5.0 + 0.25)


def test_meter_month_spent_counts_its_own_runs_folder_once_when_also_given_as_extra(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert lay.meter(extra=[lay.runs, lay.dev_costs, lay.data_runs, lay.runs]).month_spent() == pytest.approx(14.25)


def test_meter_month_spent_missing_extra_root_counts_zero(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    assert lay.meter(extra=[tmp_path / "absent"]).month_spent() == pytest.approx(0.25)


def test_meter_month_spent_bad_row_in_an_extra_root_fails_closed(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    write_costs(lay.dev_costs / "504-9004", cost_line(0.5).replace('"usd": 0.5', '"usd": "0.5"'))
    with pytest.raises(MeterError):
        lay.meter().month_spent()


# ---------------------------------------------------------------- criterion: the $15 month cap is enforced


def test_cap_dev_spend_pushes_a_call_over_15_dollars_and_it_is_refused(tmp_path: Path) -> None:
    """$14.25 spent; a $0.6002 worst case would make $14.8502: allowed. Add $0.25 of dev rows: $14.50,
    and the same call makes $15.1002: refused, not sent, no row."""
    lay = Layout(tmp_path).fill()
    write_costs(lay.dev_costs / "505-9005", cost_line(0.25, "2026-12-10T20:00:00+00:00"))
    transport = FakeTransport()
    meter = lay.meter(transport=transport)
    with pytest.raises(CostCapError) as info:
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(WORST_0_6002))
    found = SUMMARY.fullmatch(str(info.value))
    assert found, str(info.value)
    assert (found.group(1), found.group(2), found.group(4)) == ("month", "14.5000", "15.0000")
    assert transport.sent == []
    assert (lay.out / "cost.jsonl").read_text().count("\n") == 1, "no row for the refused call"


def test_cap_the_same_call_within_15_dollars_proceeds(tmp_path: Path) -> None:
    lay = Layout(tmp_path).fill()
    transport = FakeTransport()
    lay.meter(transport=transport).call(
        stage="score", prompt_version="score_v1", reply_name="score-0", request=request(WORST_0_6002)
    )
    assert transport.sent == ["score-0"]


def test_cap_without_dev_rows_the_call_would_pass_so_dev_rows_decide(tmp_path: Path) -> None:
    """Prod $14.00 alone leaves room for $0.6002; dev's $0.50 in December closes it."""
    lay = Layout(tmp_path)
    write_costs(lay.data_runs / "2026-12-05" / "v1", cost_line(14.0))
    write_costs(lay.dev_costs / "1-10", cost_line(0.5, "2026-12-06T00:00:00+00:00"))
    with pytest.raises(CostCapError) as info:
        lay.meter().reserve("score", HAIKU, 1_000, WORST_0_6002)
    assert info.value.scope == "month"
    assert info.value.spent == pytest.approx(14.5)


def test_cap_open_reservations_count_with_dev_rows(tmp_path: Path) -> None:
    """Month: prod $9.00 + dev $5.25 = $14.25, with this run's own file empty, so three $0.3002
    reservations ($0.9006) stay under the $1 run cap (checked first) and only the month cap can trip."""
    lay = Layout(tmp_path).fill()
    (lay.out / "cost.jsonl").unlink()
    write_costs(lay.dev_costs / "506-9006", cost_line(0.25, "2026-12-10T23:00:00+00:00"))
    meter = lay.meter()
    assert meter.month_spent() == pytest.approx(14.25)
    assert meter.run_spent() == 0.0
    meter.reserve("score", HAIKU, 1_000, WORST_0_3002)  # 14.5502
    meter.reserve("score", HAIKU, 1_000, WORST_0_3002)  # 14.8504
    with pytest.raises(CostCapError) as info:
        meter.reserve("score", HAIKU, 1_000, WORST_0_3002)  # 15.1506
    assert info.value.scope == "month"


def test_cap_run_cap_still_counts_only_this_runs_file(tmp_path: Path) -> None:
    """Dev rows are month spend only: $0.50 of this run + $0.3002 stays under the $1 run cap even
    though the dev artifacts hold $0.90 this month."""
    lay = Layout(tmp_path)
    write_costs(lay.out, cost_line(0.5, "2026-12-10T22:00:00+00:00"))
    write_costs(lay.dev_costs / "1-10", cost_line(0.9, "2026-12-10T21:00:00+00:00"))
    transport = FakeTransport()
    meter = lay.meter(transport=transport)
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(WORST_0_3002))
    assert transport.sent == ["score-0"]
    assert meter.run_spent() == pytest.approx(0.5 + 1_000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)
