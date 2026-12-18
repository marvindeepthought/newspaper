"""E4 red tests: "Filter low, rank for the 20" (Kirushanth's card, 18 Dec: "Threshold 6 to 2; bar becomes
80% and must beat keep-all. Firm crime exclusion, then one held-out rerun.").

Written from the card and the contract in pipeline/README.md, "Model pick (E4)", "Filter low, rank for the
20", with the select, scoring-eval and bars contracts (pipeline/selection.py, pipeline/eval/scoring.py and
pipeline/eval/bars.py docstrings) only. What each group checks:

1. `selection.THRESHOLD == 2`; select is otherwise unchanged (rank, tie-breaks, cap 20, 6 per topic,
   2 sports, floor 5). The scoring eval's decision is not excluded and score >= `selection.THRESHOLD`.
2. bars.yaml: `agreement_min_pct: 80` and a new last scoring bar `baseline_margin_min_pct: 0`: on every
   rep, agreement at the threshold minus the keep-all baseline's agreement (every story that rep did not
   mark excluded is in) is at least 0 points; the bar reports the worst rep. `ScoringMetrics` gains
   `baseline_agreement`, the result file `metrics.baseline_agreement.per_rep`. A `fail` on it is a
   quality bar for `pick.fallback_ok`.
3. `score_v2.md` edited in place: the score line says 2 or more lets a story in and higher scores rank it
   first (only the top 20 are shown), no "6 or more" left; the excluded line names crime explicitly,
   including the public or political reaction to it. Every other line stays byte for byte.

Synthetic labels, pages and recorded replies only (pipeline/tests/eval_synthetic.py); no model call, no
socket (pytest-socket).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest

from pipeline import fetch, meter, score, selection
from pipeline.eval import pick, scoring
from pipeline.eval.__main__ import main
from pipeline.eval.bars import BARS_PATH, KEYS, BarResult, BarsError, check_scoring, load_bars, parse_bars
from pipeline.eval.scoring import ScoringMetrics
from pipeline.models import Score
from pipeline.tests import eval_synthetic as syn
from pipeline.tests.test_select import NON_SPORTS, Fx, ctx, decisions, ids

REPO = Path(__file__).resolve().parents[2]
SCORE_V2 = REPO / "pipeline" / "prompts" / "score_v2.md"
MARGIN = "baseline_margin_min_pct"
SCORING_KEYS = ("agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct", MARGIN)
NEW_SCORING_BARS = {"agreement_min_pct": 80, "must_include_min_pct": 90, "excluded_leaks_max": 0,
                    "flips_max_pct": 5, MARGIN: 0}
GIT_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"

# score_v2.md at 7b73daf, before the card: every line but the `- score:` and `- excluded:` lines, joined
# with "\n", and those two lines. Compare with `git show 7b73daf:pipeline/prompts/score_v2.md`.
V2_KEPT_LINES_SHA256 = "611b32cfa122af2da7a7e91d6000d311748c13f47bf9aeceef4539bb2aa4bd18"
V2_OLD_SCORE_LINE_SHA256 = "7c30bf8abda75a1bc307bfc940f556ad495bdf2aeba51107cbd8ac27bd7fb493"
V2_OLD_EXCLUDED_LINE_SHA256 = "c5a2132ed2b26903274a413a70b41e62bfe22ff78efa0c57c41fb0f81cfb9585"


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live model transport and no live page getter can be built in these tests."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; these tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_SHA", GIT_SHA)


# --- helpers ---------------------------------------------------------------------------------------------


def metrics(agreement, baseline, must=((4, 4),) * 3, leaks=(0, 0, 0), flips=None) -> ScoringMetrics:
    """ScoringMetrics with the keep-all baseline (contract: a `baseline_agreement` field, last, default None)."""
    if "baseline_agreement" not in getattr(ScoringMetrics, "__dataclass_fields__", {}):
        pytest.fail("contract: ScoringMetrics has a `baseline_agreement` field (README, Filter low, rank for the 20)")
    n = min(of for _hits, of in agreement)
    return ScoringMetrics(agreement=tuple(agreement), must_include=tuple(must), excluded_leaks=tuple(leaks),
                          flips=flips or (0, n), baseline_agreement=tuple(baseline))  # type: ignore[call-arg]


def margin_of(results: list[BarResult]) -> BarResult:
    found = [r for r in results if r.key == MARGIN]
    assert len(found) == 1, f"check_scoring returns no {MARGIN} result: {[r.key for r in results]}"
    return found[0]


def new_bars_text() -> str:
    return syn.BARS_FIXTURE.read_text(encoding="utf-8")


def result_bar(result: dict[str, Any], key: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = [b for b in result["bars"] if b["key"] == key]
    assert len(found) == 1, f"the result file has no {key} bar: {[b['key'] for b in result['bars']]}"
    return found[0]


def v2_lines() -> list[str]:
    return SCORE_V2.read_text(encoding="utf-8").split("\n")


def one_line(prefix: str) -> str:
    found = [ln for ln in v2_lines() if ln.startswith(prefix)]
    assert len(found) == 1, f"score_v2.md has {len(found)} lines starting {prefix!r}"
    return found[0]


def newest_first(xs: list[str]) -> list[str]:
    """Fx makes each cluster a minute newer than the last, so newest first is the reverse."""
    return list(reversed(xs))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 1. threshold 2; select otherwise unchanged ----------------------------------------------------------


def test_filter_low_threshold_is_2_and_the_other_select_constants_stay():
    assert (selection.THRESHOLD, selection.SPORTS_CAP, selection.TOPIC_CAP, selection.MAX_STORIES,
            selection.FLOOR) == (2, 2, 6, 20, 5)


def test_filter_low_select_keeps_every_eligible_score_of_2_or_more_and_drops_1_and_0(tmp_path: Path):
    """Six eligible at 9 to 2 (more than the floor) all go in; 1 and 0 are below the threshold."""
    fx = Fx()
    kept = [fx.add(f"kept{i}", topic=NON_SPORTS[i], score=s) for i, s in enumerate([9, 7, 5, 4, 3, 2])]
    low = [fx.add(f"low{i}", topic="World", score=s) for i, s in enumerate([1, 0])]
    excluded = fx.add("excluded", topic="India", score=8, excluded=True)
    c = ctx(tmp_path)

    out = fx.run(c)

    assert ids(out) == kept, "every eligible cluster scoring 2 or more, highest first"
    d = decisions(c)
    assert {d[i] for i in kept} == {"kept"}
    assert {d[i] for i in low} == {"threshold"}
    assert d[excluded] == "excluded"


def test_filter_low_select_ranks_low_scores_for_the_20_with_the_caps_and_tie_breaks(tmp_path: Path):
    """23 eligible scoring 2 to 5: 3 Sports at 5 (cap 2), then 4 at 5, 6 at 4, 6 at 3, 4 at 2. Rank by
    score; equal scores and sources go newest first, so the two newest at 2 fill the 20 and the two
    oldest at 2 hit the cap. Topics cycle over the six non-sports topics, so no topic passes 6."""
    fx = Fx()
    sports = [fx.add(f"sport{i}", topic="Sports", score=5) for i in range(3)]
    groups: dict[int, list[str]] = {}
    n = 0
    for s, count in ((5, 4), (4, 6), (3, 6), (2, 4)):
        groups[s] = []
        for _ in range(count):
            groups[s].append(fx.add(f"s{s}-{n}", topic=NON_SPORTS[n % 6], score=s))
            n += 1
    c = ctx(tmp_path)

    out = fx.run(c)

    expected = (newest_first(sports[1:]) + newest_first(groups[5]) + newest_first(groups[4])
                + newest_first(groups[3]) + newest_first(groups[2])[:2])
    assert len(out.stories) == 20
    assert set(ids(out)) == set(expected)
    scores = [s.score for s in out.stories]
    assert scores == sorted(scores, reverse=True), "highest score first"
    assert ids(out)[-2:] == newest_first(groups[2])[:2], "ties at 2: newest first"
    d = decisions(c)
    assert d[sports[0]] == "sports_cap"
    assert {d[i] for i in groups[2][:2]} == {"cap"}
    assert sum(1 for s in out.stories if s.topic == "Sports") == 2
    by_topic = {t: sum(1 for s in out.stories if s.topic == t) for t in NON_SPORTS}
    assert max(by_topic.values()) <= selection.TOPIC_CAP


def test_filter_low_scoring_eval_decision_is_not_excluded_and_score_at_least_2():
    row = syn.make_row("I1", "in")
    assert scoring.decide(syn.score_for(row, 2)) is True
    assert scoring.decide(syn.score_for(row, 1)) is False
    assert scoring.decide(syn.score_for(row, 0)) is False
    assert scoring.decide(syn.score_for(row, 9, excluded=True)) is False
    assert scoring.decide(syn.score_for(row, 2, excluded=True)) is False
    assert scoring.decide(None) is False


# --- 2. bars: 80% and the keep-all margin -----------------------------------------------------------------


def test_filter_low_bars_scoring_keys_add_the_baseline_margin_last():
    assert tuple(KEYS["scoring"]) == SCORING_KEYS


def test_filter_low_bars_fixture_parses_to_80_and_margin_0_with_every_other_bar_unchanged():
    parsed = parse_bars(new_bars_text())
    assert dict(parsed.values["scoring"]) == NEW_SCORING_BARS
    assert dict(parsed.values["summaries"]) == {"unsupported_numbers_max": 0, "invented_facts_max": 0,
                                                "judged_summaries": 36}
    assert dict(parsed.values["judge"]) == {"agree_min": 18, "calibration_grades": 20}


def test_filter_low_bars_file_without_the_margin_key_is_refused_naming_it():
    text = "\n".join(ln for ln in new_bars_text().split("\n") if not ln.startswith(f"  {MARGIN}:"))
    assert MARGIN not in text
    with pytest.raises(BarsError, match=MARGIN):
        parse_bars(text)


def test_filter_low_repo_bars_file_is_80_and_margin_0_with_every_other_bar_unchanged():
    loaded = load_bars(REPO / BARS_PATH)
    assert {s: dict(v) for s, v in loaded.values.items()} == syn.APPROVED_BARS
    assert dict(loaded.values["scoring"]) == NEW_SCORING_BARS


def test_filter_low_compute_metrics_reports_the_keep_all_baseline_per_rep():
    """Keep-all: in when the rep scored the story and did not mark it excluded (threshold 0); a dropped
    story is out. Agreement is at the threshold (2)."""
    m1, i1, i2 = syn.make_row("M1", "must"), syn.make_row("I1", "in"), syn.make_row("I2", "in")
    o1, o2, o3 = syn.make_row("O1", "out"), syn.make_row("O2", "out"), syn.make_row("O3", "out")
    rows = [m1, i1, i2, o1, o2, o3]
    s = syn.score_for

    def rep(*scores: Score) -> dict[str, Score]:
        return {x.cluster_id: x for x in scores}

    reps = [
        # cut: M1 I1 in (right), I2 out (wrong), O1 out, O2 excluded, O3 in (wrong) -> 4/6
        # keep-all: M1 I1 I2 in (right), O1 in (wrong), O2 out, O3 in (wrong)    -> 4/6
        rep(s(m1, 8), s(i1, 2), s(i2, 1), s(o1, 0), s(o2, 5, excluded=True), s(o3, 3)),
        # I2 dropped. cut: 5/6 (I2 wrong). keep-all: M1 I1 right, I2 O1 O2 O3 wrong -> 2/6
        rep(s(m1, 9), s(i1, 4), s(o1, 1), s(o2, 0), s(o3, 0)),
        # cut: all right 6/6. keep-all: M1 I1 I2 right, O1 excluded right, O2 O3 wrong -> 4/6
        rep(s(m1, 8), s(i1, 8), s(i2, 8), s(o1, 0, excluded=True), s(o2, 1), s(o3, 0)),
    ]
    m = scoring.compute_metrics(rows, reps, frozenset({o1.id}))
    assert hasattr(m, "baseline_agreement"), "contract: ScoringMetrics.baseline_agreement"
    assert [tuple(x) for x in getattr(m, "baseline_agreement")] == [(4, 6), (2, 6), (4, 6)]  # noqa: B009
    assert [tuple(x) for x in m.agreement] == [(4, 6), (5, 6), (6, 6)]


def test_filter_low_margin_bar_passes_at_0_points_on_every_rep():
    r = margin_of(check_scoring(parse_bars(new_bars_text()),
                                metrics(agreement=[(17, 20)] * 3, baseline=[(17, 20)] * 3)))
    assert (r.section, r.bar, r.status) == ("scoring", 0, "pass")
    assert (r.value, r.numerator, r.denominator) == (0.0, 0, 20)


def test_filter_low_margin_bar_fails_when_one_rep_is_below_keep_all_and_reports_that_rep():
    r = margin_of(check_scoring(parse_bars(new_bars_text()),
                                metrics(agreement=[(17, 20), (18, 20), (17, 20)],
                                        baseline=[(16, 20), (19, 20), (17, 20)])))
    assert r.status == "fail"
    assert (r.value, r.numerator, r.denominator) == (-5.0, -1, 20)


def test_filter_low_margin_bar_worst_rep_is_the_lowest_margin_over_its_own_n():
    """Margins 2/61 (3.3), 1/50 (2.0), 1/20 (5.0): the worst is rep 2's."""
    r = margin_of(check_scoring(parse_bars(new_bars_text()),
                                metrics(agreement=[(50, 61), (40, 50), (17, 20)],
                                        baseline=[(48, 61), (39, 50), (16, 20)])))
    assert r.status == "pass"
    assert (r.value, r.numerator, r.denominator) == (2.0, 1, 50)


