"""H5 cost meter, unit level (docs/issues.md H5; TDD section 7; contract: pipeline/meter.py).

Black-box from the issue's criteria and the stub's docstrings. Fixed clock, fixed zones, no
sleeps, no network (pytest-socket is on for the session, pyproject addopts). Model calls go to
an in-memory fake transport or RecordedTransport over hand-written replies; no article text.

Price arithmetic below uses config/prices.toml's Haiku 5.5 rates (USD per million tokens):
standard input 0.10, output 0.50, cache write 5m 0.125, cache write 1h 0.20, cache read 0.01;
over 100,000 prompt tokens the whole request pays input 0.50, output 2.50, cache write 5m 0.625,
cache write 1h 1.00, cache read 0.05.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import meter as m
from pipeline.meter import (
    ALLOWED_REQUEST_KEYS,
    MONTH_CAP_USD,
    REQUEST_TOKEN_CAP,
    RUN_CAP_USD,
    CostCapError,
    CostRow,
    Meter,
    MeterError,
    ModelPrice,
    PriceTable,
    Rates,
    RecordedTransport,
    RequestRefused,
    Usage,
)

UTC = timezone.utc  # noqa: UP017
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 9, 0, 30, tzinfo=UTC)  # 06:00 IST on 9 Dec
HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
REPO = Path(__file__).resolve().parents[2]
ROW_KEYS = [
    "stage",
    "prompt_version",
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "usd",
    "request_id",
    "at",
]

HAIKU_STD = Rates(input=0.10, output=0.50, cache_write_5m=0.125, cache_write_1h=0.20, cache_read=0.01)
HAIKU_LONG = Rates(input=0.50, output=2.50, cache_write_5m=0.625, cache_write_1h=1.00, cache_read=0.05)
SONNET_STD = Rates(input=2.00, output=10.00, cache_write_5m=2.50, cache_write_1h=4.00, cache_read=0.10)
PRICES = PriceTable(
    source="https://platform.claude.com/docs/en/about-claude/pricing",
    fetched=date(2026, 12, 9),
    models={
        HAIKU: ModelPrice(standard=HAIKU_STD, long_context_above=100_000, long_context=HAIKU_LONG),
        SONNET: ModelPrice(standard=SONNET_STD),
    },
)


def per_m(tokens: int, rate: float) -> float:
    return tokens * rate / 1_000_000


def haiku_worst(input_tokens: int, max_tokens: int) -> float:
    """worst_case_usd's contract for Haiku in the standard tier: highest input-side rate is 1h cache write."""
    return per_m(input_tokens, 0.20) + per_m(max_tokens, 0.50)


# Haiku, 1,000 counted input tokens, 600,000 max_tokens: $0.0002 + $0.30 = $0.3002 reserved.
BIG_MAX = 600_000
BIG_WORST = haiku_worst(1_000, BIG_MAX)


# ---------------------------------------------------------------- fakes and helpers


def fixed_clock(at: datetime = NOW) -> Callable[[], datetime]:
    return lambda: at


def usage(
    input_tokens: int = 1_000, output_tokens: int = 200, cache_read: int = 0, cache_creation: int = 0
) -> dict[str, Any]:
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_creation,
    }


def reply(use: Any = None, request_id: str | None = "req_test_1", omit_usage: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "content": [{"type": "text", "text": "{}"}],
        "stop_reason": "end_turn",
    }
    if not omit_usage:
        out["usage"] = usage() if use is None else use
    if request_id is not None:
        out["request_id"] = request_id
    return out


class FakeTransport:
    """Counts a fixed number of tokens and returns a canned reply; records every send."""

    def __init__(
        self,
        tokens: int = 1_000,
        replies: list[dict[str, Any]] | None = None,
        send_error: Exception | None = None,
    ) -> None:
        self.tokens = tokens
        self.replies = replies if replies is not None else [reply()]
        self.send_error = send_error
        self.counted: list[Mapping[str, object]] = []
        self.sent: list[tuple[Mapping[str, object], str]] = []

    def count_tokens(self, request: Mapping[str, object]) -> int:
        self.counted.append(request)
        return self.tokens

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        self.sent.append((request, reply_name))
        if self.send_error is not None:
            raise self.send_error
        return self.replies[min(len(self.sent), len(self.replies)) - 1]


def request(model: str = HAIKU, max_tokens: int = 1_000, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": "You score clusters.",
        "messages": [{"role": "user", "content": "synthetic cluster list"}],
    }
    out.update(extra)
    return out


def run_dir(tmp_path: Path, day: str = "2026-12-09", version: int = 1) -> Path:
    d = tmp_path / "runs" / day / f"v{version}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def make_meter(
    tmp_path: Path, transport: Any = None, clock: Callable[[], datetime] | None = None, out: Path | None = None
) -> tuple[Meter, Any]:
    t = transport if transport is not None else FakeTransport()
    meter = Meter(out_dir=out or run_dir(tmp_path), prices=PRICES, transport=t, clock=clock or fixed_clock())
    return meter, t


