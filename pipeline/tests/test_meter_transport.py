"""H5 live transport, unit level (docs/issues.md H5: "SDK silent retries are off except the TDD's 2
on 429/5xx"; TDD section 10; contract: the `retry_allowed` and `AnthropicTransport` docstrings in
pipeline/meter.py, head 48a21b2; reviewer report on PR 78).

Black-box. No network: pytest-socket is on, the SDK client is always a fake object, and no test
builds a real `anthropic.Anthropic` (the only constructor test runs with the key variable unset,
where the contract says no client is built). SDK error objects are built from in-memory
`httpx2` requests and responses; nothing is sent. Fixed clock; no sleeps; no article text.

Price arithmetic uses config/prices.toml's Haiku 5.5 rates (USD per million tokens), as in
test_meter_unit.py: standard cache write 5m 0.125, 1h 0.20; over 100,000 prompt tokens 0.625 and
1.00.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest

from pipeline import meter as m
from pipeline.meter import (
    ALLOWED_REQUEST_KEYS,
    API_CONNECT_TIMEOUT_S,
    API_MAX_RETRIES,
    API_TIMEOUT_S,
    AnthropicTransport,
    MeterError,
    retry_allowed,
)
from pipeline.tests.test_meter_unit import (
    FakeTransport,
    haiku_worst,
    make_meter,
    per_m,
    reply,
    request,
    rows,
    run_dir,
)

API_URL = "https://api.anthropic.com/v1/messages"


# ---------------------------------------------------------------- SDK-shaped errors and a fake client


def http_request() -> httpx2.Request:
    return httpx2.Request("POST", API_URL)


def status_error(status: int, should_retry: str | None = None) -> anthropic.APIStatusError:
    headers = {} if should_retry is None else {"x-should-retry": should_retry}
    response = httpx2.Response(status, headers=headers, request=http_request())
    return anthropic.APIStatusError(f"HTTP {status}", response=response, body=None)


def timeout_error() -> anthropic.APITimeoutError:
    return anthropic.APITimeoutError(request=http_request())


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=http_request())


class FakeCount:
    def __init__(self, input_tokens: object) -> None:
        self.input_tokens = input_tokens


class FakeMessage:
    """Shaped like the SDK's Message: `to_dict()` and `_request_id`."""

    def __init__(self, body: dict[str, Any], request_id: str | None) -> None:
        self._body = body
        if request_id is not None:
            self._request_id = request_id

    def to_dict(self) -> dict[str, Any]:
        return dict(self._body)


class FakeMessages:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def count_tokens(self, **kwargs: Any) -> Any:
        self.owner.count_calls.append(kwargs)
        if self.owner.error is not None:
            raise self.owner.error
        return FakeCount(self.owner.input_tokens)

    def create(self, **kwargs: Any) -> Any:
        self.owner.create_calls.append(kwargs)
        if self.owner.error is not None:
            raise self.owner.error
        return self.owner.message


MESSAGE_BODY: dict[str, Any] = {
    "id": "msg_fake_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-5-5",
    "content": [{"type": "text", "text": "{}"}],
    "stop_reason": "end_turn",
    "usage": {
        "input_tokens": 1_000,
        "output_tokens": 200,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    },
}


class FakeClient:
    """Any object with `messages.count_tokens(**kw)` and `messages.create(**kw)` (contract)."""

    def __init__(
        self,
        input_tokens: object = 1_234,
        error: BaseException | None = None,
        request_id: str | None = "req_fake_1",
    ) -> None:
        self.input_tokens = input_tokens
        self.error = error
        self.message = FakeMessage(MESSAGE_BODY, request_id)
        self.count_calls: list[dict[str, Any]] = []
        self.create_calls: list[dict[str, Any]] = []
        self.messages = FakeMessages(self)


# ---------------------------------------------------------------- criterion: retry rule per status


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, 529, 599])
def test_retry_rule_429_and_5xx_are_retried(status: int) -> None:
    assert retry_allowed(status_error(status)) is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 409, 413, 422])
def test_retry_rule_4xx_other_than_429_is_not_retried(status: int) -> None:
    """Includes 408 and 409, which the SDK retries by default."""
    assert retry_allowed(status_error(status)) is False