@pytest.mark.parametrize(("agreed", "base", "n", "status"), [
    (17, 16, 20, "pass"),   # 5.0 points exactly
    (18, 17, 21, "fail"),   # 4.8 points
    (19, 16, 20, "pass"),   # 15.0 points
])
def test_filter_low_margin_bar_uses_the_files_value_exactly(agreed: int, base: int, n: int, status: str):
    stricter = parse_bars(new_bars_text().replace(f"  {MARGIN}: 0 ", f"  {MARGIN}: 5 ", 1))
    assert stricter.values["scoring"][MARGIN] == 5
    r = margin_of(check_scoring(stricter, metrics(agreement=[(agreed, n)] * 3, baseline=[(base, n)] * 3)))
    assert (r.bar, r.status, r.numerator, r.denominator) == (5, status, agreed - base, n)
    assert r.value == round((agreed - base) * 100 / n, 1)


def test_filter_low_margin_bar_not_measurable_without_a_baseline_or_with_every_label_missing():
    metrics(agreement=[(1, 1)] * 3, baseline=[(1, 1)] * 3)  # the field exists (contract)
    no_baseline = ScoringMetrics(agreement=((17, 20),) * 3, must_include=((4, 4),) * 3,
                                 excluded_leaks=(0, 0, 0), flips=(0, 20))
    r = margin_of(check_scoring(parse_bars(new_bars_text()), no_baseline))
    assert (r.status, r.value) == ("not_measurable", None) and r.note
    empty = metrics(agreement=[(0, 0)] * 3, baseline=[(0, 0)] * 3, must=[(0, 0)] * 3, flips=(0, 0))
    r = margin_of(check_scoring(parse_bars(new_bars_text()), empty))
    assert (r.status, r.value) == ("not_measurable", None) and r.note