def cost_line(usd: Any, at: str = "2026-12-05T00:30:00+00:00", stage: str = "score") -> str:
    row = {
        "stage": stage,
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
    return json.dumps(row)


def write_costs(folder: Path, lines: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "cost.jsonl"
    p.write_text("".join(line + "\n" for line in lines))
    return p


def rows(out: Path) -> list[dict[str, Any]]:
    p = out / "cost.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def file_text(out: Path) -> str | None:
    p = out / "cost.jsonl"
    return p.read_text() if p.exists() else None


SUMMARY = re.compile(r"cost-cap (run|month): \$(\d+\.\d{4}) \+ \$(\d+\.\d{4}) > \$(\d+\.\d{4})")


def parse_cap(err: CostCapError) -> tuple[str, float, float, float]:
    match = SUMMARY.fullmatch(str(err))
    assert match, str(err)
    return match.group(1), float(match.group(2)), float(match.group(3)), float(match.group(4))


# ---------------------------------------------------------------- constants and error text


def test_caps_are_the_locked_values_and_the_meter_defaults_to_them(tmp_path: Path) -> None:
    """Locked 4 Dec: $1 a run, $15 a month; TDD section 7: 80K request cap and allowlisted options."""
    assert (RUN_CAP_USD, MONTH_CAP_USD, REQUEST_TOKEN_CAP) == (1.0, 15.0, 80_000)
    assert ALLOWED_REQUEST_KEYS == {"model", "max_tokens", "system", "messages", "output_config"}
    meter, _ = make_meter(tmp_path)
    with pytest.raises(CostCapError) as info:
        meter.reserve("score", HAIKU, 1_000, 2_200_000)  # $1.1002 worst case on its own
    assert parse_cap(info.value)[3] == 1.0


def test_cost_cap_error_text_is_the_summary_line() -> None:
    err = CostCapError("run", 1.0, 0.0213, 1.0)
    assert str(err) == "cost-cap run: $1.0000 + $0.0213 > $1.0000"
    assert isinstance(err, MeterError)


def test_cost_cap_error_text_month() -> None:
    assert str(CostCapError("month", 14.5, 0.6002, 15.0)) == "cost-cap month: $14.5000 + $0.6002 > $15.0000"


# ---------------------------------------------------------------- criterion: run cap (criterion 9, unit)


def test_run_cap_mocked_costs_reach_1_dollar_next_call_not_made(tmp_path: Path) -> None:
    """Mocked costs reach $1 mid-run -> the next call isn't made and a cost-cap error stops the run."""
    first = reply(usage(input_tokens=0, output_tokens=2_000_000))  # $1.00 at $0.50/M
    t = FakeTransport(replies=[first, reply()])
    meter, _ = make_meter(tmp_path, t)

    meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=request())
    assert meter.run_spent() == pytest.approx(1.0)

    with pytest.raises(CostCapError) as info:
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    scope, spent, reserved, cap = parse_cap(info.value)
    assert (scope, spent, cap) == ("run", 1.0, 1.0)
    assert reserved == pytest.approx(haiku_worst(1_000, 1_000), abs=5e-5)
    assert [name for _, name in t.sent] == ["cluster-0"], "the call after the cap is reached isn't sent"
    assert [r["stage"] for r in rows(meter_out(tmp_path))] == ["cluster"]


def meter_out(tmp_path: Path) -> Path:
    return run_dir(tmp_path)


def test_run_cap_counts_existing_cost_jsonl_of_this_run(tmp_path: Path) -> None:
    """A resumed run's spend so far is read from its own cost.jsonl."""
    out = run_dir(tmp_path)
    write_costs(out, [cost_line(0.6, at="2026-12-09T00:10:00+00:00"), cost_line(0.3, at="2026-12-09T00:11:00+00:00")])
    meter, t = make_meter(tmp_path)
    assert meter.run_spent() == pytest.approx(0.9)
    with pytest.raises(CostCapError) as info:
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=BIG_MAX))
    assert parse_cap(info.value)[0] == "run"
    assert t.sent == []


def test_run_cap_refusal_writes_nothing(tmp_path: Path) -> None:
    out = run_dir(tmp_path)
    write_costs(out, [cost_line(0.95, at="2026-12-09T00:10:00+00:00")])
    before = file_text(out)
    meter, t = make_meter(tmp_path)
    with pytest.raises(CostCapError):
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=BIG_MAX))
    assert t.sent == []
    assert file_text(out) == before


