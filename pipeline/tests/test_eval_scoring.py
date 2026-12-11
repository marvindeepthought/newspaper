"""E1a red tests: the scoring eval runner, metrics, missing labels and the result file.

Written from issue E1a (GitHub #40), TDD section 12 ("Model evals"), docs/decisions.md and the
step-0 contract only (pipeline/eval/scoring.py, pages.py, bars.py, __main__.py docstrings and
pipeline/README.md "Scoring eval (E1a)"). Every input is synthetic (pipeline/tests/eval_synthetic.py)
and every model reply is a recorded file written into the test's tmp folder: no paid API, no network.

Tests whose expectation rests on a reading still waiting on the owner's card (excluded ids from an
owner-supplied file, every bar on every rep, heldout as the default split) live in
test_eval_scoring_readings.py, so they can change on their own.

Criteria (issue E1a):
  C1 Unit (recorded): a scoring run reports agreement, must-include recall, excluded leaks and flip rate.
  C2 Unit: a label whose story URL no longer resolves is excluded and reported; the bar is computed
     on the rest and the result states how many were missing. Fetched text is cached only in the
     run's artifact.
  C3 Check: bars.yaml holds the approved bars (test_eval_bars.py).
  C4 Check: a result file records model, prompt version, every bar and cost.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pipeline import fetch, meter
from pipeline.eval import scoring
from pipeline.eval.__main__ import main
from pipeline.eval.bars import KEYS
from pipeline.eval.pages import Blurb, PageResponse, fetch_blurbs
from pipeline.ids import story_id
from pipeline.models import ClusterOutput, Score
from pipeline.selection import THRESHOLD
from pipeline.tests import eval_synthetic as syn

GIT_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live model transport and no live page getter can be built in these tests."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; the E1a tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_SHA", GIT_SHA)


# --- the recorded scenario ----------------------------------------------------------------------
#
# 20 held-out labels (M1-M4 must, I1-I8 in, O1-O8 out), 2 dev labels. I8 has no page (missing),
# so 19 are scored. Excluded-topic ids: O1, O2 (and dev D2).
#   rep 1: I1 scored 4 (out)                               -> agreement 18/19, must 4/4, leaks 0
#   rep 2: M1 scored 5 (out); O1 scored 8, not excluded    -> agreement 17/19, must 3/4, leaks 1
#   rep 3: I2 left out of the reply (dropped after the retry); O3 scored 9 but excluded (out)
#                                                          -> agreement 18/19, must 4/4, leaks 0
# Flips (decision not the same in all 3 reps): I1, M1, O1, I2 -> 4 of 19.
# Calls: 19 clusters = 2 batches per rep, plus rep 3's one retry = 7.


@pytest.fixture
def recorded(tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture):
    """The recorded scenario, run once when the test calls it (so a failure is the test's, not setup's)."""

    def go():
        caplog.set_level(logging.DEBUG)
        sc = syn.build(tmp_path, missing=["I8"])
        sc.write_reps(sc.sent(sc.heldout), syn.recorded_reps(sc))
        code = main(sc.argv(split="heldout"))
        stdout = capsys.readouterr().out
        path, result = syn.read_result(sc.results)
        return sc, code, stdout, path, result, caplog.text

    return go


def config_for(sc: syn.Scenario, split: str = "heldout", **over: object) -> scoring.EvalConfig:
    values: dict[str, object] = dict(
        now=syn.NOW, out_dir=sc.out, split=split, model=syn.MODEL, prompt_version=syn.PROMPT,
        labels_path=sc.labels, manifest_path=sc.manifest, bars_path=sc.bars, excluded_ids_path=sc.excluded_ids,
        results_dir=sc.results, artifacts_dir=sc.artifacts, sources_file=sc.sources, replies_dir=sc.replies,
        pages_dir=sc.pages,
    )
    values.update(over)
    return scoring.EvalConfig(**values)  # type: ignore[arg-type]


# --- C1: a recorded scoring run reports agreement, must-include, excluded leaks and flip rate -----


def test_c1_recorded_run_reports_agreement_per_rep(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    assert result["metrics"]["agreement"]["per_rep"] == [[18, 19], [17, 19], [18, 19]]


def test_c1_recorded_run_reports_must_include_recall_per_rep(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    assert result["metrics"]["must_include"]["per_rep"] == [[4, 4], [3, 4], [4, 4]]


def test_c1_recorded_run_reports_excluded_leaks_per_rep(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    assert result["metrics"]["excluded_leaks"] == {"per_rep": [0, 1, 0], "measured": True}


def test_c1_recorded_run_reports_flip_rate_across_reps(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    assert result["metrics"]["flips"] == [4, 19]


def test_c1_recorded_run_reports_a_dropped_story_by_rep_and_id(recorded):
    sc, _code, _out, _path, result, _log = recorded()
    assert result["dropped"] == [{"rep": 3, "id": sc.row("I2").id}]


def test_c1_recorded_run_scores_each_rep_into_its_own_folder(recorded):
    sc, _code, _out, _path, _result, _log = recorded()
    lines = {}
    for k in (1, 2, 3):
        score_file = sc.out / f"rep-{k}" / "score.jsonl"
        assert score_file.is_file(), f"rep-{k}/score.jsonl not written"
        lines[k] = [json.loads(x) for x in score_file.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [len(lines[k]) for k in (1, 2, 3)] == [19, 19, 18]
    dropped_cluster = story_id(sc.row("I2").url)
    log3 = (sc.out / "rep-3" / "log.jsonl").read_text(encoding="utf-8")
    assert any(json.loads(x).get("id") == dropped_cluster and json.loads(x).get("decision") == "refused"
               for x in log3.splitlines() if x.strip())


def test_c1_recorded_run_uses_only_recorded_replies_one_cost_file_for_all_reps(recorded):
    sc, _code, _out, _path, _result, _log = recorded()
    rows = syn.cost_rows(sc.out)
    assert len(rows) == 7  # 2 batches x 3 reps + rep 3's retry
    assert all(str(r["request_id"]).startswith("req_synthetic_") for r in rows)
    assert all(r["model"] == syn.MODEL and r["prompt_version"] == syn.PROMPT for r in rows)


def test_c1_decide_in_at_threshold_and_not_excluded():
    row = syn.make_row("X1", "in")
    assert scoring.decide(syn.score_for(row, THRESHOLD)) is True
    assert scoring.decide(syn.score_for(row, 10)) is True
    assert scoring.decide(syn.score_for(row, THRESHOLD - 1)) is False
    assert scoring.decide(syn.score_for(row, 9, excluded=True)) is False
    assert scoring.decide(None) is False  # dropped (refused) story is out


def test_c1_compute_metrics_counts_agreement_recall_leaks_and_flips():
    m1, i1 = syn.make_row("M1", "must"), syn.make_row("I1", "in")
    o1, o2, o3 = syn.make_row("O1", "out"), syn.make_row("O2", "out"), syn.make_row("O3", "out")
    rows = [m1, i1, o1, o2, o3]
    s = syn.score_for

    def rep(*scores: Score) -> dict[str, Score]:
        return {sc.cluster_id: sc for sc in scores}

    reps = [
        rep(s(m1, 8), s(i1, 8), s(o1, 2), s(o2, 2), s(o3, 7)),  # O3 in: wrong, but not a listed id
        rep(s(m1, 5), s(i1, 8), s(o1, 8), s(o2, 2), s(o3, 2)),  # M1 out, O1 in: a leak
        rep(s(m1, 8), s(o1, 2), s(o2, 9, excluded=True), s(o3, 2)),  # I1 dropped: out
    ]
    m = scoring.compute_metrics(rows, reps, frozenset({o1.id}))
    assert [tuple(x) for x in m.agreement] == [(4, 5), (3, 5), (4, 5)]
    assert [tuple(x) for x in m.must_include] == [(1, 1), (0, 1), (1, 1)]
    assert m.excluded_leaks is not None and list(m.excluded_leaks) == [0, 1, 0]
    assert tuple(m.flips) == (4, 5)


def test_c1_compute_metrics_leaks_not_measurable_without_excluded_ids():
    row = syn.make_row("O1", "out")
    reps = [{syn.cluster_id(row): syn.score_for(row, 8)}] * scoring.REPS
    m = scoring.compute_metrics([row], reps, None)
    assert m.excluded_leaks is None
    assert [tuple(x) for x in m.agreement] == [(0, 1)] * scoring.REPS


def test_c1_clusters_for_one_single_item_cluster_per_found_blurb(tmp_path: Path):
    a, b = syn.make_row("A1", "in"), syn.make_row("B1", "out")
    blurbs = {
        a.id: Blurb(label_id=a.id, ok=True, text="a short synthetic blurb", reason=None),
        b.id: Blurb(label_id=b.id, ok=False, text=None, reason="gone"),
    }
    out = scoring.clusters_for([a, b], blurbs, syn.NOW)
    assert isinstance(out, ClusterOutput)
    assert len(out.clusters) == 1
    cluster = out.clusters[0]
    assert cluster.id == story_id(a.url) and cluster.id.startswith(a.id)
    assert len(cluster.items) == 1
    item = cluster.items[0]
    assert (item.source, item.url, item.title) == (a.source, a.url, a.title)
    assert item.description == "a short synthetic blurb"
    assert item.published_at == syn.NOW


def test_c1_select_rows_by_split(tmp_path: Path):
    sc = syn.build(tmp_path)
    held = scoring.select_rows(config_for(sc, "heldout"))
    dev = scoring.select_rows(config_for(sc, "dev"))
    assert [r.id for r in held] == sorted(r.id for r in sc.heldout)
    assert [r.id for r in dev] == sorted(r.id for r in sc.dev)


# --- C2: a label whose URL no longer resolves is excluded and reported --------------------------


def test_c2_missing_label_is_listed_by_id_and_reason_and_counted(recorded):
    sc, _code, _out, _path, result, _log = recorded()
    i8 = sc.row("I8").id
    assert result["missing"] == [{"id": i8, "reason": "no_page_file"}]
    assert result["counts"]["labels"] == 20
    assert result["counts"]["missing"] == 1
    assert result["counts"]["scored"] == 19
    assert result["counts"]["by_label"] == {
        "must": {"labels": 4, "missing": 0},
        "in": {"labels": 8, "missing": 1},
        "out": {"labels": 8, "missing": 0},
    }


def test_c2_missing_label_is_never_sent_to_the_model(tmp_path: Path, capsys):
    sc = syn.build(tmp_path, missing=["I8"])
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    dump = tmp_path / "dumps"
    code = main(sc.argv("--dump-requests", str(dump), split="heldout"))
    capsys.readouterr()
    assert code == scoring.EXIT_PASS
    dumped = "\n".join(p.read_text(encoding="utf-8") for p in sorted(dump.rglob("*.json")))
    assert dumped, "no request was dumped"
    assert story_id(sc.row("I8").url) not in dumped
    assert story_id(sc.row("I1").url) in dumped
    for k in (1, 2, 3):
        assert sc.row("I8").id not in (sc.out / f"rep-{k}" / "score.jsonl").read_text(encoding="utf-8")


def test_c2_gone_url_is_excluded_bar_computed_on_the_rest_missing_count_stated(tmp_path: Path, capsys):
    """I8's page now answers 404. The blurbs are fetched (online, a fake getter) into the run's
    artifact folder; the eval then reuses that cache, so I8 is missing as `gone` even though an
    offline page exists for it, and every metric is over the other 19."""
    sc = syn.build(tmp_path)
    gone = sc.row("I8")
    names = {r.id: n for n, r in sc.by_name.items()}

    def get(url: str, headers: dict[str, str], timeout: float) -> PageResponse:
        if url.endswith("/robots.txt"):
            return PageResponse(404, url, b"")
        if url == gone.url:
            return PageResponse(404, url, b"not found")
        row_id = story_id(url)[:12]
        return PageResponse(200, url, syn.page_html(names[row_id]).encode("utf-8"))

    sc.artifacts.mkdir(parents=True)
    fetched = fetch_blurbs(sc.heldout, frozenset({syn.HOST}), sc.artifacts, get=get)
    assert fetched[gone.id].ok is False and fetched[gone.id].reason == "gone"

    rest = [r for r in sc.heldout if r.id != gone.id]
    sc.write_reps(rest, [sc.correct(rest)] * 3)
    code = main(sc.argv(split="heldout"))
    capsys.readouterr()
    _path, result = syn.read_result(sc.results)
    assert code == scoring.EXIT_PASS
    assert result["missing"] == [{"id": gone.id, "reason": "gone"}]
    assert result["counts"]["missing"] == 1
    assert result["metrics"]["agreement"]["per_rep"] == [[19, 19]] * 3
    assert result["metrics"]["flips"] == [0, 19]
    agreement = next(b for b in result["bars"] if b["key"] == "agreement_min_pct")
    assert (agreement["numerator"], agreement["denominator"]) == (19, 19)


def test_c2_fetched_text_is_cached_only_in_the_runs_artifacts_dir(recorded):
    sc, _code, stdout, _path, _result, log_text = recorded()
    cache = sc.artifacts / "pages.jsonl"
    assert cache.is_file(), "the blurb cache <artifacts>/pages.jsonl was not written"
    assert syn.BLURB_MARK in cache.read_text(encoding="utf-8")
    holders = syn.files_containing(sc.root, syn.BLURB_MARK, skip=[sc.pages])
    assert holders == [cache], f"blurb text found outside the artifacts cache: {holders}"
    assert syn.BLURB_MARK not in stdout
    assert syn.BLURB_MARK not in log_text


def test_c2_raw_html_is_never_written_anywhere(recorded):
    sc, _code, stdout, _path, _result, log_text = recorded()
    assert syn.files_containing(sc.root, syn.RAW_MARK, skip=[sc.pages]) == []
    assert syn.RAW_MARK not in stdout and syn.RAW_MARK not in log_text


def test_c2_cache_lines_record_each_outcome(recorded):
    sc, _code, _out, _path, _result, _log = recorded()
    lines = [json.loads(x) for x in (sc.artifacts / "pages.jsonl").read_text(encoding="utf-8").splitlines()
             if x.strip()]
    by_id = {line["id"]: line for line in lines}
    assert set(by_id) == {r.id for r in sc.heldout}
    for line in lines:
        assert set(line) == {"id", "status", "reason", "blurb"}
    assert by_id[sc.row("I8").id]["blurb"] is None
    assert by_id[sc.row("I8").id]["reason"] == "no_page_file"
    assert by_id[sc.row("M1").id]["blurb"] == syn.blurb_for("M1")


@pytest.mark.parametrize("where", ["out", "results"])
def test_c2_cli_refuses_an_artifacts_dir_inside_out_or_results(tmp_path: Path, capsys, where: str):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    inside = (sc.out if where == "out" else sc.results) / "cache"
    argv = sc.argv(split="heldout")
    argv[argv.index("--artifacts") + 1] = str(inside)
    code = main(argv)
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists(), "a model call was made before the artifacts check"
    assert not (inside / "pages.jsonl").exists()


def test_c2_cli_refuses_an_artifacts_dir_in_the_working_tree_outside_artifacts(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    sc = syn.build(tmp_path / "eval")
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    argv = sc.argv(split="heldout")
    argv[argv.index("--artifacts") + 1] = str(work / "committed" / "cache")
    code = main(argv)
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()
    assert not (work / "committed" / "cache" / "pages.jsonl").exists()


# --- C4: the result file records model, prompt version, every bar and cost ----------------------


def test_c4_result_file_name_has_split_model_prompt_and_utc_minute(recorded):
    sc, _code, _out, path, _result, _log = recorded()
    assert path == sc.results / f"score-heldout-{syn.MODEL}-{syn.PROMPT}-{syn.NOW_STAMP}.json"


def test_c4_result_path_from_config(tmp_path: Path):
    sc = syn.build(tmp_path)
    assert scoring.result_path(config_for(sc, "dev")) == (
        sc.results / f"score-dev-{syn.MODEL}-{syn.PROMPT}-{syn.NOW_STAMP}.json")


def test_c4_result_records_model_and_prompt_version(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    assert result["model"] == syn.MODEL
    assert result["prompt_version"] == syn.PROMPT
    assert result["version"] == scoring.RESULT_VERSION == 1
    assert result["kind"] == "score"
    assert result["reps"] == scoring.REPS == 3
    assert datetime.fromisoformat(result["now"]).astimezone(UTC) == syn.NOW.astimezone(UTC)


def test_c4_result_records_every_bar_of_every_section(recorded):
    _sc, _code, _out, _path, result, _log = recorded()
    bars = result["bars"]
    expected = [(section, key) for section in KEYS for key in KEYS[section]]
    assert sorted((b["section"], b["key"]) for b in bars) == sorted(expected)
    for b in bars:
        assert set(b) >= {"section", "key", "bar", "value", "numerator", "denominator", "status", "note"}
        assert b["bar"] == syn.APPROVED_BARS[b["section"]][b["key"]]
        if b["section"] in ("summaries", "judge"):
            assert b["status"] == "not_in_this_eval"


def test_c4_result_records_cost_summed_from_the_cost_file(recorded):
    sc, _code, _out, _path, result, _log = recorded()
    rows = syn.cost_rows(sc.out)
    cost = result["cost"]
    assert cost["calls"] == len(rows) == 7
    assert cost["usd"] == pytest.approx(sum(r["usd"] for r in rows))
    assert cost["usd"] > 0
    assert cost["estimated_calls"] == 0
    assert cost["input_tokens"] == 7 * syn.USAGE["input_tokens"]
    assert cost["output_tokens"] == 7 * syn.USAGE["output_tokens"]
    assert cost["cache_read_input_tokens"] == 0
    assert cost["cache_creation_input_tokens"] == 0


def test_c4_result_records_input_hashes_and_git_sha(recorded):
    sc, _code, _out, _path, result, _log = recorded()

    def sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    assert result["labels_sha256"] == sha(sc.labels)
    assert result["manifest_sha256"] == sha(sc.manifest)
    assert result["bars_sha256"] == sha(sc.bars)
    assert result["excluded_ids_sha256"] == sha(sc.excluded_ids)
    assert result["git_sha"] == GIT_SHA


def test_c4_result_format_sorted_keys_two_space_indent_trailing_newline(recorded):
    _sc, _code, _out, path, result, _log = recorded()
    text = path.read_text(encoding="utf-8")
    assert text == json.dumps(result, indent=2, sort_keys=True) + "\n"


def test_c4_result_holds_no_title_url_blurb_or_reason(recorded):
    sc, _code, _out, path, _result, _log = recorded()
    text = path.read_text(encoding="utf-8")
    for row in sc.by_name.values():
        assert row.title not in text
        assert row.url not in text
    assert syn.HOST not in text
    assert syn.BLURB_MARK not in text
    assert syn.REASON_MARK not in text


def test_c4_heldout_result_never_shows_which_stories_were_wrong(recorded):
    sc, _code, _out, path, result, _log = recorded()
    assert result["gate"] is True
    assert result["per_story"] is None
    text = path.read_text(encoding="utf-8")
    for name in ("I1", "M1", "O1", "O3"):  # decided wrong (or excluded) in some rep, never dropped/missing
        assert sc.row(name).id not in text


def test_c4_dev_result_is_not_a_gate_and_has_per_story_detail(tmp_path: Path, capsys):
    sc = syn.build(tmp_path, dev_must=True)  # D1 in, D2 out, D3 must: every scoring bar measurable
    sc.write_reps(sc.dev, [sc.correct(sc.dev)] * 3)
    code = main(sc.argv(split="dev"))
    capsys.readouterr()
    path, result = syn.read_result(sc.results)
    assert path.name == f"score-dev-{syn.MODEL}-{syn.PROMPT}-{syn.NOW_STAMP}.json"
    assert code == scoring.EXIT_PASS
    assert result["split"] == "dev"
    assert result["gate"] is False
    assert result["counts"]["labels"] == 3
    assert result["per_story"] is not None
    detail = json.dumps(result["per_story"])
    assert all(sc.row(n).id in detail for n in ("D1", "D2", "D3"))
    text = path.read_text(encoding="utf-8")
    assert not any(r.id in text for r in sc.heldout), "a dev result names a held-out id"


def test_c3_dev_split_without_must_label_makes_must_include_not_measurable_and_fails(tmp_path: Path, capsys):
    """bars.py contract: must count 0 -> `not_measurable`, which fails, on either split (no dev exception)."""
    sc = syn.build(tmp_path)  # dev is D1 in, D2 out: no must label
    sc.write_reps(sc.dev, [sc.correct(sc.dev)] * 3)
    code = main(sc.argv(split="dev"))
    stdout = capsys.readouterr().out
    path, result = syn.read_result(sc.results)
    must = next(b for b in result["bars"] if b["key"] == "must_include_min_pct")
    assert (must["status"], must["numerator"], must["denominator"]) == ("not_measurable", 0, 0)
    assert result["pass"] is False
    assert code == scoring.EXIT_BAR_FAILED == 8
    assert stdout.startswith(f"fail {path}: ") and "must_include_min_pct" in stdout


def test_c4_write_result_refuses_to_overwrite(tmp_path: Path):
    path = tmp_path / "results" / "score-dev-m-p-20261211T0130Z.json"
    first = {"version": 1, "kind": "score", "b": [1, 2], "a": None}
    assert scoring.write_result(first, path) == path
    assert path.read_text(encoding="utf-8") == json.dumps(first, indent=2, sort_keys=True) + "\n"
    with pytest.raises(scoring.EvalError):
        scoring.write_result({"version": 1, "kind": "other"}, path)
    assert json.loads(path.read_text(encoding="utf-8")) == first


# --- exit codes and the stdout line (scoring.py "Exit codes") ------------------------------------


def test_exit_pass_when_every_scoring_bar_passes(tmp_path: Path, capsys):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    path, result = syn.read_result(sc.results)
    assert code == scoring.EXIT_PASS == 0
    assert stdout == f"pass {path}\n"
    assert result["pass"] is True
    assert all(b["status"] == "pass" for b in result["bars"] if b["section"] == "scoring")


def test_exit_cost_cap_writes_no_result(tmp_path: Path, capsys):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    pricey = dict(syn.USAGE, output_tokens=3_000_000)  # $1.50 a call against the $1 run cap
    sc.write_reps(sent, [sc.correct(sent)] * 3, usage=pricey)
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_COST_CAP == 2
    assert stdout.startswith("error:")
    assert list(sc.results.glob("*.json")) == []


def test_exit_bad_labels_file_requests_nothing(tmp_path: Path, capsys):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    sc.labels.write_text(sc.labels.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8")
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_BAD_INPUT == 3
    assert stdout.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()
    assert not (sc.artifacts / "pages.jsonl").exists()
    assert list(sc.results.glob("*.json")) == []


def test_exit_bad_bars_file_requests_nothing(tmp_path: Path, capsys):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    sc.bars.write_text(sc.bars.read_text(encoding="utf-8").replace("agreement_min_pct: 85", "agreement_min_pct: 85.0"),
                       encoding="utf-8")
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_BAD_INPUT
    assert stdout.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()


def test_exit_missing_recorded_reply_is_an_error_never_a_live_call(tmp_path: Path, capsys):
    sc = syn.build(tmp_path)
    sent = sc.sent(sc.heldout)
    sc.write_reps(sent, [sc.correct(sent)] * 3)
    (sc.replies / "rep-2" / "score-1.json").unlink()
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    assert code == scoring.EXIT_ERROR == 1
    assert stdout.startswith("error:")
    assert list(sc.results.glob("*.json")) == []
