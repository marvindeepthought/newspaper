"""E4 "Models at launch (his card, 18 Dec)": Haiku scores (and clusters), Sonnet summarises.

Written by the test author from pipeline/README.md, "Models at launch (his card, 18 Dec)", only.
Offline: recorded replies written by the test (synthetic words on a `.test` host, never fetched
article text); no test opens a socket (pytest-socket) or calls a model.

Criteria, one or more tests each:
1. Per-step model constants: `llm.MODEL` stays Haiku (cluster, score); `llm.SUMMARISE_MODEL` is Sonnet
   (`test_c1_*`).
2. summarise's default model is `llm.SUMMARISE_MODEL`; score's stays `llm.MODEL` (`test_c2_*`).
3. The daily run's summarise requests and cost rows carry Sonnet; cluster and score carry Haiku
   (`test_c3_*`, an offline `python -m pipeline run` with `--dump-requests`).
4. `config/prices.toml` prices Sonnet and the meter prices a Sonnet row (`test_c4_*`).
5. The eval CLIs' explicit model args are unaffected: pick still tries Haiku then Sonnet (`test_c5_*`).
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest

from pipeline import llm, score, summarise
from pipeline.__main__ import main
from pipeline.eval import pick
from pipeline.meter import Usage, cost_usd, load_prices
from pipeline.tests.test_orchestrate import Fixture, jsonl

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
# Sonnet 5.5 standard rates, USD per million tokens (config/prices.toml).
SONNET_IN, SONNET_OUT = 2.00, 10.00
HAIKU_IN, HAIKU_OUT = 0.10, 0.50


# --- 1. per-step model constants ------------------------------------------------------------------


def test_c1_llm_model_stays_haiku_for_cluster_and_score() -> None:
    assert llm.MODEL == HAIKU


def test_c1_llm_summarise_model_is_sonnet() -> None:
    assert getattr(llm, "SUMMARISE_MODEL", None) == SONNET


# --- 2. defaults per step -------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["build_request", "summarise_story", "run"])
def test_c2_summarise_default_model_is_summarise_model(name: str) -> None:
    default = inspect.signature(getattr(summarise, name)).parameters["model"].default
    assert default == getattr(llm, "SUMMARISE_MODEL", None) == SONNET


@pytest.mark.parametrize("name", ["build_request", "score_batch", "run"])
def test_c2_score_default_model_stays_llm_model(name: str) -> None:
    assert inspect.signature(getattr(score, name)).parameters["model"].default == llm.MODEL == HAIKU


# --- 3. the daily run, offline --------------------------------------------------------------------


def _set_recorded_model(replies: Path, pattern: str, model: str) -> None:
    """Recordings made by the launch pipeline name the model that made them."""
    for p in replies.glob(pattern):
        data = json.loads(p.read_text(encoding="utf-8"))
        data["model"] = model
        p.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def launch_run(tmp_path: Path) -> tuple[Fixture, Path]:
    fx = Fixture(tmp_path)
    _set_recorded_model(fx.replies, "summarise-*.json", SONNET)
    dump = tmp_path / "dump"
    assert main(fx.argv(fx.v1, "--dump-requests", str(dump))) == 0
    return fx, dump


def _dumped(dump: Path) -> dict[str, Any]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(dump.glob("*.json"))}


def test_c3_daily_run_summarise_requests_are_sonnet(launch_run: tuple[Fixture, Path]) -> None:
    fx, dump = launch_run
    sent = _dumped(dump)
    summ = {k: v["model"] for k, v in sent.items() if k.startswith("summarise-")}
    assert sorted(summ) == sorted(f"summarise-{sid}" for sid in fx.ids)
    assert set(summ.values()) == {SONNET}


def test_c3_daily_run_cluster_and_score_requests_stay_haiku(launch_run: tuple[Fixture, Path]) -> None:
    _, dump = launch_run
    sent = _dumped(dump)
    assert sent["cluster-0"]["model"] == HAIKU
    assert sent["score-0"]["model"] == HAIKU


def test_c3_daily_run_cost_rows_carry_the_step_model(launch_run: tuple[Fixture, Path]) -> None:
    fx, _ = launch_run
    rows = jsonl(fx.v1 / "cost.jsonl")
    by_stage = {(r["stage"], r["model"]) for r in rows}
    assert by_stage == {("cluster", HAIKU), ("score", HAIKU), ("summarise", SONNET)}
    assert sum(r["stage"] == "summarise" for r in rows) == len(fx.ids)


def test_c3_daily_run_summarise_rows_are_priced_at_sonnet_rates(launch_run: tuple[Fixture, Path]) -> None:
    fx, _ = launch_run
    rows = jsonl(fx.v1 / "cost.jsonl")
    # Every recorded reply in the fixture reports 100 input and 20 output tokens.
    sonnet_usd = (100 * SONNET_IN + 20 * SONNET_OUT) / 1_000_000
    haiku_usd = (100 * HAIKU_IN + 20 * HAIKU_OUT) / 1_000_000
    for r in rows:
        want = sonnet_usd if r["stage"] == "summarise" else haiku_usd
        assert r["usd"] == pytest.approx(want, abs=1e-9), r


# --- 4. price entry -------------------------------------------------------------------------------


def test_c4_prices_toml_has_a_sonnet_entry() -> None:
    table = load_prices(llm.PRICES_FILE)
    assert SONNET in table.models
    std = table.models[SONNET].standard
    assert (std.input, std.output) == (SONNET_IN, SONNET_OUT)


def test_c4_meter_prices_a_sonnet_row() -> None:
    table = load_prices(llm.PRICES_FILE)
    usage = Usage(input_tokens=10_000, output_tokens=1_000, cache_read_input_tokens=0,
                  cache_creation_input_tokens=0)
    assert cost_usd(table, SONNET, usage) == pytest.approx((10_000 * SONNET_IN + 1_000 * SONNET_OUT) / 1e6)


# --- 5. evals unaffected --------------------------------------------------------------------------


def test_c5_pick_still_tries_haiku_then_sonnet() -> None:
    assert pick.CANDIDATES == (HAIKU, SONNET)


def test_c5_explicit_model_arg_still_wins_in_summarise_build_request() -> None:
    from pipeline.tests.test_summarise import A, body, prompt, schema, story
    req = summarise.build_request(story(A), body(A), [], prompt(), schema(), model=HAIKU)
    assert req["model"] == HAIKU
