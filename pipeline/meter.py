"""Cost meter: the only path to the model (issue H5; TDD section 7; PRD criterion 9).

Unit tests: pipeline/tests/test_meter_unit.py. Known gaps: docs/known-limits.md (Cost meter).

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
   If `send` raises an error after which the API may have billed (`may_have_billed`: a timeout,
   a connection error, or a 408, 409, 429 or 5xx status), a row charged at the reservation's
   worst case with `estimated: true` is appended and the error is re-raised. Any other error
   (another 4xx, or anything that isn't an SDK error) releases the reservation (`release`),
   writes nothing, and propagates.

Caps
----
* Run: the sum of `usd` in `<out_dir>/cost.jsonl` (this run version's folder).
* Month: the sum of `usd` over every `cost.jsonl` under `<out_dir>/../../` (the runs folder,
  `data/runs/` in production, every date and version) whose row's `at` falls in the same UTC
  calendar month as `clock()`, to match the Console. O5: plus every `cost.jsonl` under each of
  `extra_cost_roots` (dev-run artifacts fetched by `python -m pipeline.devcost fetch`, and the
  `data` branch's `runs/` when the run itself is a dev run); pipeline/devcost.py.
* A row in any cost.jsonl that doesn't parse, or whose `usd` is negative, nan or infinite, makes
  the meter refuse (`MeterError`): it fails closed rather than under-count.
* The CLI turns `CostCapError` into exit code 2 with `str(error)` as `summary.txt`
  (pipeline/README.md, Alert output), and nothing is published.

Prices
------
`config/prices.toml` (source URL and fetch date inside). USD per million tokens. A request whose
prompt (input + cache read + cache write tokens) is over a model's `long_context_above` is priced
entirely at its `long_context` rates. Cache writes: when the usage carries the
`cache_creation` breakdown, its `ephemeral_1h_input_tokens` are priced at `cache_write_1h` and
the rest at `cache_write_5m`; without the breakdown, every `cache_creation_input_tokens` is
priced at the 5-minute rate (the pipeline only uses the default 5-minute cache, TDD section 7;
docs/known-limits.md). Unknown model → `RequestRefused`.

Retries
-------
The production transport is `AnthropicTransport` (its docstring is the contract): the SDK client
retries only where `retry_allowed` says so (429 and 5xx), at most 2 times (TDD section 10), and
there is no other retry layer.
One `call` is one row in cost.jsonl, whatever the SDK retried underneath.

CI never calls a paid API: tests use `RecordedTransport` (`--replies`), which reads
`<replies>/<reply_name>.json` (pipeline/README.md, Recorded replies) and charges its `usage`.
"""
from __future__ import annotations

import json
import math
import os
import threading
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field, ValidationError

from pipeline.models import Model

RUN_CAP_USD = 1.0
MONTH_CAP_USD = 15.0
REQUEST_TOKEN_CAP = 80_000  # input tokens, as counted by the transport
PRICES_FILE = Path("config/prices.toml")

# Request options the meter lets through; anything else (temperature, stop_sequences, tools,
# metadata, stream, ...) is refused. `output_config` carries the JSON schema and effort.
ALLOWED_REQUEST_KEYS = frozenset({"model", "max_tokens", "system", "messages", "output_config"})

Stage = Literal["cluster", "score", "summarise", "judge"]
"""🆕 `judge` is the E1b summary eval's Opus 5.5 judge (pipeline/eval/judge.py)."""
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
        super().__init__(f"cost-cap {scope}: ${spent:.4f} + ${reserved:.4f} > ${cap:.4f}")
        self.scope = scope
        self.spent = spent
        self.reserved = reserved
        self.cap = cap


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
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
        return PriceTable.model_validate(data)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as e:
        raise MeterError(f"price file {path}: {e}") from e


# ---------------------------------------------------------------- usage and cost