@pytest.mark.parametrize("status", [400, 408, 409])
def test_retry_rule_4xx_is_not_retried_even_with_x_should_retry_true(status: int) -> None:
    assert retry_allowed(status_error(status, should_retry="true")) is False


@pytest.mark.parametrize("status", [429, 500, 529])
def test_retry_rule_x_should_retry_false_stops_a_429_or_5xx_retry(status: int) -> None:
    assert retry_allowed(status_error(status, should_retry="false")) is False


def test_retry_rule_specific_sdk_subclasses_follow_their_status() -> None:
    def sub(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
        return cls("e", response=httpx2.Response(status, request=http_request()), body=None)

    assert retry_allowed(sub(anthropic.RateLimitError, 429)) is True
    assert retry_allowed(sub(anthropic.InternalServerError, 500)) is True
    assert retry_allowed(sub(anthropic.BadRequestError, 400)) is False
    assert retry_allowed(sub(anthropic.RequestTimeoutError, 408)) is False
    assert retry_allowed(sub(anthropic.ConflictError, 409)) is False


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(timeout_error(), id="APITimeoutError"),
        pytest.param(connection_error(), id="APIConnectionError"),
        pytest.param(anthropic.RetryableError("retry me"), id="RetryableError"),
        pytest.param(RuntimeError("boom"), id="RuntimeError"),
        pytest.param(ValueError("bad"), id="ValueError"),
    ],
)
def test_retry_rule_timeouts_connection_errors_and_anything_else_are_not_retried(error: BaseException) -> None:
    assert retry_allowed(error) is False


def test_retry_rule_follows_the_cause_chain() -> None:
    def wrapped(cause: BaseException) -> RuntimeError:
        outer = RuntimeError("wrapper")
        outer.__cause__ = cause
        return outer

    assert retry_allowed(wrapped(status_error(429))) is True
    assert retry_allowed(wrapped(wrapped(status_error(503)))) is True
    assert retry_allowed(wrapped(status_error(400))) is False
    assert retry_allowed(wrapped(timeout_error())) is False


# ---------------------------------------------------------------- criterion: retry count cap


def test_retry_count_cap_is_two_and_transport_adds_no_retry_layer() -> None:
    """At most 2 retries (TDD section 10) live in the SDK client's max_retries; `send` itself makes
    exactly one client call even on a retryable status, so nothing multiplies the SDK's 3 attempts."""
    assert API_MAX_RETRIES == 2
    assert (API_TIMEOUT_S, API_CONNECT_TIMEOUT_S) == (600.0, 5.0)
    for status in (429, 500, 529):
        client = FakeClient(error=status_error(status))
        assert retry_allowed(client.error) is True  # type: ignore[arg-type]
        with pytest.raises(anthropic.APIStatusError):
            AnthropicTransport(client).send(request(), "score-0")
        assert len(client.create_calls) == 1


def test_retry_count_count_tokens_adds_no_retry_layer() -> None:
    client = FakeClient(error=status_error(529))
    with pytest.raises(anthropic.APIStatusError) as info:
        AnthropicTransport(client).count_tokens(request())
    assert info.value is client.error
    assert len(client.count_calls) == 1


# ---------------------------------------------------------------- criterion: no retry on 400/401/403/404/408/409


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 409])
def test_no_retry_on_400_401_403_404_408_409_send_raises_at_once(status: int) -> None:
    error = status_error(status)
    client = FakeClient(error=error)
    with pytest.raises(anthropic.APIStatusError) as info:
        AnthropicTransport(client).send(request(), "score-0")
    assert info.value is error, "SDK errors propagate unchanged"
    assert len(client.create_calls) == 1
    assert retry_allowed(error) is False


@pytest.mark.parametrize("error", [timeout_error(), connection_error()], ids=["timeout", "connection"])
def test_no_retry_on_timeout_or_connection_error_send_raises_at_once(error: BaseException) -> None:
    client = FakeClient(error=error)
    with pytest.raises(type(error)) as info:
        AnthropicTransport(client).send(request(), "score-0")
    assert info.value is error
    assert len(client.create_calls) == 1


# ---------------------------------------------------------------- criterion: count_tokens returns input_tokens


def test_count_tokens_returns_the_clients_input_tokens() -> None:
    client = FakeClient(input_tokens=4_321)
    assert AnthropicTransport(client).count_tokens(request()) == 4_321


