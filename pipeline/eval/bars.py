"""The eval bars file, `pipeline/eval/bars.yaml` (issue E1a; TDD section 12, bars approved 7 Dec).

The file itself is a protected path (docs/gates.md G4), written in E1a's step 3 under the owner's
`approved-by-owner` label, with exactly the content in pipeline/README.md, "Scoring eval (E1a)".
Unit tests: pipeline/tests/test_eval_bars.py and test_eval_scoring_readings.py.

Format
------
No YAML library is in the lockfile, so the file is read with a narrow parser that accepts exactly
this shape and nothing else (a guess is never made):

- blank lines and lines whose first non-space character is `#`;
- `version: 1` at column 0;
- a section header at column 0, `<section>:`, one of `SECTIONS`;
- under a section, `  <key>: <non-negative integer>` indented exactly two spaces, the key one of
  that section's `KEYS[section]`. A trailing ` # comment` after the integer is allowed.

Every section and every key must appear exactly once. A missing, repeated or unknown section or
key, a value that isn't a plain base-10 integer (no sign, no decimal point, no underscore), tabs,
or any other line → `BarsError` naming the line number. Percentages are whole percents
(`agreement_min_pct: 80`), so every comparison is exact integer arithmetic, never a float.

Comparisons (`check_scoring`)
-----------------------------
With `n` the stories the metric is computed on:

- `agreement_min_pct`: pass when `agreed * 100 >= agreement_min_pct * n`.
- `must_include_min_pct`: pass when `included * 100 >= must_include_min_pct * must`; with `must`
  = 0 (every must-include label missing) the bar is not measurable and fails.
- `excluded_leaks_max`: pass when `leaks <= excluded_leaks_max`; not measurable (no excluded-ids
  file, see scoring.py) fails.
- `flips_max_pct`: pass when `flipped * 100 <= flips_max_pct * n`.
- 🆕 `baseline_margin_min_pct` (Kirushanth's card, 18 Dec, "Filter low, rank for the 20"): with
  `a_k` the rep's agreement and `b_k` its keep-all baseline agreement (scoring.py, "Metrics") over
  the same `n_k`, pass when every rep has `(a_k - b_k) * 100 >= baseline_margin_min_pct * n_k`.
  The result is the worst rep's (lowest `(a_k - b_k) / n_k`, the first such): `value`
  `round((a - b) * 100 / n, 1)` (negative when the cut does worse than keep-all), `numerator`
  `a - b`, `denominator` `n`. Any rep with `n` = 0, or no baseline (`baseline_agreement` None),
  is not measurable, which fails.

With `n` = 0 (every label missing) every scoring bar fails. The `summaries` and `judge` sections
are recorded in every result but checked by E1b and E3, not here (`BarResult.status`
`"not_in_this_eval"`).
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from pipeline.eval.calibration import CalibrationMetrics
    from pipeline.eval.faithfulness import SummariesMetrics
    from pipeline.eval.scoring import ScoringMetrics

BARS_PATH = Path("pipeline/eval/bars.yaml")
"""Protected (G4). Read only; no agent writes it without the owner's label."""

BARS_VERSION = 1

SECTIONS: tuple[str, ...] = ("scoring", "summaries", "judge")

KEYS: Mapping[str, tuple[str, ...]] = {
    "scoring": ("agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct",
                "baseline_margin_min_pct"),
    "summaries": ("unsupported_numbers_max", "invented_facts_max", "judged_summaries"),
    "judge": ("agree_min", "calibration_grades"),
}
"""Every key, per section, in file order. The values live only in bars.yaml."""

BarStatus = Literal["pass", "fail", "not_measurable", "not_in_this_eval"]


class BarsError(ValueError):
    """bars.yaml breaks the format; the message names the line or the missing key."""


@dataclass(frozen=True)
class Bars:
    """The parsed file: `values[section][key]` for every key in `KEYS`."""

    version: int
    values: Mapping[str, Mapping[str, int]]


@dataclass(frozen=True)
class BarResult:
    """One bar in a result file.

    `value` is the measured number (a whole-percent float rounded to 0.1 for `_pct` bars, a count
    otherwise) or None when not measured; `numerator`/`denominator` are the exact counts behind a
    percentage (None for count bars). `note` says why a bar is not measurable.
    """

    section: str
    key: str
    bar: int
    value: float | int | None
    numerator: int | None
    denominator: int | None
    status: BarStatus
    note: str = ""


_INT = r"([0-9]+)"
_COMMENT = r"(?:\s+#.*)?"
_VERSION = re.compile(rf"version: {_INT}{_COMMENT}")
_SECTION = re.compile(rf"([a-z_]+):{_COMMENT}")
_KEY = re.compile(rf"  ([a-z_]+): {_INT}{_COMMENT}")

LATER: Mapping[str, str] = {"summaries": "E1b", "judge": "E3"}
"""The issue that checks each non-scoring section."""