def test_run_spent_is_zero_without_cost_jsonl(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    assert meter.run_spent() == 0


def test_run_spent_ignores_other_runs(tmp_path: Path) -> None:
    write_costs(run_dir(tmp_path, "2026-12-08"), [cost_line(0.9, at="2026-12-08T00:30:00+00:00")])
    write_costs(run_dir(tmp_path, "2026-12-09", 2), [cost_line(0.9, at="2026-12-09T00:20:00+00:00")])
    meter, _ = make_meter(tmp_path)
    assert meter.run_spent() == 0


# ---------------------------------------------------------------- criterion: reservations


def test_reservation_is_worst_case_and_held_until_settled(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    r = meter.reserve("score", HAIKU, 1_000, BIG_MAX)
    assert (r.stage, r.model, r.input_tokens, r.max_tokens) == ("score", HAIKU, 1_000, BIG_MAX)
    assert r.usd == pytest.approx(BIG_WORST)
    r2 = meter.reserve("score", HAIKU, 1_000, BIG_MAX)
    assert r2.id != r.id


def test_two_reservations_that_together_pass_1_dollar_only_one_proceeds(tmp_path: Path) -> None:
    """Sequential form: the second open reservation would take spend past $1."""
    meter, _ = make_meter(tmp_path)
    max_tokens = 1_200_000  # $0.6002 each; two are $1.2004
    meter.reserve("summarise", HAIKU, 1_000, max_tokens)
    with pytest.raises(CostCapError) as info:
        meter.reserve("summarise", HAIKU, 1_000, max_tokens)
    scope, spent, reserved, cap = parse_cap(info.value)
    assert (scope, spent, cap) == ("run", 0.0, 1.0)
    assert reserved == pytest.approx(2 * haiku_worst(1_000, max_tokens), abs=5e-5)


def test_two_concurrent_reservations_that_together_pass_1_dollar_only_one_proceeds(tmp_path: Path) -> None:
    """Threaded form (TDD section 7: at most 2 calls in flight, reservations under a lock).

    Both threads finish counting tokens together (barrier); whichever reserves first holds its
    reservation inside `send` until the other has been refused, so the outcome is fixed."""
    max_tokens = 1_200_000
    barrier = threading.Barrier(2, timeout=10)
    other_done = threading.Event()

    class Racing(FakeTransport):
        def count_tokens(self, request: Mapping[str, object]) -> int:
            barrier.wait()
            return 1_000

        def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
            other_done.wait(timeout=10)
            return super().send(request, reply_name)

    t = Racing()
    meter, _ = make_meter(tmp_path, t)
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        try:
            meter.call(
                stage="summarise",
                prompt_version="summarise_v1",
                reply_name=f"summarise-{i}",
                request=request(max_tokens=max_tokens),
            )
            result = "ok"
        except CostCapError:
            result = "cap"
            other_done.set()
        except BaseException as e:  # noqa: BLE001 - recorded for the assertion
            result = f"error: {e!r}"
            other_done.set()
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    assert sorted(outcomes) == ["cap", "ok"], outcomes
    assert len(t.sent) == 1
    assert len(rows(run_dir(tmp_path))) == 1


def test_settle_replaces_the_reservation_with_real_cost(tmp_path: Path) -> None:
    """After a call settles cheaply, its $0.6 reservation no longer counts against the cap."""
    cheap = reply(usage(input_tokens=1_000, output_tokens=100))
    meter, t = make_meter(tmp_path, FakeTransport(replies=[cheap]))
    for i in range(3):  # three $0.6002 worst cases in a row; each settles at about $0.00015
        meter.call(
            stage="summarise", prompt_version="summarise_v1", reply_name=f"s-{i}", request=request(max_tokens=1_200_000)
        )
    assert len(t.sent) == 3
    assert meter.run_spent() == pytest.approx(3 * (per_m(1_000, 0.10) + per_m(100, 0.50)))


def test_failed_send_releases_the_reservation_and_writes_nothing(tmp_path: Path) -> None:
    meter, t = make_meter(tmp_path, FakeTransport(send_error=RuntimeError("API outage")))
    with pytest.raises(RuntimeError, match="API outage"):
        meter.call(
            stage="summarise", prompt_version="summarise_v1", reply_name="s-0", request=request(max_tokens=1_200_000)
        )
    assert rows(run_dir(tmp_path)) == []
    # The $0.6002 reservation is gone, so another one fits under $1.
    meter.reserve("summarise", HAIKU, 1_000, 1_200_000)


def test_release_drops_a_reservation_without_writing(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    r = meter.reserve("summarise", HAIKU, 1_000, 1_200_000)
    meter.release(r)
    meter.reserve("summarise", HAIKU, 1_000, 1_200_000)
    assert rows(run_dir(tmp_path)) == []


# ---------------------------------------------------------------- criterion: month cap


def month_fixture(tmp_path: Path) -> None:
    """$14.50 in December 2026 (UTC) across other runs, plus rows that must not count."""
    write_costs(
        run_dir(tmp_path, "2026-12-01"),
        [
            cost_line(4.0, at="2026-12-01T00:30:00+00:00"),
            # 05:20 IST on 1 Dec is 23:50 on 30 Nov in UTC: not this month, though the folder says December.
            cost_line(7.0, at="2026-12-01T05:20:00+05:30"),
        ],
    )
    write_costs(run_dir(tmp_path, "2026-12-05", 1), [cost_line(5.0, at="2026-12-05T00:30:00+00:00")])
    write_costs(run_dir(tmp_path, "2026-12-05", 2), [cost_line(5.5, at="2026-12-05T02:00:00+00:00")])
    write_costs(run_dir(tmp_path, "2026-11-28"), [cost_line(9.0, at="2026-11-28T00:30:00+00:00")])
    write_costs(run_dir(tmp_path, "2025-12-09"), [cost_line(9.0, at="2025-12-09T00:30:00+00:00")])


def test_month_spend_is_utc_calendar_month_over_all_runs(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    meter, _ = make_meter(tmp_path)
    assert meter.month_spent() == pytest.approx(14.5)


def test_month_spend_includes_this_runs_cost_jsonl(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    write_costs(run_dir(tmp_path), [cost_line(0.25, at="2026-12-09T00:10:00+00:00")])
    meter, _ = make_meter(tmp_path)
    assert meter.month_spent() == pytest.approx(14.75)


def test_month_spend_uses_the_clocks_utc_month(tmp_path: Path) -> None:
    """03:00 IST on 1 Dec is 21:30 UTC on 30 Nov: the month counted is November."""
    month_fixture(tmp_path)
    meter, _ = make_meter(tmp_path, clock=fixed_clock(datetime(2026, 12, 1, 3, 0, tzinfo=IST)))
    assert meter.month_spent() == pytest.approx(9.0 + 7.0)


def test_month_fixture_plus_reservation_passing_15_dollars_is_refused(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    meter, t = make_meter(tmp_path)
    with pytest.raises(CostCapError) as info:
        meter.call(
            stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=1_200_000)
        )  # $0.6002 worst case: 14.5 + 0.6002 > 15
    scope, spent, reserved, cap = parse_cap(info.value)
    assert (scope, spent, cap) == ("month", 14.5, 15.0)
    assert reserved == pytest.approx(haiku_worst(1_000, 1_200_000), abs=5e-5)
    assert t.sent == []
    assert rows(run_dir(tmp_path)) == []


def test_month_reservation_within_15_dollars_proceeds(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    meter, t = make_meter(tmp_path)
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=BIG_MAX))
    assert len(t.sent) == 1


def test_month_cap_counts_open_reservations(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    meter, _ = make_meter(tmp_path)
    meter.reserve("score", HAIKU, 1_000, BIG_MAX)  # 14.5 + 0.3002
    with pytest.raises(CostCapError) as info:
        meter.reserve("score", HAIKU, 1_000, BIG_MAX)  # 14.5 + 0.6004 > 15
    scope, spent, reserved, _ = parse_cap(info.value)
    assert (scope, spent) == ("month", 14.5)
    assert reserved == pytest.approx(2 * BIG_WORST, abs=5e-5)


def test_run_cap_is_checked_before_month_cap(tmp_path: Path) -> None:
    month_fixture(tmp_path)
    write_costs(run_dir(tmp_path), [cost_line(0.9, at="2026-12-09T00:10:00+00:00")])
    meter, _ = make_meter(tmp_path)
    with pytest.raises(CostCapError) as info:
        meter.reserve("score", HAIKU, 1_000, BIG_MAX)  # passes both caps
    assert parse_cap(info.value)[0] == "run"


# ---------------------------------------------------------------- criterion: 80K request cap


def test_request_counted_over_80k_input_tokens_is_refused_before_sending(tmp_path: Path) -> None:
    meter, t = make_meter(tmp_path, FakeTransport(tokens=80_001))
    with pytest.raises(RequestRefused):
        meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=request())
    assert len(t.counted) == 1, "the request is counted by the transport"
    assert t.sent == []
    assert rows(run_dir(tmp_path)) == []


def test_request_of_exactly_80k_input_tokens_is_sent(tmp_path: Path) -> None:
    meter, t = make_meter(tmp_path, FakeTransport(tokens=80_000))
    meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=request())
    assert len(t.sent) == 1


def test_reserve_refuses_input_over_80k(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    with pytest.raises(RequestRefused):
        meter.reserve("cluster", HAIKU, 80_001, 1_000)


def test_80k_refusal_is_not_a_cost_cap(tmp_path: Path) -> None:
    """Over 80K is a refused request, not a cap stop (exit 2 is only for caps)."""
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=200_000))
    with pytest.raises(RequestRefused) as info:
        meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=request())
    assert not isinstance(info.value, CostCapError)


def test_recorded_transport_count_is_high_enough_that_80k_trips(tmp_path: Path) -> None:
    """RecordedTransport counts ceil(JSON bytes / 3), never under bytes/3 of the text itself."""
    text = "x" * 300_000  # 300,000 bytes of message text: at least 100,000 estimated tokens
    req = request(messages=[{"role": "user", "content": text}])
    t = RecordedTransport(tmp_path / "replies")
    assert t.count_tokens(req) >= math.ceil(len(text) / 3)
    meter, _ = make_meter(tmp_path, t)
    with pytest.raises(RequestRefused):
        meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=req)


