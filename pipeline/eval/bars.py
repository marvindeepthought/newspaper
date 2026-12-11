"""The eval bars file, `pipeline/eval/bars.yaml` (issue E1a; TDD section 12, bars approved 7 Dec).

Step-0 contract: every body raises NotImplementedError until E1a's step 3. The file itself is a
protected path (docs/gates.md G4): it is written in step 3 under the owner's `approved-by-owner`
label, with exactly the content drafted in pipeline/README.md, "Scoring eval (E1a)".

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
(`agreement_min_pct: 85`), so every comparison is exact integer arithmetic, never a float.

Comparisons (`check_scoring`)
-----------------------------
With `n` the stories the metric is computed on:

- `agreement_min_pct`: pass when `agreed * 100 >= agreement_min_pct * n`.
- `must_include_min_pct`: pass when `included * 100 >= must_include_min_pct * must`; with `must`
  = 0 (every must-include label missing) the bar is not measurable and fails.
- `excluded_leaks_max`: pass when `leaks <= excluded_leaks_max`; not measurable (no excluded-ids
  file, see scoring.py) fails.
- `flips_max_pct`: pass when `flipped * 100 <= flips_max_pct * n`.

With `n` = 0 (every label missing) every scoring bar fails. The `summaries` and `judge` sections
are recorded in every result but checked by E1b and E3, not here (`BarResult.status`
`"not_in_this_eval"`).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

BARS_PATH = Path("pipeline/eval/bars.yaml")
"""Protected (G4). Read only; no agent writes it without the owner's label."""

BARS_VERSION = 1

SECTIONS: tuple[str, ...] = ("scoring", "summaries", "judge")

KEYS: Mapping[str, tuple[str, ...]] = {
    "scoring": ("agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct"),
    "summaries": ("unsupported_numbers_max", "invented_facts_max", "minor_issues_max", "judged_summaries"),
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


def parse_bars(text: str) -> Bars:
    """Parse bars.yaml's text by the format in the module docstring. Pure."""
    raise NotImplementedError("E1a step 3")


def load_bars(path: Path = BARS_PATH) -> Bars:
    """`parse_bars` of the file's UTF-8 text. FileNotFoundError if it doesn't exist."""
    raise NotImplementedError("E1a step 3")


def check_scoring(bars: Bars, metrics: object) -> list[BarResult]:
    """One `BarResult` per key of `bars.values["scoring"]`, in `KEYS` order, from a
    `pipeline.eval.scoring.ScoringMetrics` (typed `object` here to avoid an import cycle), by the
    comparisons in the module docstring, using the metric's worst rep (scoring.py, "Reps").
    Then one `"not_in_this_eval"` result per `summaries` and `judge` key, so a result file
    records every bar."""
    raise NotImplementedError("E1a step 3")
