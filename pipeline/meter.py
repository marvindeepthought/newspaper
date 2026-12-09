"""Cost meter: the only path to the model (issue H5; TDD section 7; PRD criterion 9).

Contract only (agent loop step 0): every function raises NotImplementedError until H5 is built.
The test author writes H5's red unit tests from this file, docs/issues.md H5 and TDD section 7.

How a pipeline stage makes a model call
---------------------------------------
    meter = Meter(out_dir=ctx.out_dir, prices=load_prices(), transport=..., clock=...)
    reply = meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request={...})

`Meter.call` does, in order:

1. `check_request(request)`: only the keys in ALLOWED_REQUEST_KEYS; `model` has a price entry.
   Otherwise `RequestRefused` and nothing is sent.
2. `transport.count_tokens(request)` gives the request's input tokens. Over REQUEST_TOKEN_CAP
   (80,000) → `RequestRefused` before sending (TDD section 7, "the 100K trap").
3. `reserve(...)`: the worst case, `worst_case_usd(...)`, is reserved under a lock. If this run's
   spent + every open reservation + this one would pass RUN_CAP_USD ($1) → `CostCapError("run")`;
   if the month's spent + open reservations + this one would pass MONTH_CAP_USD ($15) →
   `CostCapError("month")`. The run check comes first. The call is not made.
4. `transport.send(request)` returns the raw reply (the API's message shape as a mapping).
5. `settle(...)`: `usage_from_reply` reads `usage`; the real cost from `cost_usd` replaces the
   reservation and one `CostRow` is appended to `<out_dir>/cost.jsonl`. If usage is unreadable
   (missing, not an int, negative, nan, inf), the reservation's worst case is charged instead.
   If `send` raises, the reservation is released (`release`) and the error propagates; nothing
   is written (no usage came back).

Caps
----
* Run: the sum of `usd` in `<out_dir>/cost.jsonl` (this run version's folder).
* Month: the sum of `usd` over every `cost.jsonl` under `<out_dir>/../../` (the runs folder,
  `data/runs/` in production, every date and version) whose row's `at` falls in the same UTC
  calendar month as `clock()`, to match the Console. Dev-run artifacts are O5's job, not H5's.
* A row in any cost.jsonl that doesn't parse, or whose `usd` is negative, nan or infinite, makes
  the meter refuse (`MeterError`): it fails closed rather than under-count.
* The CLI turns `CostCapError` into exit code 2 with `str(error)` as `summary.txt`
  (pipeline/README.md, Alert output), and nothing is published.

Prices
------
`config/prices.toml` (source URL and fetch date inside). USD per million tokens. A request whose
prompt (input + cache read + cache write tokens) is over a model's `long_context_above` is priced
entirely at its `long_context` rates. `cache_creation_input_tokens` are priced at the 5-minute
write rate (the pipeline uses the default 5-minute cache). Unknown model → `RequestRefused`.

Retries
-------
The production transport builds the SDK client with `max_retries=2` (the SDK's own retries on
429 and 5xx, TDD section 10) and no other retry layer. Each HTTP attempt the SDK retries is one
`send`; only the final reply's usage is billed by the API, so one row per `call`.

CI never calls a paid API: tests use `RecordedTransport` (`--replies`), which reads
`<replies>/<reply_name>.json` (pipeline/README.md, Recorded replies) and charges its `usage`.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field

from pipeline.models import Model

RUN_CAP_USD = 1.0
MONTH_CAP_USD = 15.0
REQUEST_TOKEN_CAP = 80_000  # input tokens, as counted by the transport
PRICES_FILE = Path("config/prices.toml")

# Request options the meter lets through; anything else (temperature, stop_sequences, tools,
# metadata, stream, ...) is refused. `output_config` carries the JSON schema and effort.
ALLOWED_REQUEST_KEYS = frozenset({"model", "max_tokens", "system", "messages", "output_config"})

Stage = Literal["cluster", "score", "summarise"]
CapScope = Literal["run", "month"]


# ---------------------------------------------------------------- errors


class MeterError(Exception):
    """The meter can't account for spend (bad price file, unreadable cost.jsonl row). Fails closed."""


class RequestRefused(MeterError):
    """Refused before sending: a key outside ALLOWED_REQUEST_KEYS, an unknown model, a bad
    max_tokens, or input tokens over REQUEST_TOKEN_CAP."""


class CostCapError(MeterError):
    """The call would pass a cap; it isn't made and the run stops (exit 2).

    `str(error)` is exactly the summary line, every amount with 4 decimals:
    `cost-cap <scope>: $<spent> + $<reserved> > $<cap>`, e.g. `cost-cap run: $1.0000 + $0.0213 > $1.0000`.
    `reserved` is the open reservations plus this call's worst case.
    """

    def __init__(self, scope: CapScope, spent: float, reserved: float, cap: float) -> None:
        raise NotImplementedError


# ---------------------------------------------------------------- prices


class Rates(Model):
    """USD per million tokens; finite and >= 0."""

    input: float = Field(ge=0, allow_inf_nan=False)
    output: float = Field(ge=0, allow_inf_nan=False)
    cache_write_5m: float = Field(ge=0, allow_inf_nan=False)
    cache_write_1h: float = Field(ge=0, allow_inf_nan=False)
    cache_read: float = Field(ge=0, allow_inf_nan=False)


class ModelPrice(Model):
    standard: Rates
    long_context_above: int | None = None  # prompt tokens; above it the whole request uses long_context
    long_context: Rates | None = None


class PriceTable(Model):
    source: str  # URL the prices were read from
    fetched: date  # the date they were read
    models: dict[str, ModelPrice]