def test_recorded_transport_count_matches_the_documented_estimate(tmp_path: Path) -> None:
    """ASCII-only system and messages: the estimate is at least ceil(bytes / 3) of their compact JSON."""
    req = request()
    t = RecordedTransport(tmp_path / "replies")
    body = json.dumps(req["system"], separators=(",", ":")) + json.dumps(req["messages"], separators=(",", ":"))
    assert t.count_tokens(req) >= math.ceil(len(body.encode()) / 3)


# ---------------------------------------------------------------- criterion: price math


def test_cost_standard_tier_prices_every_token_kind() -> None:
    u = Usage(
        input_tokens=10_000, output_tokens=2_000, cache_read_input_tokens=50_000, cache_creation_input_tokens=5_000
    )
    expected = per_m(10_000, 0.10) + per_m(2_000, 0.50) + per_m(50_000, 0.01) + per_m(5_000, 0.125)
    assert m.cost_usd(PRICES, HAIKU, u) == pytest.approx(expected)  # $0.003125


def test_cost_haiku_over_100k_counting_cache_tokens_uses_long_context_for_whole_request() -> None:
    """10K input + 85K cache read + 10K cache write = 105K prompt tokens: over 100K."""
    u = Usage(
        input_tokens=10_000, output_tokens=1_000, cache_read_input_tokens=85_000, cache_creation_input_tokens=10_000
    )
    expected = per_m(10_000, 0.50) + per_m(1_000, 2.50) + per_m(85_000, 0.05) + per_m(10_000, 0.625)
    assert m.cost_usd(PRICES, HAIKU, u) == pytest.approx(expected)  # $0.018


