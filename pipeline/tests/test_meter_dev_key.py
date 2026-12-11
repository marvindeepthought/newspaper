"""O5 KEY RULE (owner's open card, 10 Dec): how the test key reaches the meter in dev-run.yml.

This whole file is one group, written on the card's recommended reading: the meter also accepts
`ANTHROPIC_API_KEY_DEV` when `ANTHROPIC_API_KEY` is unset, and both set raises `MeterError`
(pipeline/README.md, "Dev runs", Secrets). If the owner chooses otherwise, drop this file (and the
"KEY RULE" section of tests/workflows/test_dev_run.py).

Dummy keys only; the real client is built but never sends (no socket; pytest-socket is on).
"""
from __future__ import annotations

import pytest

from pipeline import meter as m
from pipeline.meter import AnthropicTransport, MeterError

LIVE = "sk-ant-dummy-live-key-not-real-1111"
DEV = "sk-ant-dummy-dev-key-not-real-2222"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_DEV", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")


def test_key_rule_dev_key_is_used_when_the_live_key_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY_DEV", DEV)
    client = AnthropicTransport().client
    assert client.api_key == DEV
    assert str(client.base_url).rstrip("/") == m.DEFAULT_API_BASE_URL


def test_key_rule_dev_key_is_used_when_the_live_key_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty variable is unset for this rule (the meter already treats an empty key as missing)."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY_DEV", DEV)
    assert AnthropicTransport().client.api_key == DEV


def test_key_rule_both_keys_set_raises_meter_error_without_either_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", LIVE)
    monkeypatch.setenv("ANTHROPIC_API_KEY_DEV", DEV)
    with pytest.raises(MeterError) as info:
        AnthropicTransport()
    assert LIVE not in str(info.value) and DEV not in str(info.value)
