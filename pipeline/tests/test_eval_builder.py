"""E1a builder's own unit tests (beside the test author's test_eval_*.py): the score stage's new
`model`/`prompt_version` arguments, the final-URL page getter and the CLI's input checks.

Synthetic inputs only (pipeline/tests/eval_synthetic.py); no network, no paid API.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest

from pipeline import fetch, llm, meter, score
from pipeline.eval import scoring
from pipeline.eval.__main__ import config_from, main, parser
from pipeline.models import Cluster, FeedItem
from pipeline.tests import eval_synthetic as syn


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport was built")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def _cluster() -> Cluster:
    item = FeedItem(source=syn.SOURCE, url=syn.url_for("Q1"), title=syn.title_for("Q1"), description="d",
                    published_at=datetime(2026, 12, 11, tzinfo=UTC))
    return Cluster(id="0" * 16, items=[item])


# --- score stage: model and prompt version are arguments with unchanged defaults ---------------------


def test_build_request_model_defaults_to_llm_model_and_can_be_given():
    prompt = llm.load_prompt(score.PROMPT_VERSION)
    schema = llm.load_schema("score_reply.schema.json")
    assert score.build_request([_cluster()], [], prompt, schema)["model"] == llm.MODEL
    assert score.build_request([_cluster()], [], prompt, schema, model="claude-sonnet-5-5")["model"] == (
        "claude-sonnet-5-5")


def test_score_run_defaults_are_todays_model_and_prompt():
    import inspect

    for fn in (score.run, score.score_batch):
        params = inspect.signature(fn).parameters
        assert params["model"].default == llm.MODEL
        assert params["prompt_version"].default == score.PROMPT_VERSION == "score_v1"


# --- the final-URL getter ------------------------------------------------------------------------------


def test_final_getter_reports_the_url_after_redirects():
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/stories/old":
            return httpx2.Response(301, headers={"Location": f"https://{syn.HOST}/"})
        return httpx2.Response(200, content=b"<html></html>")

    get = fetch.httpx_final_getter(httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=True))
    r = get(f"https://{syn.HOST}/stories/old", {}, 1.0)
    assert (r.status, r.final_url, r.content) == (200, f"https://{syn.HOST}/", b"<html></html>")


# --- CLI input checks: exit 3 before any request --------------------------------------------------------


def _ready(tmp_path: Path) -> syn.Scenario:
    sc = syn.build(tmp_path)
    sc.write_reps(sc.heldout, [sc.correct(sc.heldout)] * 3)
    return sc


def _assert_refused(sc: syn.Scenario, code: int, stdout: str) -> None:
    assert code == scoring.EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()
    assert not (sc.artifacts / "pages.jsonl").exists()


def test_replies_without_pages_is_bad_input(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    argv = sc.argv()
    i = argv.index("--pages")
    del argv[i:i + 2]
    code = main(argv)
    _assert_refused(sc, code, capsys.readouterr().out)


def test_a_model_with_no_price_is_bad_input(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    argv = sc.argv()
    argv[argv.index("--model") + 1] = "no-such-model"
    _assert_refused(sc, main(argv), capsys.readouterr().out)


def test_a_prompt_version_with_no_file_is_bad_input(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    argv = sc.argv()
    argv[argv.index("--prompt") + 1] = "score_v999"
    _assert_refused(sc, main(argv), capsys.readouterr().out)


@pytest.mark.parametrize("now", ["not a time", "2026-12-11T07:00:00"])
def test_a_bad_or_naive_now_is_bad_input(tmp_path: Path, capsys, now: str):
    sc = _ready(tmp_path)
    argv = sc.argv()
    argv[argv.index("--now") + 1] = now
    _assert_refused(sc, main(argv), capsys.readouterr().out)


def test_an_existing_result_file_is_refused_before_any_call(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    assert main(sc.argv()) == scoring.EXIT_PASS
    capsys.readouterr()
    (sc.out / "cost.jsonl").unlink()
    code = main(sc.argv())
    assert code == scoring.EXIT_BAD_INPUT
    assert capsys.readouterr().out.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()


def test_a_cost_file_row_is_charged_once_per_call_across_reps(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    assert main(sc.argv()) == scoring.EXIT_PASS
    capsys.readouterr()
    rows = syn.cost_rows(sc.out)
    assert len(rows) == 2 * scoring.REPS  # 20 stories: 2 batches a rep
    assert {r["model"] for r in rows} == {syn.MODEL}


def test_default_artifacts_folder_is_under_artifacts_eval_named_after_out():
    args = parser().parse_args(["score", "--now", syn.NOW_ARG, "--out", "dev/evals/2026-12-11/123/"])
    config = config_from(args)
    assert config.artifacts_dir == Path("artifacts/eval/123")
    assert (config.split, config.model, config.prompt_version) == ("heldout", llm.MODEL, score.PROMPT_VERSION)
    assert config.excluded_ids_path == scoring.EXCLUDED_IDS_PATH


def test_a_bad_cache_line_stops_the_eval(tmp_path: Path, capsys):
    sc = _ready(tmp_path)
    sc.artifacts.mkdir(parents=True)
    (sc.artifacts / "pages.jsonl").write_text(json.dumps({"id": "x"}) + "\n", encoding="utf-8")
    code = main(sc.argv())
    assert code == scoring.EXIT_ERROR
    assert capsys.readouterr().out.startswith("error:")
    assert list(sc.results.glob("*.json")) == []


# --- must-include with no scored must label: not measurable and fails on either split (bars.py) ------


def test_a_dev_split_whose_must_labels_are_all_missing_fails_must_include(tmp_path: Path, capsys):
    sc = syn.build(tmp_path, dev_must=True, missing=["D3"])  # D3 is the dev half's only must label
    sent = sc.sent(sc.dev)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    code = main(sc.argv(split="dev"))
    capsys.readouterr()
    _, result = syn.read_result(sc.results)
    must = next(b for b in result["bars"] if b["key"] == "must_include_min_pct")
    assert (must["status"], must["numerator"], must["denominator"]) == ("not_measurable", 0, 0)
    assert (result["pass"], result["gate"], code) == (False, False, scoring.EXIT_BAR_FAILED)
    assert not hasattr(scoring, "_dev_without_must"), "no dev-only exception to the bars contract"


def test_a_passing_dev_result_is_still_not_a_gate(tmp_path: Path, capsys):
    sc = syn.build(tmp_path, dev_must=True)
    sc.write_reps(sc.dev, [sc.correct(sc.dev)] * 3)
    assert main(sc.argv(split="dev")) == scoring.EXIT_PASS
    capsys.readouterr()
    _, result = syn.read_result(sc.results)
    assert (result["split"], result["pass"], result["gate"]) == ("dev", True, False)