def test_cost_haiku_exactly_100k_prompt_is_standard() -> None:
    u = Usage(input_tokens=60_000, output_tokens=0, cache_read_input_tokens=40_000)
    assert m.cost_usd(PRICES, HAIKU, u) == pytest.approx(per_m(60_000, 0.10) + per_m(40_000, 0.01))


def test_cost_haiku_100001_prompt_is_long_context() -> None:
    u = Usage(input_tokens=100_001, output_tokens=0)
    assert m.cost_usd(PRICES, HAIKU, u) == pytest.approx(per_m(100_001, 0.50))


def test_cost_model_without_long_context_tier_stays_standard() -> None:
    u = Usage(input_tokens=200_000, output_tokens=1_000)
    assert m.cost_usd(PRICES, SONNET, u) == pytest.approx(per_m(200_000, 2.00) + per_m(1_000, 10.00))


def test_cost_unknown_model_is_refused() -> None:
    with pytest.raises(RequestRefused):
        m.cost_usd(PRICES, "claude-unknown-9", Usage(input_tokens=1, output_tokens=1))


def test_worst_case_uses_highest_input_side_rate_and_max_tokens() -> None:
    # Haiku standard: max(0.10, 0.125, 0.20, 0.01) = 0.20 per input token; output 0.50.
    assert m.worst_case_usd(PRICES, HAIKU, 10_000, 1_000) == pytest.approx(per_m(10_000, 0.20) + per_m(1_000, 0.50))


def test_worst_case_input_over_tier_uses_long_context_rates() -> None:
    assert m.worst_case_usd(PRICES, HAIKU, 120_000, 1_000) == pytest.approx(per_m(120_000, 1.00) + per_m(1_000, 2.50))


def test_worst_case_is_never_below_any_real_cost_in_its_tier() -> None:
    worst = m.worst_case_usd(PRICES, HAIKU, 50_000, 4_000)
    for split in [
        Usage(input_tokens=50_000, output_tokens=4_000),
        Usage(input_tokens=0, output_tokens=4_000, cache_creation_input_tokens=50_000),
        Usage(input_tokens=10_000, output_tokens=4_000, cache_read_input_tokens=40_000),
    ]:
        assert m.cost_usd(PRICES, HAIKU, split) <= worst + 1e-12


@pytest.mark.parametrize("args", [("claude-unknown-9", 1, 1), (HAIKU, -1, 1), (HAIKU, 1, -1)])
def test_worst_case_unknown_model_or_negative_count_is_refused(args: tuple[str, int, int]) -> None:
    with pytest.raises(RequestRefused):
        m.worst_case_usd(PRICES, *args)


