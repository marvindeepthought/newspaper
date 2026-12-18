"""E1a red tests: the bars file and its checks (pipeline/eval/bars.py).

Criterion C3 (issue E1a): `pipeline/eval/bars.yaml` holds the approved bars: 85% agreement, 90%
must-include, 0 excluded leaks, at most 5% flips, 0 unsupported numbers, 0 invented facts and at
most 3 minor issues in 60 summaries, judge trusted at 18 of 20 or more (TDD section 12, approved
7 Dec). Since then: 36 judged, not 60 (Kirushanth's card, 11 Dec, "Match production, judge at least
36"), and `minor_issues_max` is no longer a bar (Kirushanth's card, 13 Dec, "Judge gates major issues
only"): minor issues are reported in the summaries result, never barred. And agreement is at least 80%,
not 85%, plus a new scoring bar `baseline_margin_min_pct: 0` (Kirushanth's card, 18 Dec, "Filter low,
rank for the 20"; its checks are in test_filter_low.py).

bars.yaml is protected (docs/gates.md G4) and written by the builder in step 3 under the owner's
label, so the parser is tested against a fixture copy of the README draft
(fixtures/eval/bars_approved.yaml), and the repo file is checked against the approved values and
the README draft once it exists (red until then).

The comparison tests here hold every rep at the same value, so they don't depend on how reps are
combined; the worst-rep reading is tested in test_eval_scoring_readings.py.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from pipeline.eval import bars as bars_mod
from pipeline.eval.bars import BARS_PATH, KEYS, SECTIONS, BarResult, BarsError, check_scoring, load_bars, parse_bars
from pipeline.eval.scoring import ScoringMetrics
from pipeline.tests import eval_synthetic as syn

REPO = Path(__file__).resolve().parents[2]
FIXTURE_TEXT = syn.BARS_FIXTURE.read_text(encoding="utf-8")


def readme_draft() -> str:
    text = (REPO / "pipeline" / "README.md").read_text(encoding="utf-8")
    section = text.split("### `pipeline/eval/bars.yaml`", 1)[1]
    block = section.split("```yaml\n", 1)[1].split("```", 1)[0]
    return block


def approved() -> bars_mod.Bars:
    return parse_bars(FIXTURE_TEXT)


def metrics(agreement=(17, 20), must=(9, 10), leaks: int | None = 0, flips=(1, 20)) -> ScoringMetrics:
    return ScoringMetrics(agreement=(agreement,) * 3, must_include=(must,) * 3,
                          excluded_leaks=None if leaks is None else (leaks,) * 3, flips=flips)


def by_key(results: list[BarResult]) -> dict[str, BarResult]:
    return {r.key: r for r in results}


# --- C3: the approved bars ------------------------------------------------------------------------


def test_c3_parse_bars_reads_every_approved_bar():
    parsed = approved()
    assert parsed.version == bars_mod.BARS_VERSION == 1
    assert {s: dict(parsed.values[s]) for s in SECTIONS} == syn.APPROVED_BARS


@pytest.mark.parametrize(("section", "key", "value"), [
    ("scoring", "agreement_min_pct", 80),
    ("scoring", "must_include_min_pct", 90),
    ("scoring", "excluded_leaks_max", 0),
    ("scoring", "flips_max_pct", 5),
    ("scoring", "baseline_margin_min_pct", 0),
    ("summaries", "unsupported_numbers_max", 0),
    ("summaries", "invented_facts_max", 0),
    ("summaries", "judged_summaries", 36),
    ("judge", "agree_min", 18),
    ("judge", "calibration_grades", 20),
])
def test_c3_parse_bars_each_approved_value(section: str, key: str, value: int):
    assert approved().values[section][key] == value


def test_c3_repo_bars_file_holds_the_approved_bars():
    path = REPO / BARS_PATH
    assert path.is_file(), f"{BARS_PATH} is not written yet (step 3, under approved-by-owner)"
    loaded = load_bars(path)
    assert loaded.version == 1
    assert {s: dict(loaded.values[s]) for s in SECTIONS} == syn.APPROVED_BARS


def test_c3_repo_bars_file_is_exactly_the_readme_draft():
    path = REPO / BARS_PATH
    assert path.is_file(), f"{BARS_PATH} is not written yet (step 3, under approved-by-owner)"
    assert path.read_text(encoding="utf-8") == readme_draft()


def test_c3_summaries_keys_are_the_major_issue_bars_only():
    """Kirushanth's card, 13 Dec, "Judge gates major issues only": minor issues are not a bar."""
    assert tuple(KEYS["summaries"]) == ("unsupported_numbers_max", "invented_facts_max", "judged_summaries")
    assert "minor_issues_max" not in approved().values["summaries"]