def test_count_tokens_passes_only_model_system_messages_output_config_the_request_has() -> None:
    req = request()  # model, max_tokens, system, messages
    client = FakeClient()
    AnthropicTransport(client).count_tokens(req)
    assert client.count_calls == [{"model": req["model"], "system": req["system"], "messages": req["messages"]}]

    schema = {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    req2 = request(output_config=schema)
    del req2["system"]
    client2 = FakeClient()
    AnthropicTransport(client2).count_tokens(req2)
    assert client2.count_calls == [{"model": req2["model"], "messages": req2["messages"], "output_config": schema}]


def test_count_tokens_zero_is_allowed() -> None:
    assert AnthropicTransport(FakeClient(input_tokens=0)).count_tokens(request()) == 0


@pytest.mark.parametrize("bad", [-1, 1.5, "12", None, True, float("nan")], ids=repr)
def test_count_tokens_unreadable_count_raises_meter_error(bad: object) -> None:
    with pytest.raises(MeterError):
        AnthropicTransport(FakeClient(input_tokens=bad)).count_tokens(request())


# ---------------------------------------------------------------- criterion: send passes only allowed fields


def test_send_passes_only_the_requests_allowlisted_fields() -> None:
    schema = {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    req = request(output_config=schema)
    assert set(req) == ALLOWED_REQUEST_KEYS
    client = FakeClient()
    AnthropicTransport(client).send(req, "score-0")
    assert client.create_calls == [req]


def test_send_does_not_send_reply_name_stream_or_extra_options() -> None:
    client = FakeClient()
    AnthropicTransport(client).send(request(), "score-0")
    [kwargs] = client.create_calls
    assert set(kwargs) <= ALLOWED_REQUEST_KEYS
    for banned in ("stream", "extra_headers", "extra_body", "extra_query", "timeout", "reply_name", "metadata"):
        assert banned not in kwargs
    assert "score-0" not in repr(kwargs)


def test_send_never_forwards_a_key_outside_the_allowlist() -> None:
    """The meter refuses such requests first; the transport must not forward them either."""
    client = FakeClient()
    req = request(stream=True, temperature=0.0)
    try:
        AnthropicTransport(client).send(req, "score-0")
    except MeterError:
        pass
    for kwargs in client.create_calls:
        assert set(kwargs) <= ALLOWED_REQUEST_KEYS
    assert client.create_calls == [request()] or client.create_calls == []
    assert len(client.create_calls) <= 1


def test_send_returns_the_message_as_a_mapping_with_request_id() -> None:
    out = AnthropicTransport(FakeClient(request_id="req_abc")).send(request(), "score-0")
    assert isinstance(out, Mapping)
    assert out["request_id"] == "req_abc"
    assert {k: v for k, v in out.items() if k != "request_id"} == MESSAGE_BODY


def test_send_request_id_is_none_when_the_message_has_none() -> None:
    out = AnthropicTransport(FakeClient(request_id=None)).send(request(), "score-0")
    assert out["request_id"] is None
    assert out["usage"] == MESSAGE_BODY["usage"]


def test_send_reply_usage_is_readable_by_the_meter() -> None:
    out = AnthropicTransport(FakeClient()).send(request(), "score-0")
    u = m.usage_from_reply(out)
    assert u is not None and (u.input_tokens, u.output_tokens) == (1_000, 200)


# ---------------------------------------------------------------- criterion: key from ANTHROPIC_API_KEY only


@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_key_missing_or_empty_api_key_raises_meter_error_and_builds_no_client(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if value is not None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    # Other credential sources the SDK would read must not stand in for the key.
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "not-a-real-token")
    with pytest.raises(MeterError):
        AnthropicTransport()


# ---------------------------------------------------------------- criterion: 1h vs 5m cache-write pricing


def cache_reply(input_tokens: int, output_tokens: int, cache_5m: int, cache_1h: int) -> dict[str, Any]:
    return reply(
        {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": cache_5m + cache_1h,
            "cache_creation": {"ephemeral_5m_input_tokens": cache_5m, "ephemeral_1h_input_tokens": cache_1h},
        }
    )


def settle_one(tmp_path: Path, r: dict[str, Any]) -> dict[str, Any]:
    meter, _ = make_meter(tmp_path, FakeTransport(replies=[r]))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=1_000))
    [row] = rows(run_dir(tmp_path))
    return row