# ------------------------------------------ criterion: unknown model, nan, negative, inf, unreadable usage


def test_unknown_model_is_refused_before_sending(tmp_path: Path) -> None:
    meter, t = make_meter(tmp_path)
    with pytest.raises(RequestRefused):
        meter.call(
            stage="score", prompt_version="score_v1", reply_name="score-0", request=request(model="claude-unknown-9")
        )
    assert t.sent == []


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "not a mapping",
        {"output_tokens": 1},
        {"input_tokens": 1},
        {"input_tokens": "12", "output_tokens": 1},
        {"input_tokens": True, "output_tokens": 1},
        {"input_tokens": -1, "output_tokens": 1},
        {"input_tokens": 1.5, "output_tokens": 1},
        {"input_tokens": float("nan"), "output_tokens": 1},
        {"input_tokens": float("inf"), "output_tokens": 1},
        {"input_tokens": 1, "output_tokens": 1, "cache_read_input_tokens": -5},
        {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": float("nan")},
    ],
    ids=[
        "none",
        "str",
        "no-input",
        "no-output",
        "str-count",
        "bool",
        "negative",
        "float",
        "nan",
        "inf",
        "negative-cache-read",
        "nan-cache-write",
    ],
)
def test_unreadable_usage_reads_as_none(bad: Any) -> None:
    assert m.usage_from_reply({"usage": bad}) is None


def test_missing_usage_reads_as_none() -> None:
    assert m.usage_from_reply({"content": []}) is None


def test_readable_usage_is_parsed_with_cache_defaults() -> None:
    assert m.usage_from_reply({"usage": {"input_tokens": 7, "output_tokens": 3}}) == Usage(
        input_tokens=7, output_tokens=3, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    assert m.usage_from_reply({"usage": usage(5, 6, 7, 8)}) == Usage(
        input_tokens=5, output_tokens=6, cache_read_input_tokens=7, cache_creation_input_tokens=8
    )


@pytest.mark.parametrize(
    "bad_usage",
    [
        {"input_tokens": float("nan"), "output_tokens": 1},
        {"input_tokens": -3, "output_tokens": 1},
        {"input_tokens": float("inf"), "output_tokens": 1},
        "garbage",
        None,
    ],
    ids=["nan", "negative", "inf", "garbage", "missing"],
)
def test_unreadable_usage_is_charged_at_worst_case(tmp_path: Path, bad_usage: Any) -> None:
    r = reply(omit_usage=True) if bad_usage is None else reply(bad_usage)
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=2_000, replies=[r]))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=3_000))
    [row] = rows(run_dir(tmp_path))
    assert row["usd"] == pytest.approx(haiku_worst(2_000, 3_000))
    assert row["usd"] > 0


@pytest.mark.parametrize(
    "bad_line",
    [
        "{not json",
        cost_line(-0.5, at="2026-12-09T00:10:00+00:00"),
        cost_line(float("nan"), at="2026-12-09T00:10:00+00:00"),
        cost_line(float("inf"), at="2026-12-09T00:10:00+00:00"),
        cost_line("0.5", at="2026-12-09T00:10:00+00:00"),
    ],
    ids=["unparsable", "negative", "nan", "inf", "string"],
)
def test_bad_row_in_this_runs_cost_jsonl_fails_closed(tmp_path: Path, bad_line: str) -> None:
    write_costs(run_dir(tmp_path), [cost_line(0.1, at="2026-12-09T00:05:00+00:00"), bad_line])
    meter, t = make_meter(tmp_path)
    with pytest.raises(MeterError):
        meter.run_spent()
    with pytest.raises(MeterError):
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    assert t.sent == []


@pytest.mark.parametrize(
    "bad_line",
    ["{not json", cost_line(-0.5), cost_line(float("nan")), cost_line(float("inf"))],
    ids=["unparsable", "negative", "nan", "inf"],
)
def test_bad_row_in_another_runs_cost_jsonl_fails_closed(tmp_path: Path, bad_line: str) -> None:
    write_costs(run_dir(tmp_path, "2026-12-05"), [bad_line])
    meter, t = make_meter(tmp_path)
    with pytest.raises(MeterError):
        meter.month_spent()
    with pytest.raises(MeterError):
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    assert t.sent == []


def test_real_cost_above_the_reservation_is_charged_in_full(tmp_path: Path) -> None:
    """Never under-count: if the reply reports more than was reserved, the row carries the real cost."""
    big = reply(usage(input_tokens=1_000, output_tokens=50_000))
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=1_000, replies=[big]))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=1_000))
    [row] = rows(run_dir(tmp_path))
    assert row["usd"] == pytest.approx(per_m(1_000, 0.10) + per_m(50_000, 0.50))