def test_c3_parse_bars_refuses_a_stale_minor_issues_bar():
    """A bars file still holding the old minor bar is refused (unknown key), never silently ignored."""
    text = FIXTURE_TEXT.replace("  judged_summaries: 36", "  minor_issues_max: 3\n  judged_summaries: 36", 1)
    assert "minor_issues_max" in text
    with pytest.raises(BarsError, match="minor_issues_max"):
        parse_bars(text)


def test_c3_load_bars_reads_a_file(tmp_path: Path):
    path = tmp_path / "bars.yaml"
    path.write_text(FIXTURE_TEXT, encoding="utf-8")
    assert load_bars(path) == approved()


def test_c3_load_bars_missing_file_raises_file_not_found(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_bars(tmp_path / "absent.yaml")


def test_c3_parse_bars_allows_blank_lines_comments_and_trailing_comments():
    text = "\n# heading\n\nversion: 1\n" + "\n".join(
        f"{section}:\n" + "".join(f"  {key}: {syn.APPROVED_BARS[section][key]}  # note\n" for key in KEYS[section])
        + "\n   # indented comment\n"
        for section in SECTIONS)
    parsed = parse_bars(text)
    assert {s: dict(parsed.values[s]) for s in SECTIONS} == syn.APPROVED_BARS


def _replace_line(text: str, old: str, new: str) -> tuple[str, int]:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(old):
            lines[i] = new
            return "\n".join(lines), i + 1
    raise AssertionError(f"fixture has no line starting {old!r}")


@pytest.mark.parametrize("bad", [
    "  agreement_min_pct: 85.0",
    "  agreement_min_pct: -85",
    "  agreement_min_pct: +85",
    "  agreement_min_pct: 8_5",
    "  agreement_min_pct: 85%",
    "  agreement_min_pct: eighty",
    "  agreement_min_pct:",
    "   agreement_min_pct: 85",
    " agreement_min_pct: 85",
    "\tagreement_min_pct: 85",
    "agreement_min_pct: 85",
    "  agreement_min_pct: 85 trailing",
])
def test_c3_parse_bars_refuses_a_bad_line_naming_its_number(bad: str):
    text, number = _replace_line(FIXTURE_TEXT, "  agreement_min_pct:", bad)
    with pytest.raises(BarsError, match=rf"(?<!\d){number}(?!\d)"):
        parse_bars(text)


@pytest.mark.parametrize("bad", ["version: 2", "version: one", " version: 1"])
def test_c3_parse_bars_refuses_a_bad_version_line(bad: str):
    text, number = _replace_line(FIXTURE_TEXT, "version:", bad)
    with pytest.raises(BarsError, match=rf"(?<!\d){number}(?!\d)"):
        parse_bars(text)


def test_c3_parse_bars_refuses_an_unknown_section():
    with pytest.raises(BarsError):
        parse_bars(FIXTURE_TEXT + "latency:\n  agreement_min_pct: 1\n")


def test_c3_parse_bars_refuses_an_unknown_key():
    text, _ = _replace_line(FIXTURE_TEXT, "  flips_max_pct:", "  flip_max_pct: 5")
    with pytest.raises(BarsError):
        parse_bars(text)


def test_c3_parse_bars_refuses_a_missing_key():
    text = "\n".join(line for line in FIXTURE_TEXT.split("\n") if not line.startswith("  agree_min:"))
    with pytest.raises(BarsError, match="agree_min"):
        parse_bars(text)


def test_c3_parse_bars_refuses_a_missing_section():
    lines = FIXTURE_TEXT.split("\n")
    start = lines.index("judge:")
    text = "\n".join(lines[:start] + [line for line in lines[start + 1:] if not line.startswith("  ")])
    with pytest.raises(BarsError, match="judge"):
        parse_bars(text)


def test_c3_parse_bars_refuses_a_repeated_key():
    text = FIXTURE_TEXT.replace("  flips_max_pct: 5", "  flips_max_pct: 5\n  flips_max_pct: 4", 1)
    with pytest.raises(BarsError):
        parse_bars(text)


def test_c3_parse_bars_refuses_a_repeated_section():
    with pytest.raises(BarsError):
        parse_bars(FIXTURE_TEXT + "judge:\n  agree_min: 18\n  calibration_grades: 20\n")


def test_c3_parse_bars_refuses_a_missing_version():
    text = "\n".join(line for line in FIXTURE_TEXT.split("\n") if not line.startswith("version:"))
    with pytest.raises(BarsError):
        parse_bars(text)


def test_c3_parse_bars_refuses_a_key_outside_a_section():
    with pytest.raises(BarsError):
        parse_bars("version: 1\n  agreement_min_pct: 85\n" + FIXTURE_TEXT.split("version: 1\n", 1)[1])


# --- the comparisons (exact integer arithmetic) ---------------------------------------------------


def test_check_scoring_one_result_per_bar_in_keys_order():
    results = check_scoring(approved(), metrics())
    assert [(r.section, r.key) for r in results] == [(s, k) for s in SECTIONS for k in KEYS[s]]
    for r in results:
        assert r.bar == syn.APPROVED_BARS[r.section][r.key]


def test_check_scoring_summary_and_judge_bars_are_not_in_this_eval():
    for r in check_scoring(approved(), metrics()):
        if r.section in ("summaries", "judge"):
            assert r.status == "not_in_this_eval"
            assert r.value is None


@pytest.mark.parametrize(("agreed", "n", "status"), [
    (16, 20, "pass"),   # 80% exactly
    (80, 100, "pass"),
    (79, 100, "fail"),
    (15, 19, "fail"),   # 78.9%
    (49, 61, "pass"),   # 80.3%
    (48, 61, "fail"),   # 78.7%
])
def test_check_scoring_agreement_at_least_80_pct(agreed: int, n: int, status: str):
    r = by_key(check_scoring(approved(), metrics(agreement=(agreed, n), flips=(0, n))))["agreement_min_pct"]
    assert r.status == status
    assert (r.numerator, r.denominator) == (agreed, n)
    assert r.value == round(agreed * 100 / n, 1)


@pytest.mark.parametrize(("included", "must", "status"), [
    (9, 10, "pass"), (4, 4, "pass"), (3, 4, "fail"), (8, 10, "fail"),
])
def test_check_scoring_must_include_at_least_90_pct(included: int, must: int, status: str):
    r = by_key(check_scoring(approved(), metrics(must=(included, must))))["must_include_min_pct"]
    assert r.status == status
    assert (r.numerator, r.denominator) == (included, must)


def test_check_scoring_must_include_not_measurable_when_every_must_label_is_missing():
    r = by_key(check_scoring(approved(), metrics(must=(0, 0))))["must_include_min_pct"]
    assert r.status == "not_measurable"
    assert r.value is None
    assert r.note


@pytest.mark.parametrize(("leaks", "status"), [(0, "pass"), (1, "fail"), (3, "fail")])
def test_check_scoring_excluded_leaks_at_most_0(leaks: int, status: str):
    r = by_key(check_scoring(approved(), metrics(leaks=leaks)))["excluded_leaks_max"]
    assert r.status == status
    assert r.value == leaks
    assert r.numerator is None and r.denominator is None


def test_check_scoring_excluded_leaks_not_measurable_fails():
    r = by_key(check_scoring(approved(), metrics(leaks=None)))["excluded_leaks_max"]
    assert r.status == "not_measurable"
    assert r.value is None
    assert r.note


@pytest.mark.parametrize(("flipped", "n", "status"), [
    (1, 20, "pass"),   # 5% exactly
    (0, 59, "pass"),
    (3, 61, "pass"),   # 4.9%
    (4, 61, "fail"),   # 6.6%
    (2, 39, "fail"),   # 5.1%
])
def test_check_scoring_flips_at_most_5_pct(flipped: int, n: int, status: str):
    r = by_key(check_scoring(approved(), metrics(agreement=(n, n), flips=(flipped, n))))["flips_max_pct"]
    assert r.status == status
    assert (r.numerator, r.denominator) == (flipped, n)
    assert r.value == round(flipped * 100 / n, 1)


def test_check_scoring_every_scoring_bar_fails_when_every_label_is_missing():
    m = ScoringMetrics(agreement=((0, 0),) * 3, must_include=((0, 0),) * 3, excluded_leaks=(0, 0, 0), flips=(0, 0))
    for r in check_scoring(approved(), m):
        if r.section == "scoring":
            assert r.status != "pass", r.key


def test_check_scoring_uses_the_file_values_not_constants():
    looser = parse_bars(FIXTURE_TEXT.replace("agreement_min_pct: 80", "agreement_min_pct: 75"))
    r = by_key(check_scoring(looser, metrics(agreement=(15, 20), flips=(0, 20))))["agreement_min_pct"]
    assert r.bar == 75
    assert r.status == "pass"


def test_check_scoring_percent_value_is_rounded_to_a_tenth():
    r = by_key(check_scoring(approved(), metrics(agreement=(17, 19), flips=(0, 19))))["agreement_min_pct"]
    assert r.value == 89.5
    assert re.fullmatch(r"\d+(\.\d)?", str(r.value))