class Usage(Model):
    """The reply's `usage`, as the API reports it. Non-negative ints.

    `cache_creation_1h_input_tokens` is `usage.cache_creation.ephemeral_1h_input_tokens`, or None
    when the reply has no `cache_creation` breakdown (then every cache write is a 5-minute one)."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0, default=0)
    cache_creation_input_tokens: int = Field(ge=0, default=0)
    cache_creation_1h_input_tokens: int | None = Field(ge=0, default=None)


def usage_from_reply(reply: Mapping[str, object]) -> Usage | None:
    """`reply["usage"]` as Usage, or None when it is missing or unreadable (not a mapping, a
    count that is missing, not an int, a bool, negative, nan or inf). A `cache_creation`
    breakdown that is present (not None) must be a mapping of such counts, or the usage is
    unreadable too. Never raises."""
    raw = reply.get("usage") if isinstance(reply, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    counts: dict[str, int] = {}
    for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        value = raw.get(name, 0 if name.startswith("cache_") else None)
        if not _is_count(value):
            return None
        counts[name] = value
    breakdown = raw.get("cache_creation")
    one_hour: int | None = None
    if breakdown is not None:
        if not isinstance(breakdown, Mapping):
            return None
        five = breakdown.get("ephemeral_5m_input_tokens", 0)
        hour = breakdown.get("ephemeral_1h_input_tokens", 0)
        if not (_is_count(five) and _is_count(hour)):
            return None
        assert isinstance(hour, int)
        one_hour = hour
    return Usage(**counts, cache_creation_1h_input_tokens=one_hour)


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _price(prices: PriceTable, model: str) -> ModelPrice:
    price = prices.models.get(model)
    if price is None:
        raise RequestRefused(f"no price for model {model!r} in the price file")
    return price


def _tier(price: ModelPrice, prompt_tokens: int) -> Rates:
    above = price.long_context_above
    if above is not None and price.long_context is not None and prompt_tokens > above:
        return price.long_context
    return price.standard


def cost_usd(prices: PriceTable, model: str, usage: Usage) -> float:
    """Dollars for one call: input, output, cache read and cache write tokens at their rates,
    using the long_context rates when input + cache read + cache write tokens pass
    `long_context_above`. Unknown model → RequestRefused.

    Cache writes: with the `cache_creation` breakdown, the 1-hour tokens at `cache_write_1h` and
    the rest of `cache_creation_input_tokens` at `cache_write_5m`. With no breakdown, all of them
    at `cache_write_5m`: the pipeline only uses the default 5-minute cache (TDD section 7), so a
    reply without a breakdown is taken as 5-minute writes (docs/known-limits.md, Cost meter)."""
    price = _price(prices, model)
    prompt = usage.input_tokens + usage.cache_read_input_tokens + usage.cache_creation_input_tokens
    r = _tier(price, prompt)
    one_hour = usage.cache_creation_1h_input_tokens or 0
    five_min = max(usage.cache_creation_input_tokens - one_hour, 0)
    return (
        usage.input_tokens * r.input
        + usage.output_tokens * r.output
        + usage.cache_read_input_tokens * r.cache_read
        + five_min * r.cache_write_5m
        + one_hour * r.cache_write_1h
    ) / 1_000_000


def worst_case_usd(prices: PriceTable, model: str, input_tokens: int, max_tokens: int) -> float:
    """The reservation: every counted input token at the tier's highest input-side rate
    (input, cache writes, cache read) plus `max_tokens` output tokens, in the tier the counted
    input falls in. Unknown model → RequestRefused; negative counts → RequestRefused."""
    price = _price(prices, model)
    if input_tokens < 0 or max_tokens < 0:
        raise RequestRefused(f"negative token count: input {input_tokens}, max_tokens {max_tokens}")
    r = _tier(price, input_tokens)
    input_rate = max(r.input, r.cache_write_5m, r.cache_write_1h, r.cache_read)
    return (input_tokens * input_rate + max_tokens * r.output) / 1_000_000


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
    # True: no usage came back from a send that may have billed (`may_have_billed`), so `usd` is
    # the reservation's worst case. Written only when true; a row without it is a real charge.
    estimated: bool = False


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
        self.replies_dir = replies_dir
        self.dump_dir = dump_dir

    def count_tokens(self, request: Mapping[str, object]) -> int:
        # ensure_ascii (the default) writes non-ASCII as \uXXXX escapes: more bytes, a higher estimate.
        body = json.dumps(request.get("system"), separators=(",", ":")) + json.dumps(
            request.get("messages"), separators=(",", ":")
        )
        return math.ceil(len(body.encode("utf-8")) / 3)

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        if self.dump_dir is not None:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            dumped = {key: request.get(key) for key in ("model", "system", "messages")}
            (self.dump_dir / f"{reply_name}.json").write_text(json.dumps(dumped, ensure_ascii=False, indent=2))
        recorded = json.loads((self.replies_dir / f"{reply_name}.json").read_text())
        out = dict(recorded["response"])
        if "request_id" in recorded:
            out["request_id"] = recorded["request_id"]
        return out


DEFAULT_API_BASE_URL = "https://api.anthropic.com"
API_TIMEOUT_S = 600.0  # read/write/pool per HTTP attempt: the SDK 2.19 default (10 minutes)
API_CONNECT_TIMEOUT_S = 5.0  # the SDK 2.19 default connect timeout
API_MAX_RETRIES = 2  # TDD section 10: 2 retries, on 429 and 5xx only


def retry_allowed(error: BaseException) -> bool:
    """The live client's whole retry rule (H5: "SDK silent retries are off except the TDD's 2
    on 429/5xx"). True only when `error` is, or has in its `__cause__` chain, an
    `anthropic.APIStatusError` whose status is 429 or 500-599 and whose response doesn't carry
    `x-should-retry: false`. Everything else is False and is raised at once:

    * 408 and 409, which the SDK 2.19 retries by default (`_base_client._should_retry`);
    * any other 4xx, even with `x-should-retry: true` (the SDK default obeys that header);
    * `anthropic.APITimeoutError` and `anthropic.APIConnectionError`, which the SDK retries by
      default: the request may already have reached the API and been billed, so a silent second
      attempt could bill twice;
    * anything else (including the SDK's `RetryableError`).

    The count, at most 2 retries (3 attempts), is the client's `max_retries=API_MAX_RETRIES`;
    the back-off and `retry-after` handling are the SDK's own.
    """
    status_error = _first_in_chain(error, _anthropic().APIStatusError)
    if status_error is None:
        return False
    return _status_retry_allowed(status_error.response.status_code, status_error.response.headers)


def may_have_billed(error: BaseException) -> bool:
    """Whether a failed `send` may still have been billed, so the meter must charge an estimated
    row rather than release the reservation: `error` is, or has in its `__cause__` chain, an
    `anthropic.APITimeoutError` or `anthropic.APIConnectionError` (the request may have reached
    the API), or an `anthropic.APIStatusError` with status 408, 409, 429 or 500-599 (the SDK may
    have retried an attempt that had already run). Any other 4xx was refused before any output
    and anything that isn't an SDK error came from our side: False."""
    sdk = _anthropic()
    found = _first_in_chain(error, (sdk.APIStatusError, sdk.APIConnectionError))
    if found is None:
        return False
    if isinstance(found, sdk.APIStatusError):
        status = found.response.status_code
        return status in (408, 409, 429) or 500 <= status <= 599
    return True


def _status_retry_allowed(status: int, headers: Mapping[str, str]) -> bool:
    if headers.get("x-should-retry") == "false":
        return False
    return status == 429 or 500 <= status <= 599


def _first_in_chain(error: BaseException, kinds: type | tuple[type, ...]) -> Any:
    """`error` or the first error in its `__cause__` chain that is one of `kinds`; else None."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, kinds):
            return current
        current = current.__cause__
    return None


def _anthropic() -> Any:
    """The SDK module, imported on first use so that importing the meter needs no SDK."""
    import anthropic

    return anthropic


def _api_key(environ: Mapping[str, str]) -> str:
    """The key the client is built with (O5 key rule, owner's card of 10 Dec): `ANTHROPIC_API_KEY`
    (the live key, read only by daily.yml), or else `ANTHROPIC_API_KEY_DEV` (the test key, set only
    by dev-run.yml, because the guard refuses any other workflow that names the live variable). An
    empty variable counts as unset. Both set → MeterError, so a job can never be unsure which
    workspace it bills; neither set → MeterError. No error message carries a key."""
    live = environ.get("ANTHROPIC_API_KEY", "")
    dev = environ.get("ANTHROPIC_API_KEY_DEV", "")
    if live and dev:
        raise MeterError("both ANTHROPIC_API_KEY and ANTHROPIC_API_KEY_DEV are set; set exactly one")
    if not (live or dev):
        raise MeterError("ANTHROPIC_API_KEY (or ANTHROPIC_API_KEY_DEV) is missing or empty; no client built")
    return live or dev


def _build_client() -> Any:
    """The real client (AnthropicTransport's docstring). Builds nothing and raises MeterError
    when no key is set, or both are (`_api_key`). Opens no socket until a request is made."""
    key = _api_key(os.environ)
    import anthropic
    import httpx2

    class _Client(anthropic.Anthropic):
        """The SDK client with its retry predicates replaced by `retry_allowed`."""

        def _should_retry(self, response: httpx2.Response) -> bool:
            return _status_retry_allowed(response.status_code, response.headers)

        def _should_retry_exception(self, err: BaseException) -> tuple[bool, httpx2.Response | None]:
            status_error = _first_in_chain(err, anthropic.APIStatusError)
            response = status_error.response if status_error is not None else None
            return retry_allowed(err), response

    return _Client(
        api_key=key,
        base_url=DEFAULT_API_BASE_URL,
        max_retries=API_MAX_RETRIES,
        timeout=httpx2.Timeout(API_TIMEOUT_S, connect=API_CONNECT_TIMEOUT_S),
    )


class AnthropicTransport:
    """The production transport: the official `anthropic` SDK (pinned in requirements-ci.in).

    Construction
    ------------
    `AnthropicTransport(client=None)`. Tests pass a fake `client`: any object with
    `client.messages.count_tokens(**kwargs)` and `client.messages.create(**kwargs)` shaped like
    the SDK's. Nothing here opens a socket, and nothing builds a real client at import time.
    With `client=None` the constructor builds the real client, an `anthropic.Anthropic` subclass
    whose retry hooks (`_should_retry`, `_should_retry_exception`) defer to `retry_allowed`,
    with exactly:

    * `api_key=os.environ["ANTHROPIC_API_KEY"]`, or 🆕 (O5) `os.environ["ANTHROPIC_API_KEY_DEV"]`
      when the first is unset or empty (`_api_key`). The key comes from those variables only:
      neither set, or both set, raises `MeterError` and no client is built. Passing the
      key explicitly stops the SDK from reading `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_PROFILE`,
      federation variables or a profile on disk (SDK 2.19 `Anthropic.__init__`: an explicit
      credential argument is total).
    * `base_url=DEFAULT_API_BASE_URL`, so `ANTHROPIC_BASE_URL` can't send requests elsewhere.
    * `max_retries=API_MAX_RETRIES` (2), applied only where `retry_allowed` says so: 429 and
      5xx are retried up to 2 times; 408, 409, other 4xx, timeouts and connection errors are
      not retried at all.
    * `timeout=httpx2.Timeout(API_TIMEOUT_S, connect=API_CONNECT_TIMEOUT_S)`: 600 s per HTTP
      attempt (read, write, pool) and 5 s to connect, the SDK default (TDD section 10, "the SDK
      default"). A timeout raises `anthropic.APITimeoutError` and is not retried.

    Methods
    -------
    `count_tokens(request)` calls `client.messages.count_tokens(model=, system=, messages=,
    output_config=)` (the free counting endpoint, POST /v1/messages/count_tokens), passing only
    the keys the request has, and returns the response's `input_tokens` (an int >= 0; anything
    else raises `MeterError`). It is never retried beyond the rule above, and its errors
    propagate: the meter then makes no call.

    `send(request, reply_name)` calls `client.messages.create(**request)` with the request's
    allowlisted keys only (no `stream`, no extra headers or body) and returns the message as a
    plain mapping (`message.to_dict()`, the API's shape: `content`, `stop_reason`, `usage`, ...)
    with `request_id` set from `message._request_id` (None if absent). `reply_name` is not sent;
    it only names the call. A key outside ALLOWED_REQUEST_KEYS raises `RequestRefused` and
    nothing is sent. SDK errors propagate unchanged.

    Cost accounting for this transport (reviewer non-blocking items, PR 78)
    ------------------------------------------------------------------------
    * 1-hour cache writes: `usage.cache_creation` (SDK 2.19 `CacheCreation`) splits writes into
      `ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens`. When it is present, the 1h
      part is priced at `cache_write_1h` and the rest at `cache_write_5m`; when it is absent,
      `cache_creation_input_tokens` is priced at `cache_write_5m` (the pipeline only uses the
      default 5-minute cache, TDD section 7; docs/known-limits.md, Cost meter).
    * A `send` that raises after the request may have reached the API (`may_have_billed`: a
      timeout, a connection error, or a 408, 409, 429 or 5xx status) is not released silently:
      the meter appends a row charged at the reservation's worst case with `estimated: true`,
      then re-raises. Any other error (another 4xx, or a non-SDK error) still releases the
      reservation and writes nothing.
    """

    def __init__(self, client: Any = None) -> None:
        self.client = _build_client() if client is None else client

    def count_tokens(self, request: Mapping[str, object]) -> int:
        kwargs = {key: request[key] for key in ("model", "system", "messages", "output_config") if key in request}
        counted = self.client.messages.count_tokens(**kwargs)
        tokens = getattr(counted, "input_tokens", None)
        if not _is_count(tokens):
            raise MeterError(f"count_tokens returned an unreadable input_tokens: {tokens!r}")
        assert isinstance(tokens, int)
        return tokens

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        extra = sorted(set(request) - ALLOWED_REQUEST_KEYS)
        if extra:
            raise RequestRefused(f"request options not allowed: {', '.join(extra)}")
        message = self.client.messages.create(**dict(request))
        out: dict[str, object] = dict(message.to_dict())
        out["request_id"] = getattr(message, "_request_id", None)
        return out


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
        extra_cost_roots: Sequence[Path] = (),
    ) -> None:
        """`out_dir` is the run folder (`.../runs/<date>/v<n>/`); `clock` returns an aware datetime
        and sets each row's `at` and the month the month cap counts. `extra_cost_roots` (issue O5)
        are more folders whose `cost.jsonl` files count toward the month cap: the dev artifacts
        fetched by `python -m pipeline.devcost fetch`, and in dev-run.yml the `data` branch's
        `runs/` (pipeline/devcost.py, "How the total combines")."""
        self.out_dir = out_dir
        self.prices = prices
        self.transport = transport
        self.clock = clock
        self.run_cap = run_cap
        self.month_cap = month_cap
        self.request_token_cap = request_token_cap
        self.extra_cost_roots = tuple(extra_cost_roots)
        self._lock = threading.Lock()
        self._open: dict[int, Reservation] = {}
        self._next_id = 1

    @property
    def _cost_file(self) -> Path:
        return self.out_dir / "cost.jsonl"

    def check_request(self, request: Mapping[str, object]) -> None:
        """Keys within ALLOWED_REQUEST_KEYS; `model` a str with a price entry; `max_tokens` an
        int >= 1. Otherwise RequestRefused."""
        extra = sorted(set(request) - ALLOWED_REQUEST_KEYS)
        if extra:
            raise RequestRefused(f"request options not allowed: {', '.join(extra)}")
        model = request.get("model")
        if not isinstance(model, str):
            raise RequestRefused(f"model must be a string, got {model!r}")
        _price(self.prices, model)
        max_tokens = request.get("max_tokens")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
            raise RequestRefused(f"max_tokens must be an int >= 1, got {max_tokens!r}")

    def run_spent(self) -> float:
        """Sum of `usd` in `<out_dir>/cost.jsonl`; 0 if absent. Bad row → MeterError."""
        return sum(row.usd for row in _read_rows(self._cost_file))

    def month_spent(self) -> float:
        """Sum of `usd` over `<out_dir>/../../**/cost.jsonl` rows whose `at` is in clock()'s UTC
        month. Bad row → MeterError. With `extra_cost_roots` (O5), the same sum also over every
        `cost.jsonl` under each extra root, each file counted once: `devcost.month_usd`."""
        if self.extra_cost_roots:
            from pipeline.devcost import month_usd  # imported here: devcost imports this module

            return month_usd([self.out_dir.parent.parent, *self.extra_cost_roots], self.clock())
        now = self.clock().astimezone(UTC)
        total = 0.0
        for path in sorted(self.out_dir.parent.parent.rglob("cost.jsonl")):
            for row in _read_rows(path):
                at = row.at.astimezone(UTC)
                if (at.year, at.month) == (now.year, now.month):
                    total += row.usd
        return total

    def reserve(self, stage: Stage, model: str, input_tokens: int, max_tokens: int) -> Reservation:
        """Under the lock: refuse input over the token cap (RequestRefused), then the run cap,
        then the month cap (CostCapError); else record and return the reservation."""
        if input_tokens > self.request_token_cap:
            raise RequestRefused(f"{input_tokens} input tokens is over the {self.request_token_cap} request cap")
        usd = worst_case_usd(self.prices, model, input_tokens, max_tokens)
        with self._lock:
            reserved = sum(r.usd for r in self._open.values()) + usd
            run_spent = self.run_spent()
            if run_spent + reserved > self.run_cap:
                raise CostCapError("run", run_spent, reserved, self.run_cap)
            month_spent = self.month_spent()
            if month_spent + reserved > self.month_cap:
                raise CostCapError("month", month_spent, reserved, self.month_cap)
            reservation = Reservation(self._next_id, stage, model, input_tokens, max_tokens, usd)
            self._next_id += 1
            self._open[reservation.id] = reservation
            return reservation

    def settle(
        self,
        reservation: Reservation,
        prompt_version: str,
        usage: Usage | None,
        request_id: str,
        estimated: bool = False,
    ) -> CostRow:
        """Under the lock: drop the reservation, charge `cost_usd` of `usage` (or the reservation's
        worst case when usage is None), append the row to `<out_dir>/cost.jsonl`, return it.
        `estimated` marks a row for a failed send that may have billed (usage is then None)."""
        with self._lock:
            self._open.pop(reservation.id, None)
            counted = usage or Usage(input_tokens=reservation.input_tokens, output_tokens=reservation.max_tokens)
            usd = reservation.usd if usage is None else cost_usd(self.prices, reservation.model, usage)
            row = CostRow(
                stage=reservation.stage,
                prompt_version=prompt_version,
                model=reservation.model,
                input_tokens=counted.input_tokens,
                output_tokens=counted.output_tokens,
                cache_read_input_tokens=counted.cache_read_input_tokens,
                cache_creation_input_tokens=counted.cache_creation_input_tokens,
                usd=usd,
                request_id=request_id,
                at=self.clock().astimezone(UTC),
                estimated=estimated,
            )
            self.out_dir.mkdir(parents=True, exist_ok=True)
            line = row.model_dump_json(exclude=None if estimated else {"estimated"})
            with self._cost_file.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            return row

    def release(self, reservation: Reservation) -> None:
        """Drop a reservation whose call returned no usage. Writes nothing."""
        with self._lock:
            self._open.pop(reservation.id, None)

    def call(
        self, stage: Stage, prompt_version: str, reply_name: str, request: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Steps 1 to 5 of the module docstring; returns the raw reply. The reply's content and
        stop_reason are the stage's business, not the meter's."""
        self.check_request(request)
        model = request["model"]
        max_tokens = request["max_tokens"]
        assert isinstance(model, str) and isinstance(max_tokens, int)  # check_request guarantees both
        input_tokens = self.transport.count_tokens(request)
        reservation = self.reserve(stage, model, input_tokens, max_tokens)
        try:
            reply = self.transport.send(request, reply_name)
        except BaseException as error:
            if may_have_billed(error):
                self.settle(reservation, prompt_version, None, "", estimated=True)
            else:
                self.release(reservation)
            raise
        request_id = reply.get("request_id")
        rid = request_id if isinstance(request_id, str) else ""
        self.settle(reservation, prompt_version, usage_from_reply(reply), rid)
        return reply


def _read_rows(path: Path) -> list[CostRow]:
    """Every row of one cost.jsonl (none if absent). A row that doesn't parse, or a bad `usd`,
    raises MeterError: the meter fails closed rather than under-count."""
    if not path.exists():
        return []
    out: list[CostRow] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            out.append(CostRow.model_validate_json(line, strict=True))
        except ValidationError as e:
            raise MeterError(f"{path}:{n}: unreadable cost row: {e}") from e
    return out