def load_prices(path: Path = PRICES_FILE) -> PriceTable:
    """Parse the TOML price file. Missing file, bad TOML or a field out of range → MeterError."""
    raise NotImplementedError


# ---------------------------------------------------------------- usage and cost


class Usage(Model):
    """The reply's `usage`, as the API reports it. Non-negative ints."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0, default=0)
    cache_creation_input_tokens: int = Field(ge=0, default=0)


def usage_from_reply(reply: Mapping[str, object]) -> Usage | None:
    """`reply["usage"]` as Usage, or None when it is missing or unreadable (not a mapping, a
    count that is missing, not an int, a bool, negative, nan or inf). Never raises."""
    raise NotImplementedError


def cost_usd(prices: PriceTable, model: str, usage: Usage) -> float:
    """Dollars for one call: input, output, cache read and cache write tokens at their rates,
    using the long_context rates when input + cache read + cache write tokens pass
    `long_context_above`. Unknown model → RequestRefused."""
    raise NotImplementedError


def worst_case_usd(prices: PriceTable, model: str, input_tokens: int, max_tokens: int) -> float:
    """The reservation: every counted input token at the tier's highest input-side rate
    (input, cache writes, cache read) plus `max_tokens` output tokens, in the tier the counted
    input falls in. Unknown model → RequestRefused; negative counts → RequestRefused."""
    raise NotImplementedError


class CostRow(Model):
    """One line of `cost.jsonl` (pipeline/README.md, Run folder), in this field order."""

    stage: Stage
    prompt_version: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)
    usd: float = Field(ge=0, allow_inf_nan=False)
    request_id: str  # the reply's request id ("" if the reply carries none)
    at: datetime  # when the call settled, UTC, ISO 8601; the month cap reads it


# ---------------------------------------------------------------- transports


class Transport(Protocol):
    """Where requests go. Production: the Anthropic SDK (`max_retries=2`), token counts from the
    free counting endpoint. Tests and offline runs: RecordedTransport."""

    def count_tokens(self, request: Mapping[str, object]) -> int: ...

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        """The reply in the API's message shape: content, stop_reason, usage, and `request_id`."""
        ...


class RecordedTransport:
    """Offline transport for `--replies` (pipeline/README.md, Recorded replies).

    `send` reads `<replies_dir>/<reply_name>.json` and returns its `response` with the file's
    `request_id` added; a missing file raises FileNotFoundError, never a live call. With
    `dump_dir`, it first writes `{"model", "system", "messages"}` to `<dump_dir>/<reply_name>.json`.
    `count_tokens` is a local estimate (no network): ceil(UTF-8 bytes of the JSON-serialised
    system and messages / 3), deliberately high so the 80K cap trips early, never late.
    """

    def __init__(self, replies_dir: Path, dump_dir: Path | None = None) -> None:
        raise NotImplementedError

    def count_tokens(self, request: Mapping[str, object]) -> int:
        raise NotImplementedError

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        raise NotImplementedError


# ---------------------------------------------------------------- the meter


@dataclass(frozen=True)
class Reservation:
    id: int
    stage: Stage
    model: str
    input_tokens: int
    max_tokens: int
    usd: float  # worst_case_usd of the above


class Meter:
    """Thread-safe: reservations and settlements take one lock, so two calls in flight
    (TDD section 7) can't jointly pass a cap."""

    _lock: threading.Lock

    def __init__(
        self,
        out_dir: Path,
        prices: PriceTable,
        transport: Transport,
        clock: Callable[[], datetime],
        run_cap: float = RUN_CAP_USD,
        month_cap: float = MONTH_CAP_USD,
        request_token_cap: int = REQUEST_TOKEN_CAP,
    ) -> None:
        """`out_dir` is the run folder (`.../runs/<date>/v<n>/`); `clock` returns an aware datetime
        and sets each row's `at` and the month the month cap counts."""
        raise NotImplementedError

    def check_request(self, request: Mapping[str, object]) -> None:
        """Keys within ALLOWED_REQUEST_KEYS; `model` a str with a price entry; `max_tokens` an
        int >= 1. Otherwise RequestRefused."""
        raise NotImplementedError

    def run_spent(self) -> float:
        """Sum of `usd` in `<out_dir>/cost.jsonl`; 0 if absent. Bad row → MeterError."""
        raise NotImplementedError

    def month_spent(self) -> float:
        """Sum of `usd` over `<out_dir>/../../**/cost.jsonl` rows whose `at` is in clock()'s UTC
        month. Bad row → MeterError."""
        raise NotImplementedError

    def reserve(self, stage: Stage, model: str, input_tokens: int, max_tokens: int) -> Reservation:
        """Under the lock: refuse input over the token cap (RequestRefused), then the run cap,
        then the month cap (CostCapError); else record and return the reservation."""
        raise NotImplementedError

    def settle(
        self, reservation: Reservation, prompt_version: str, usage: Usage | None, request_id: str
    ) -> CostRow:
        """Under the lock: drop the reservation, charge `cost_usd` of `usage` (or the reservation's
        worst case when usage is None), append the row to `<out_dir>/cost.jsonl`, return it."""
        raise NotImplementedError

    def release(self, reservation: Reservation) -> None:
        """Drop a reservation whose call returned no usage. Writes nothing."""
        raise NotImplementedError

    def call(
        self, stage: Stage, prompt_version: str, reply_name: str, request: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Steps 1 to 5 of the module docstring; returns the raw reply. The reply's content and
        stop_reason are the stage's business, not the meter's."""
        raise NotImplementedError
