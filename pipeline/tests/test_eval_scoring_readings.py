"""E1a red tests that rest on readings still waiting on the owner's card.

Grouped here, one class per reading, so a different answer changes only this file:

1. Excluded leaks are counted from an owner-supplied ids file, `config/testset/excluded_ids.json`
   (`--excluded-ids`); without it the leaks bar is not measurable and fails.
2. Every scoring bar must hold on every one of the 3 reps: the bar is checked on the worst rep
   (not a majority vote across reps).
3. The default split is `heldout`.

Source: the step-0 contract (pipeline/eval/scoring.py "Reps", "Excluded leaks need ground truth the
labels don't carry", "Which labels"; pipeline/README.md "Scoring eval (E1a)"). Synthetic inputs and
recorded replies only (pipeline/tests/eval_synthetic.py).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline import fetch, meter
from pipeline.eval import scoring
from pipeline.eval.__main__ import main
from pipeline.eval.bars import BarResult, Bars, check_scoring, parse_bars
from pipeline.eval.scoring import EXCLUDED_IDS_PATH, EvalError, ScoringMetrics, load_excluded_ids
from pipeline.tests import eval_synthetic as syn


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; the E1a tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_SHA", "0" * 40)


def bar(results: list[BarResult] | list[dict], key: str):
    for r in results:
        if (r["key"] if isinstance(r, dict) else r.key) == key:
            return r
    raise AssertionError(f"no bar {key}")


def all_correct_run(tmp_path: Path, capsys, *, excluded_file: bool = True, split: str | None = "heldout"):
    sc = syn.build(tmp_path, excluded_file=excluded_file)
    rows = sc.heldout if split in (None, "heldout") else sc.dev
    sc.write_reps(rows, [sc.correct(rows)] * 3)
    code = main(sc.argv(split=split, excluded=excluded_file))
    stdout = capsys.readouterr().out
    return sc, code, stdout


class TestReadingExcludedIdsFromOwnerFile:
    """Reading 1: excluded-topic labels are named by the owner's `config/testset/excluded_ids.json`."""

    def test_reading1_default_excluded_ids_path_is_the_owners_testset_file(self, tmp_path: Path):
        assert EXCLUDED_IDS_PATH == Path("config/testset/excluded_ids.json")
        assert load_excluded_ids(tmp_path / "absent.json", []) is None

    def test_reading1_load_excluded_ids_reads_out_label_ids(self, tmp_path: Path):
        o1, o2, i1 = syn.make_row("O1", "out"), syn.make_row("O2", "out"), syn.make_row("I1", "in")
        path = syn.write_excluded(tmp_path / "excluded_ids.json", [o1])
        assert load_excluded_ids(path, [o1, o2, i1]) == frozenset({o1.id})

    @pytest.mark.parametrize("label", ["in", "must"])
    def test_reading1_an_excluded_id_that_is_not_an_out_label_is_bad_input(self, tmp_path: Path, label: str):
        o1, other = syn.make_row("O1", "out"), syn.make_row("X1", label)
        path = syn.write_excluded(tmp_path / "excluded_ids.json", [o1, other])
        with pytest.raises(EvalError):
            load_excluded_ids(path, [o1, other])

    def test_reading1_an_excluded_id_not_in_the_labels_is_bad_input(self, tmp_path: Path):
        o1, stray = syn.make_row("O1", "out"), syn.make_row("Z9", "out")
        path = syn.write_excluded(tmp_path / "excluded_ids.json", [o1, stray])
        with pytest.raises(EvalError):
            load_excluded_ids(path, [o1])

    @pytest.mark.parametrize("text", [
        "{not json", "[]", '{"version": 2, "ids": []}', '{"version": 1}', '{"version": 1, "ids": "abc"}',
        '{"version": 1, "ids": [1, 2]}',
    ])
    def test_reading1_a_broken_excluded_ids_file_is_bad_input(self, tmp_path: Path, text: str):
        path = tmp_path / "excluded_ids.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(EvalError):
            load_excluded_ids(path, [syn.make_row("O1", "out")])

    def test_reading1_ids_cover_all_labels_not_only_the_split(self, tmp_path: Path):
        """The file may name a dev `out` label in a held-out run (it is checked against all labels)."""
        held, dev = syn.make_row("O1", "out"), syn.make_row("D2", "out")
        path = syn.write_excluded(tmp_path / "excluded_ids.json", [held, dev])
        assert load_excluded_ids(path, [held, dev]) == frozenset({held.id, dev.id})

    def test_reading1_only_listed_out_labels_decided_in_are_leaks(self):
        listed, unlisted = syn.make_row("O1", "out"), syn.make_row("O2", "out")
        reps = [{syn.cluster_id(r): syn.score_for(r, 9) for r in (listed, unlisted)}] * 3
        m = scoring.compute_metrics([listed, unlisted], reps, frozenset({listed.id}))
        assert m.excluded_leaks is not None and list(m.excluded_leaks) == [1, 1, 1]

    def test_reading1_without_the_file_leaks_bar_is_not_measurable_and_the_eval_fails(self, tmp_path: Path, capsys):
        sc, code, stdout = all_correct_run(tmp_path, capsys, excluded_file=False)
        path, result = syn.read_result(sc.results)
        assert code == scoring.EXIT_BAR_FAILED == 8
        assert stdout.startswith(f"fail {path}:")
        assert "excluded_leaks_max" in stdout
        assert result["pass"] is False
        assert result["excluded_ids_sha256"] is None
        assert result["metrics"]["excluded_leaks"]["measured"] is False
        leaks = bar(result["bars"], "excluded_leaks_max")
        assert leaks["status"] == "not_measurable" and leaks["value"] is None and leaks["note"]
        for key in ("agreement_min_pct", "must_include_min_pct", "flips_max_pct"):
            assert bar(result["bars"], key)["status"] == "pass"

    def test_reading1_a_bad_excluded_ids_file_stops_the_cli_before_any_call(self, tmp_path: Path, capsys):
        sc = syn.build(tmp_path)
        sc.write_reps(sc.heldout, [sc.correct(sc.heldout)] * 3)
        syn.write_excluded(sc.excluded_ids, [sc.row("O1"), sc.row("I1")])  # I1 is an `in` label
        code = main(sc.argv(split="heldout"))
        stdout = capsys.readouterr().out
        assert code == scoring.EXIT_BAD_INPUT
        assert stdout.startswith("error:")
        assert not (sc.out / "cost.jsonl").exists()
        assert list(sc.results.glob("*.json")) == []