def test_cache_pricing_1h_writes_are_priced_at_the_1h_rate(tmp_path: Path) -> None:
    row = settle_one(tmp_path, cache_reply(1_000, 200, cache_5m=0, cache_1h=10_000))
    expected = per_m(1_000, 0.10) + per_m(200, 0.50) + per_m(10_000, 0.20)
    assert row["usd"] == pytest.approx(expected)  # $0.0022, not $0.00145 at the 5m rate
    assert row["cache_creation_input_tokens"] == 10_000


def test_cache_pricing_mixed_5m_and_1h_writes_each_at_their_own_rate(tmp_path: Path) -> None:
    row = settle_one(tmp_path, cache_reply(1_000, 200, cache_5m=4_000, cache_1h=6_000))
    expected = per_m(1_000, 0.10) + per_m(200, 0.50) + per_m(4_000, 0.125) + per_m(6_000, 0.20)
    assert row["usd"] == pytest.approx(expected)
    assert row["cache_creation_input_tokens"] == 10_000


def test_cache_pricing_1h_writes_over_100k_use_the_long_context_1h_rate(tmp_path: Path) -> None:
    """95K input + 10K 1h write = 105K prompt tokens: the whole request at long-context rates."""
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=1_000, replies=[cache_reply(95_000, 100, 0, 10_000)]))
    meter.call(stage="score", prompt_version="score_v1", reply_name="score-0", request=request(max_tokens=1_000))
    [row] = rows(run_dir(tmp_path))
    expected = per_m(95_000, 0.50) + per_m(100, 2.50) + per_m(10_000, 1.00)
    assert row["usd"] == pytest.approx(expected)


# ---------------------------------------------------------------- criterion: estimated cost row on a post-send error


MAY_HAVE_BILLED = [
    pytest.param(timeout_error(), id="timeout"),
    pytest.param(connection_error(), id="connection"),
    pytest.param(status_error(500), id="500"),
    pytest.param(status_error(529), id="529"),
    pytest.param(status_error(429), id="429"),
    pytest.param(status_error(408), id="408"),
    pytest.param(status_error(409), id="409"),
]


@pytest.mark.parametrize("error", MAY_HAVE_BILLED)
def test_estimated_row_after_a_send_that_may_have_billed(tmp_path: Path, error: Exception) -> None:
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=1_000, send_error=error))
    with pytest.raises(type(error)) as info:
        meter.call(
            stage="summarise", prompt_version="summarise_v1", reply_name="s-0", request=request(max_tokens=4_000)
        )
    assert info.value is error, "the error is re-raised"
    [row] = rows(run_dir(tmp_path))
    assert row["usd"] == pytest.approx(haiku_worst(1_000, 4_000)), "charged at the reservation's worst case"
    assert row["estimated"] is True
    assert (row["stage"], row["prompt_version"], row["model"]) == ("summarise", "summarise_v1", "claude-haiku-5-5")


def test_estimated_row_counts_toward_the_run_cap(tmp_path: Path) -> None:
    """$0.6002 estimated after a timeout; a second $0.6002 reservation would pass $1."""
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=1_000, send_error=timeout_error()))
    with pytest.raises(anthropic.APITimeoutError):
        meter.call(
            stage="summarise", prompt_version="summarise_v1", reply_name="s-0", request=request(max_tokens=1_200_000)
        )
    assert meter.run_spent() == pytest.approx(haiku_worst(1_000, 1_200_000))
    with pytest.raises(m.CostCapError):
        meter.reserve("summarise", "claude-haiku-5-5", 1_000, 1_200_000)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
def test_estimated_row_not_written_when_a_4xx_proves_nothing_was_billed(tmp_path: Path, status: int) -> None:
    """Guard for the other half of the rule: these release the reservation and write nothing."""
    error = status_error(status)
    meter, _ = make_meter(tmp_path, FakeTransport(tokens=1_000, send_error=error))
    with pytest.raises(anthropic.APIStatusError):
        meter.call(
            stage="summarise", prompt_version="summarise_v1", reply_name="s-0", request=request(max_tokens=1_200_000)
        )
    assert rows(run_dir(tmp_path)) == []
    meter.reserve("summarise", "claude-haiku-5-5", 1_000, 1_200_000)