def parse_bars(text: str) -> Bars:
    """Parse bars.yaml's text by the format in the module docstring. Pure."""
    version: int | None = None
    values: dict[str, dict[str, int]] = {}
    section: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        if "\t" in line:
            raise BarsError(f"line {number}: tabs are not allowed")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if m := _VERSION.fullmatch(line):
            if version is not None:
                raise BarsError(f"line {number}: version repeated")
            if int(m.group(1)) != BARS_VERSION:
                raise BarsError(f"line {number}: unknown version {m.group(1)} (expected {BARS_VERSION})")
            version = BARS_VERSION
            continue
        if m := _SECTION.fullmatch(line):
            name = m.group(1)
            if name not in SECTIONS:
                raise BarsError(f"line {number}: unknown section {name!r}")
            if name in values:
                raise BarsError(f"line {number}: section {name!r} repeated")
            values[name] = {}
            section = name
            continue
        if m := _KEY.fullmatch(line):
            key, raw = m.group(1), m.group(2)
            if section is None:
                raise BarsError(f"line {number}: key {key!r} outside a section")
            if key not in KEYS[section]:
                raise BarsError(f"line {number}: unknown key {key!r} in section {section!r}")
            if key in values[section]:
                raise BarsError(f"line {number}: key {key!r} repeated in section {section!r}")
            values[section][key] = int(raw)
            continue
        raise BarsError(f"line {number}: not a bars line: {line!r}")
    if version is None:
        raise BarsError("no `version: 1` line")
    for name in SECTIONS:
        if name not in values:
            raise BarsError(f"section {name!r} missing")
        for key in KEYS[name]:
            if key not in values[name]:
                raise BarsError(f"key {key!r} missing from section {name!r}")
    return Bars(version=version, values={name: dict(values[name]) for name in SECTIONS})


def load_bars(path: Path = BARS_PATH) -> Bars:
    """`parse_bars` of the file's UTF-8 text. FileNotFoundError if it doesn't exist."""
    return parse_bars(Path(path).read_text(encoding="utf-8"))


def _pct(numerator: int, denominator: int) -> float:
    return round(numerator * 100 / denominator, 1)


def _worst(pairs: Sequence[tuple[int, int]]) -> tuple[int, int]:
    """The pair with the lowest ratio (the first such); a pair with denominator 0 is worst."""
    return min(pairs, key=lambda p: Fraction(p[0], p[1]) if p[1] else Fraction(-1))


def _min_pct(section: str, key: str, bar: int, pairs: Sequence[tuple[int, int]], empty: str) -> BarResult:
    hits, of = _worst(pairs)
    if of == 0:
        return BarResult(section, key, bar, None, hits, of, "not_measurable", empty)
    ok = hits * 100 >= bar * of
    return BarResult(section, key, bar, _pct(hits, of), hits, of, "pass" if ok else "fail")


def _margin(bar: int, m: ScoringMetrics) -> BarResult:
    """The keep-all margin bar, by the module docstring."""
    key = "baseline_margin_min_pct"
    if m.baseline_agreement is None:
        return BarResult("scoring", key, bar, None, None, None, "not_measurable",
                         "no keep-all baseline in the metrics")
    pairs = [(a - b, n) for (a, n), (b, _nb) in zip(m.agreement, m.baseline_agreement, strict=True)]
    if not pairs or any(n == 0 for _d, n in pairs):
        return BarResult("scoring", key, bar, None, None, None, "not_measurable", "every label is missing")
    diff, n = min(pairs, key=lambda p: Fraction(p[0], p[1]))
    ok = all(d * 100 >= bar * k for d, k in pairs)
    return BarResult("scoring", key, bar, _pct(diff, n), diff, n, "pass" if ok else "fail")


def check_scoring(bars: Bars, metrics: object) -> list[BarResult]:
    """One `BarResult` per key of `bars.values["scoring"]`, in `KEYS` order, from a
    `pipeline.eval.scoring.ScoringMetrics` (typed `object` here to avoid an import cycle), by the
    comparisons in the module docstring, using the metric's worst rep (scoring.py, "Reps").
    Then one `"not_in_this_eval"` result per `summaries` and `judge` key, so a result file
    records every bar."""
    m: ScoringMetrics = metrics  # type: ignore[assignment]
    bar = bars.values["scoring"]
    n = min((of for _hits, of in m.agreement), default=0)
    results: list[BarResult] = []
    for key in KEYS["scoring"]:
        if key == "agreement_min_pct":
            results.append(_min_pct("scoring", key, bar[key], m.agreement, "every label is missing"))
        elif key == "must_include_min_pct":
            results.append(_min_pct("scoring", key, bar[key], m.must_include,
                                    "no must-include label was scored (all missing, or none in this split)"))
        elif key == "excluded_leaks_max":
            if m.excluded_leaks is None:
                results.append(BarResult("scoring", key, bar[key], None, None, None, "not_measurable",
                                         "no excluded-ids file (config/testset/excluded_ids.json)"))
            elif n == 0:
                results.append(BarResult("scoring", key, bar[key], None, None, None, "not_measurable",
                                         "every label is missing"))
            else:
                leaks = max(m.excluded_leaks)
                results.append(BarResult("scoring", key, bar[key], leaks, None, None,
                                         "pass" if leaks <= bar[key] else "fail"))
        elif key == "baseline_margin_min_pct":
            results.append(_margin(bar[key], m))
        elif key == "flips_max_pct":
            flipped, of = m.flips
            if of == 0:
                results.append(BarResult("scoring", key, bar[key], None, flipped, of, "not_measurable",
                                         "every label is missing"))
            else:
                ok = flipped * 100 <= bar[key] * of
                results.append(BarResult("scoring", key, bar[key], _pct(flipped, of), flipped, of,
                                         "pass" if ok else "fail"))
    for section in SECTIONS[1:]:
        for key in KEYS[section]:
            results.append(BarResult(section, key, bars.values[section][key], None, None, None,
                                     "not_in_this_eval", f"checked by {LATER[section]}"))
    return results