def test_filter_low_check_scoring_lists_the_margin_last_of_the_scoring_bars():
    results = check_scoring(parse_bars(new_bars_text()), metrics(agreement=[(17, 20)] * 3, baseline=[(12, 20)] * 3))
    assert [r.key for r in results if r.section == "scoring"] == list(SCORING_KEYS)


def test_filter_low_result_file_reports_the_baseline_per_rep_and_the_worst_margin(tmp_path: Path, capsys):
    """The recorded scenario (test_eval_scoring.py): every out label scored 0 and not excluded but O3 on
    rep 3, so keep-all agrees on the 11 in labels each rep (rep 3: I2 dropped, O3 excluded) -> 11/19.
    Agreement at 2: 18, 17, 18 of 19 -> margins 7, 6, 7; the worst is 6/19 = 31.6 points."""
    sc = syn.build(tmp_path, missing=["I8"])
    sc.write_reps(sc.sent(sc.heldout), syn.recorded_reps(sc))
    main(sc.argv(split="heldout"))
    capsys.readouterr()
    _path, result = syn.read_result(sc.results)
    assert result["metrics"]["baseline_agreement"] == {"per_rep": [[11, 19]] * 3}
    assert result["metrics"]["agreement"]["per_rep"] == [[18, 19], [17, 19], [18, 19]]
    b = result_bar(result, MARGIN)
    assert (b["section"], b["bar"], b["status"], b["numerator"], b["denominator"], b["value"]) == (
        "scoring", 0, "pass", 6, 19, 31.6)