class TestReadingEveryBarOnEveryRep:
    """Reading 2: a scoring bar passes only if it holds on each of the 3 reps (worst rep)."""

    def approved(self) -> Bars:
        return parse_bars(syn.BARS_FIXTURE.read_text(encoding="utf-8"))

    def test_reading2_agreement_checked_on_the_lowest_rep(self):
        m = ScoringMetrics(agreement=((20, 20), (20, 20), (15, 20)), must_include=((4, 4),) * 3,
                           excluded_leaks=(0, 0, 0), flips=(0, 20))
        r = bar(check_scoring(self.approved(), m), "agreement_min_pct")
        assert r.status == "fail"
        assert (r.numerator, r.denominator, r.value) == (15, 20, 75.0)

    def test_reading2_must_include_checked_on_the_lowest_rep(self):
        m = ScoringMetrics(agreement=((20, 20),) * 3, must_include=((10, 10), (8, 10), (10, 10)),
                           excluded_leaks=(0, 0, 0), flips=(0, 20))
        r = bar(check_scoring(self.approved(), m), "must_include_min_pct")
        assert r.status == "fail"
        assert (r.numerator, r.denominator) == (8, 10)

    def test_reading2_leaks_checked_on_the_rep_with_most_leaks(self):
        m = ScoringMetrics(agreement=((20, 20),) * 3, must_include=((4, 4),) * 3,
                           excluded_leaks=(0, 0, 2), flips=(0, 20))
        r = bar(check_scoring(self.approved(), m), "excluded_leaks_max")
        assert r.status == "fail" and r.value == 2

    def test_reading2_every_rep_passing_passes(self):
        if "baseline_agreement" not in ScoringMetrics.__dataclass_fields__:
            pytest.fail("contract: ScoringMetrics.baseline_agreement (README, Filter low, rank for the 20)")
        m = ScoringMetrics(agreement=((18, 20), (17, 20), (19, 20)), must_include=((9, 10), (10, 10), (9, 10)),
                           excluded_leaks=(0, 0, 0), flips=(1, 20),
                           baseline_agreement=((12, 20),) * 3)  # type: ignore[call-arg]
        results = check_scoring(self.approved(), m)
        assert all(r.status == "pass" for r in results if r.section == "scoring")
        assert bar(results, "agreement_min_pct").numerator == 17

    def test_reading2_recorded_run_fails_on_its_worst_reps(self, tmp_path: Path, capsys):
        sc = syn.build(tmp_path, missing=["I8"])
        sc.write_reps(sc.sent(sc.heldout), syn.recorded_reps(sc))
        code = main(sc.argv(split="heldout"))
        stdout = capsys.readouterr().out
        path, result = syn.read_result(sc.results)
        assert code == scoring.EXIT_BAR_FAILED
        assert result["pass"] is False
        assert stdout.startswith(f"fail {path}:") and stdout.endswith("\n") and stdout.count("\n") == 1
        failing = stdout.split(":", 1)[1]
        for key in ("must_include_min_pct", "excluded_leaks_max", "flips_max_pct"):
            assert key in failing
        assert "agreement_min_pct" not in failing
        agreement = bar(result["bars"], "agreement_min_pct")
        assert (agreement["status"], agreement["numerator"], agreement["denominator"], agreement["value"]) == (
            "pass", 17, 19, 89.5)
        must = bar(result["bars"], "must_include_min_pct")
        assert (must["status"], must["numerator"], must["denominator"], must["value"]) == ("fail", 3, 4, 75.0)
        leaks = bar(result["bars"], "excluded_leaks_max")
        assert (leaks["status"], leaks["value"]) == ("fail", 1)
        flips = bar(result["bars"], "flips_max_pct")
        assert (flips["status"], flips["numerator"], flips["denominator"], flips["value"]) == ("fail", 4, 19, 21.1)


class TestReadingDefaultSplitIsHeldout:
    """Reading 3: with no `--split`, the eval runs the held-out half and its result is a gate."""

    def test_reading3_no_split_flag_runs_the_heldout_half(self, tmp_path: Path, capsys):
        sc, code, stdout = all_correct_run(tmp_path, capsys, split=None)
        path, result = syn.read_result(sc.results)
        assert code == scoring.EXIT_PASS
        assert path.name.startswith("score-heldout-")
        assert result["split"] == "heldout"
        assert result["gate"] is True
        assert result["counts"]["labels"] == len(sc.heldout)
        text = json.dumps(result)
        assert sc.row("D1").id not in text and sc.row("D2").id not in text