# ---------------------------------------------------------------- criterion: one cost.jsonl row per completed call


def test_every_completed_call_appends_one_cost_row_with_all_fields(tmp_path: Path) -> None:
    r = reply(
        usage(input_tokens=12_000, output_tokens=3_000, cache_read=4_000, cache_creation=2_000), request_id="req_abc123"
    )
    clock_at = datetime(2026, 12, 9, 6, 1, 2, tzinfo=IST)
    meter, _ = make_meter(tmp_path, FakeTransport(replies=[r]), clock=fixed_clock(clock_at))
    returned = meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    assert returned["content"] == r["content"]

    [row] = rows(run_dir(tmp_path))
    assert list(row) == ROW_KEYS
    assert {k: row[k] for k in ROW_KEYS if k not in ("usd", "at")} == {
        "stage": "score",
        "prompt_version": "score_v1",
        "model": HAIKU,
        "input_tokens": 12_000,
        "output_tokens": 3_000,
        "cache_read_input_tokens": 4_000,
        "cache_creation_input_tokens": 2_000,
        "request_id": "req_abc123",
    }
    assert row["usd"] == pytest.approx(
        per_m(12_000, 0.10) + per_m(3_000, 0.50) + per_m(4_000, 0.01) + per_m(2_000, 0.125)
    )
    at = datetime.fromisoformat(row["at"])
    assert at == clock_at
    assert at.utcoffset() == timedelta(0), "at is written in UTC"


def test_each_call_appends_its_own_row(tmp_path: Path) -> None:
    replies = [reply(usage(100, 10), request_id="req_1"), reply(usage(200, 20), request_id="req_2")]
    meter, _ = make_meter(tmp_path, FakeTransport(replies=replies))
    meter.call(stage="cluster", prompt_version="cluster_v1", reply_name="cluster-0", request=request())
    meter.call(stage="summarise", prompt_version="summarise_v2", reply_name="summarise-abc", request=request())
    got = rows(run_dir(tmp_path))
    assert [(r["stage"], r["prompt_version"], r["request_id"], r["input_tokens"]) for r in got] == [
        ("cluster", "cluster_v1", "req_1", 100),
        ("summarise", "summarise_v2", "req_2", 200),
    ]


def test_appends_to_an_existing_cost_jsonl(tmp_path: Path) -> None:
    out = run_dir(tmp_path)
    write_costs(out, [cost_line(0.01, at="2026-12-09T00:05:00+00:00", stage="cluster")])
    meter, _ = make_meter(tmp_path)
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    assert [r["stage"] for r in rows(out)] == ["cluster", "score"]


def test_reply_without_request_id_records_empty_string(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path, FakeTransport(replies=[reply(request_id=None)]))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    assert rows(run_dir(tmp_path))[0]["request_id"] == ""


def test_settle_returns_the_row_it_wrote(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    res = meter.reserve("score", HAIKU, 1_000, 1_000)
    row = meter.settle(res, "score_v1", Usage(input_tokens=900, output_tokens=100), "req_x")
    assert isinstance(row, CostRow)
    assert row.usd == pytest.approx(per_m(900, 0.10) + per_m(100, 0.50))
    [written] = rows(run_dir(tmp_path))
    assert CostRow.model_validate(written) == row


def test_settle_without_usage_charges_the_reservation(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    res = meter.reserve("score", HAIKU, 2_000, 3_000)
    row = meter.settle(res, "score_v1", None, "req_y")
    assert row.usd == pytest.approx(res.usd)
    assert row.usd == pytest.approx(haiku_worst(2_000, 3_000))


# ---------------------------------------------------------------- check: request options allowlisted


@pytest.mark.parametrize(
    "extra",
    [
        {"temperature": 0.0},
        {"stop_sequences": ["x"]},
        {"tools": []},
        {"metadata": {}},
        {"stream": True},
        {"top_p": 0.9},
    ],
    ids=["temperature", "stop_sequences", "tools", "metadata", "stream", "top_p"],
)
def test_request_option_outside_allowlist_is_refused_before_sending(tmp_path: Path, extra: dict[str, Any]) -> None:
    meter, t = make_meter(tmp_path)
    with pytest.raises(RequestRefused):
        meter.check_request(request(**extra))
    with pytest.raises(RequestRefused):
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(**extra))
    assert t.sent == []


def test_allowlisted_options_pass_the_check(tmp_path: Path) -> None:
    meter, _ = make_meter(tmp_path)
    meter.check_request(request(output_config={"effort": "low", "format": {"type": "json_schema", "schema": {}}}))


@pytest.mark.parametrize(
    "bad",
    [{"model": 5}, {"max_tokens": 0}, {"max_tokens": "100"}, {"max_tokens": -1}],
    ids=["model-not-str", "max-tokens-0", "max-tokens-str", "max-tokens-negative"],
)
def test_bad_model_or_max_tokens_is_refused(tmp_path: Path, bad: dict[str, Any]) -> None:
    meter, t = make_meter(tmp_path)
    with pytest.raises(RequestRefused):
        meter.check_request(request() | bad)
    with pytest.raises(RequestRefused):
        meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request() | bad)
    assert t.sent == []