def check_summaries(bars: Bars, metrics: object) -> list[BarResult]:
    """🆕 E1b (step-0 contract; pipeline/README.md, "Summary faithfulness eval (E1b)"). One
    `BarResult` per key of `bars.values["summaries"]`, in `KEYS` order, from a
    `pipeline.eval.faithfulness.SummariesMetrics`, then one `"not_in_this_eval"` result per
    `scoring` key (E1a) and `judge` key (E3):

    - `unsupported_numbers_max`: pass when `unsupported_numbers <= bar`; not measurable when no
      story was summarised.
    - `invented_facts_max`: pass when the judge's total of major issues `<= bar`; not measurable
      when none was judged. 🆕 Minor issues are reported in the result, never a bar (Kirushanth's
      card, 13 Dec, "Judge gates major issues only").
    - `judged_summaries`: value = judged (a count); pass when `judged >= bar`, else `fail` with
      note `only <n> judged`.

    Totals, never scaled."""
    m: SummariesMetrics = metrics  # type: ignore[assignment]
    bar = bars.values["summaries"]
    judged = m.judge.judged
    results: list[BarResult] = []

    def at_most(key: str, value: int, n: int, empty: str) -> BarResult:
        if n == 0:
            return BarResult("summaries", key, bar[key], None, None, None, "not_measurable", empty)
        return BarResult("summaries", key, bar[key], value, None, None, "pass" if value <= bar[key] else "fail")

    for key in KEYS["summaries"]:
        if key == "unsupported_numbers_max":
            results.append(at_most(key, m.unsupported_numbers, m.summarised, "no story was summarised"))
        elif key == "invented_facts_max":
            results.append(at_most(key, m.judge.invented_facts, judged, "no summary was judged"))
        elif key == "judged_summaries":
            ok = judged >= bar[key]
            results.append(BarResult("summaries", key, bar[key], judged, None, None, "pass" if ok else "fail",
                                     "" if ok else f"only {judged} judged"))
    for section in ("scoring", "judge"):
        for key in KEYS[section]:
            results.append(BarResult(section, key, bars.values[section][key], None, None, None,
                                     "not_in_this_eval", f"checked by {'E1a' if section == 'scoring' else 'E3'}"))
    return results


def check_judge(bars: Bars, metrics: object) -> list[BarResult]:
    """🆕 E3 (step-0 contract; pipeline/README.md, "Judge calibration (E3)"). One `BarResult` per
    key of `bars.values["judge"]`, in `KEYS` order, from a
    `pipeline.eval.calibration.CalibrationMetrics`, then one `"not_in_this_eval"` result per
    `scoring` key (E1a) and `summaries` key (E1b):

    - `agree_min`: value = agreed (numerator agreed, denominator graded); pass when graded ==
      `calibration_grades` and `agreed >= agree_min`; not measurable when nothing was graded.
    - `calibration_grades`: value = graded; pass when graded == bar exactly, else `fail` with note
      `graded <n>, need exactly <bar>`.

    Exact counts, never scaled: with more than 20 grades, 18 agreements would be an easier bar."""
    m: CalibrationMetrics = metrics  # type: ignore[assignment]
    bar = bars.values["judge"]
    need = bar["calibration_grades"]
    graded, agreed = m.graded, m.agreed
    results: list[BarResult] = []
    for key in KEYS["judge"]:
        if key == "agree_min":
            if graded == 0:
                results.append(BarResult("judge", key, bar[key], None, 0, 0, "not_measurable",
                                         "no summary was graded"))
            else:
                ok = graded == need and agreed >= bar[key]
                note = "" if graded == need else f"graded {graded}, need exactly {need}"
                results.append(BarResult("judge", key, bar[key], agreed, agreed, graded,
                                         "pass" if ok else "fail", note))
        elif key == "calibration_grades":
            ok = graded == need
            results.append(BarResult("judge", key, bar[key], graded, None, None, "pass" if ok else "fail",
                                     "" if ok else f"graded {graded}, need exactly {need}"))
    for section in ("scoring", "summaries"):
        for key in KEYS[section]:
            results.append(BarResult(section, key, bars.values[section][key], None, None, None,
                                     "not_in_this_eval", f"checked by {'E1a' if section == 'scoring' else 'E1b'}"))
    return results