def test_filter_low_eval_fails_with_exit_8_when_keep_all_beats_the_cut(tmp_path: Path, capsys):
    """Every out label is marked excluded, so keep-all agrees on all 20. The cut misses I1 and I2 (scored 1):
    18/20 = 90% passes the 80% bar, but the margin is -2/20 = -10 points: only the margin bar fails."""
    sc = syn.build(tmp_path)
    decided = {r.id: ((8, False) if r.label in ("must", "in") else (0, True)) for r in sc.heldout}
    decided[sc.row("I1").id] = (1, False)
    decided[sc.row("I2").id] = (1, False)
    sc.write_reps(sc.heldout, [decided] * 3)
    code = main(sc.argv(split="heldout"))
    stdout = capsys.readouterr().out
    path, result = syn.read_result(sc.results)
    assert code == scoring.EXIT_BAR_FAILED
    assert stdout == f"fail {path}: {MARGIN}\n"
    assert result["pass"] is False
    assert result["metrics"]["baseline_agreement"] == {"per_rep": [[20, 20]] * 3}
    assert (result_bar(result, "agreement_min_pct")["status"], result_bar(result, "agreement_min_pct")["value"]) == (
        "pass", 90.0)
    b = result_bar(result, MARGIN)
    assert (b["status"], b["numerator"], b["denominator"], b["value"]) == ("fail", -2, 20, -10.0)