# ---------------------------------------------------------------- check: price file


def test_price_file_loads_with_source_and_fetch_date() -> None:
    table = m.load_prices(REPO / "config" / "prices.toml")
    assert table.source.startswith("https://")
    assert isinstance(table.fetched, date)
    haiku = table.models[HAIKU]
    assert haiku.long_context_above == 100_000
    assert haiku.standard == HAIKU_STD
    assert haiku.long_context == HAIKU_LONG


def test_production_model_has_a_price_entry() -> None:
    assert HAIKU in m.load_prices(REPO / "config" / "prices.toml").models


GOOD_TOML = """\
source = "https://example.invalid/pricing"
fetched = 2026-12-09

[models.claude-haiku-5-5.standard]
input = 0.10
output = 0.50
cache_write_5m = 0.125
cache_write_1h = 0.20
cache_read = 0.01
"""


def test_load_prices_accepts_a_minimal_file(tmp_path: Path) -> None:
    p = tmp_path / "prices.toml"
    p.write_text(GOOD_TOML)
    assert m.load_prices(p).models[HAIKU].standard == HAIKU_STD


@pytest.mark.parametrize(
    "text",
    [
        "this is = = not toml",
        GOOD_TOML.replace("fetched = 2026-12-09\n", ""),
        GOOD_TOML.replace("input = 0.10", "input = -0.10"),
        GOOD_TOML.replace("input = 0.10", "input = nan"),
        GOOD_TOML.replace("input = 0.10", "input = inf"),
        GOOD_TOML.replace("cache_read = 0.01\n", ""),
    ],
    ids=["bad-toml", "no-fetch-date", "negative", "nan", "inf", "missing-rate"],
)
def test_load_prices_bad_file_is_a_meter_error(tmp_path: Path, text: str) -> None:
    p = tmp_path / "prices.toml"
    p.write_text(text)
    with pytest.raises(MeterError):
        m.load_prices(p)


def test_load_prices_missing_file_is_a_meter_error(tmp_path: Path) -> None:
    with pytest.raises(MeterError):
        m.load_prices(tmp_path / "absent.toml")


# ---------------------------------------------------------------- recorded replies (no network)


def write_reply(replies: Path, name: str, use: dict[str, Any], request_id: str = "req_rec_1") -> None:
    replies.mkdir(parents=True, exist_ok=True)
    (replies / f"{name}.json").write_text(
        json.dumps(
            {
                "prompt_version": "score_v1",
                "model": HAIKU,
                "response": {
                    "content": [{"type": "text", "text": '{"scores": []}'}],
                    "stop_reason": "end_turn",
                    "usage": use,
                },
                "request_id": request_id,
            }
        )
    )


def test_recorded_transport_returns_response_with_request_id(tmp_path: Path) -> None:
    write_reply(tmp_path / "replies", "score-0", usage(10, 5))
    got = RecordedTransport(tmp_path / "replies").send(request(), "score-0")
    assert got["request_id"] == "req_rec_1"
    assert got["usage"] == usage(10, 5)
    assert got["stop_reason"] == "end_turn"


def test_recorded_transport_missing_reply_is_an_error_never_a_live_call(tmp_path: Path) -> None:
    (tmp_path / "replies").mkdir()
    with pytest.raises(FileNotFoundError):
        RecordedTransport(tmp_path / "replies").send(request(), "score-9")


def test_recorded_transport_dumps_the_request(tmp_path: Path) -> None:
    write_reply(tmp_path / "replies", "score-0", usage(10, 5))
    RecordedTransport(tmp_path / "replies", dump_dir=tmp_path / "dump").send(request(), "score-0")
    dumped = json.loads((tmp_path / "dump" / "score-0.json").read_text())
    req = request()
    assert dumped == {"model": req["model"], "system": req["system"], "messages": req["messages"]}


def test_meter_charges_recorded_usage_offline(tmp_path: Path) -> None:
    write_reply(tmp_path / "replies", "score-0", usage(20_000, 4_000, cache_read=10_000), request_id="req_rec_7")
    meter, _ = make_meter(tmp_path, RecordedTransport(tmp_path / "replies"))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request())
    [row] = rows(run_dir(tmp_path))
    assert row["request_id"] == "req_rec_7"
    assert row["usd"] == pytest.approx(per_m(20_000, 0.10) + per_m(4_000, 0.50) + per_m(10_000, 0.01))