def test_filter_low_all_correct_eval_passes_every_scoring_bar_with_its_margin(tmp_path: Path, capsys):
    """In labels scored 8, out labels 0 and not excluded: agreement 20/20, keep-all 12/20 (the 12 in)."""
    sc = syn.build(tmp_path)
    sc.write_reps(sc.heldout, [sc.correct(sc.heldout)] * 3)
    code = main(sc.argv(split="heldout"))
    capsys.readouterr()
    _path, result = syn.read_result(sc.results)
    assert code == scoring.EXIT_PASS
    assert result["metrics"]["baseline_agreement"] == {"per_rep": [[12, 20]] * 3}
    assert result_bar(result, MARGIN)["value"] == 40.0
    assert [b["key"] for b in result["bars"] if b["section"] == "scoring"] == list(SCORING_KEYS)


def test_filter_low_pick_treats_a_failed_margin_as_a_quality_bar_but_not_measurable_as_final():
    assert pick.fallback_ok("score", [(MARGIN, "fail")]) is True
    assert pick.fallback_ok("score", [("agreement_min_pct", "fail"), (MARGIN, "fail")]) is True
    assert pick.fallback_ok("score", [(MARGIN, "not_measurable")]) is False


# --- 3. score_v2.md, edited in place ----------------------------------------------------------------------


def test_filter_low_prompt_version_stays_score_v2_and_the_file_is_edited_in_place():
    assert score.PROMPT_VERSION == "score_v2"
    assert sha(one_line("- score:")) != V2_OLD_SCORE_LINE_SHA256, "the score line is not edited yet"
    assert sha(one_line("- excluded:")) != V2_OLD_EXCLUDED_LINE_SHA256, "the excluded line is not edited yet"


def test_filter_low_prompt_score_line_says_2_or_more_go_in_and_higher_scores_rank_first():
    line = one_line("- score:")
    assert re.search(r"(?i)\b(2|two) or more\b", line), "2 or more lets a story in"
    assert re.search(r"(?i)\bedition\b", line)
    assert re.search(r"(?i)\bhigher\b", line) and re.search(r"(?i)\brank", line) and re.search(r"(?i)\bfirst\b", line)
    assert re.search(r"(?i)\btop (20|twenty)\b", line), "only the top 20 are shown"
    assert re.search(r"(?i)\b0 to 10\b|\b0\b.*\b10\b", line), "still an integer from 0 to 10"


def test_filter_low_prompt_has_no_6_or_more_left():
    text = SCORE_V2.read_text(encoding="utf-8")
    assert not re.search(r"(?i)\b(6|six) or more\b", text)
    assert not re.search(r"(?i)\b(6|six) or (higher|above)\b|\bat least (6|six)\b", text)


def test_filter_low_prompt_excluded_line_names_crime_including_the_reaction_to_it():
    line = one_line("- excluded:")
    low = line.lower()
    for word in ("celebrity", "crime", "astrology", "cricket", "football", "preview"):
        assert re.search(rf"\b{word}\b", low), word
    assert re.search(r"\bmain subject\b", low), "a story whose main subject is ..."
    for word in ("killing", "attack", "criminal case", "reaction", "public", "political"):
        assert re.search(rf"\b{word}\b", low), word


def test_filter_low_prompt_every_other_line_stays_byte_for_byte():
    lines = v2_lines()
    rest = "\n".join(ln for ln in lines if not (ln.startswith("- score:") or ln.startswith("- excluded:")))
    assert sha(one_line("- score:")) != V2_OLD_SCORE_LINE_SHA256, "the score line is not edited yet"
    assert sha(rest) == V2_KEPT_LINES_SHA256, (
        "only the `- score:` and `- excluded:` lines change; diff with `git show 7b73daf:pipeline/prompts/score_v2.md`")
