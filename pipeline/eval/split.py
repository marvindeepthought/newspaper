"""Freeze the held-out half of the scoring test set (issue E2; TDD section 12).

Contract only (agent loop step 0): every body raises NotImplementedError until
step 3.

Source of truth
---------------
`config/testset/labels.jsonl` keeps all of the owner's labels, held-out rows
included, and is not edited by E2 (TDD section 2 lists `config/testset/` as
"labels.jsonl (yours), holdout ids"; Locked 4 Dec and 7 Dec: the owner owns the
labelled set). What "moves" to `pipeline/eval/heldout/` is the held-out
membership: one manifest, `pipeline/eval/heldout/split.json`, holding the seed
and the held-out ids. Both paths are protected (docs/gates.md G4), so the
manifest is written in step 3 under the owner's `approved-by-owner` label.
The dev half is never written to disk: it is every label row whose id is not in
the manifest.

Manifest format (`pipeline/eval/heldout/split.json`, UTF-8, sorted keys,
2-space indent, trailing newline)::

    {
      "version": 1,
      "method": "stratified-label-topic-v1",
      "seed": 20261210,
      "source": "config/testset/labels.jsonl",
      "source_sha256": "<hex SHA-256 of labels.jsonl's bytes when split>",
      "total": 122,
      "heldout_count": 61,
      "dev_count": 61,
      "strata": {"must/business": {"total": 3, "heldout": 2, "dev": 1}, ...},
      "heldout_ids": ["<id>", ...]
    }

`strata` keys are `<label>/<topic>`; `heldout_ids` is sorted. Ids, counts and
the seed only: no titles, URLs, blurbs or article text (the repo is public and
the titles already live in labels.jsonl).

Split rule (`METHOD`, "stratified-label-topic-v1"), on the 122 labels of 10 Dec
----------------------------------------------------
1. Group rows by stratum `(label, topic)`. Strata are ordered by label in
   `LABEL_ORDER` (must, out, in), then topic, ascending.
2. One `random.Random(seed)` drives every random step, consumed in the order
   below, so the result depends only on the set of rows and the seed, never on
   the order of lines in the file.
3. Odd-sized strata: each has one row left over after halving. Their order is
   built per label in `LABEL_ORDER`: that label's odd strata in topic order,
   shuffled with the rng; the per-label lists are concatenated. Going down that
   list, the leftover row goes to held-out, dev, held-out, dev, ... (starting
   with held-out). So each label's held-out and dev counts differ by at most
   one, and the held-out half has ceil(n / 2) rows: 61 of 122.
4. Each stratum in stratum order: its rows sorted by id, shuffled with the rng;
   the first floor(m / 2) rows, plus one if step 3 gave it the leftover, are
   held out; the rest are dev. A stratum of 1 is therefore held out or dev
   whole.

On the current set (17 strata, 10 of them odd) this gives, whatever the seed:
must 4 held out / 3 dev, out 18 / 19, in 39 / 39. The seed only decides which
odd strata get the extra row within a label, and which rows within a stratum.

The seed is `SEED`, fixed in this contract before any split was computed, so it
cannot be shopped for a favourable split. It is recorded in the manifest.
Batches are not a stratification key.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Label = Literal["must", "out", "in"]

LABEL_ORDER: tuple[Label, ...] = ("must", "out", "in")
"""Stratum order, scarcest label first (step 3 of the split rule)."""

SEED = 20261210
"""The split's seed, chosen before the split was run (10 Dec 2026)."""

METHOD = "stratified-label-topic-v1"

LABELS_PATH = Path("config/testset/labels.jsonl")
"""The owner's labels, repo-relative. Read only; E2 never writes it."""

HELDOUT_DIR = Path("pipeline/eval/heldout")
"""Protected (G4). Holds only the manifest."""

MANIFEST_PATH = HELDOUT_DIR / "split.json"

REQUIRED_FIELDS: tuple[str, ...] = ("id", "title", "source", "topic", "batch", "url", "label")


class SplitError(ValueError):
    """The labels or the manifest break the contract; the message names the row or field."""


@dataclass(frozen=True)
class LabelRow:
    """One line of labels.jsonl, as config/testset/README.md describes it.

    `id` is the first 12 hex characters of the SHA-256 of the story's canonical
    URL (`pipeline.ids.canonical_url`), so the story's 16-character pipeline id
    (`pipeline.ids.story_id`) starts with it.
    """

    id: str
    title: str
    source: str
    topic: str
    batch: str
    url: str
    label: Label

    @property
    def stratum(self) -> tuple[Label, str]:
        """The stratification key, `(label, topic)`."""
        raise NotImplementedError("E2: LabelRow.stratum")


@dataclass(frozen=True)
class StratumCount:
    """Rows of one stratum on each side of the split."""

    total: int
    heldout: int
    dev: int


@dataclass(frozen=True)
class Split:
    """The result of `split_labels`.

    `dev` and `heldout` are disjoint, together hold every input row exactly
    once, and are each sorted by id. `strata` is keyed `<label>/<topic>`.
    """

    seed: int
    dev: tuple[LabelRow, ...]
    heldout: tuple[LabelRow, ...]
    strata: Mapping[str, StratumCount]


def load_labels(path: Path = LABELS_PATH) -> list[LabelRow]:
    """Read labels.jsonl into rows, in file order.

    Blank lines are skipped. Raises `SplitError` (naming the line number) on a
    line that isn't a JSON object, a missing or non-string field from
    `REQUIRED_FIELDS`, a label outside `LABEL_ORDER`, an id that isn't 12
    lowercase hex characters, or a repeated id. Extra fields are ignored.
    """
    raise NotImplementedError("E2: load_labels")


def split_labels(rows: Iterable[LabelRow], seed: int = SEED) -> Split:
    """Split labelled rows into a dev half and a held-out half (rule `METHOD`).

    Stratified by `(label, topic)` as the module docstring's split rule says:
    each stratum is halved; odd strata's leftover rows alternate held-out, dev,
    ... down a per-label, seeded order, so the held-out half has ceil(n / 2)
    rows and each label's two sides differ by at most one.

    Deterministic: the same set of rows and the same seed give the same split
    on any run, platform or input order (rows are sorted by id before any
    shuffle; one `random.Random(seed)` is used in a fixed order). Pure: reads
    and writes no files.

    Raises `SplitError` on an empty input or a repeated id.
    """
    raise NotImplementedError("E2: split_labels")


def manifest(split: Split, source_sha256: str, source: Path = LABELS_PATH) -> dict[str, object]:
    """The manifest dict for `split`, in the format the module docstring gives.

    Holds ids, counts, the seed and the source file's hash only; never a title,
    URL or any other text from a row.
    """
    raise NotImplementedError("E2: manifest")


def write_manifest(split: Split, labels_path: Path = LABELS_PATH, out: Path = MANIFEST_PATH) -> Path:
    """Write `manifest(split, sha256(labels_path bytes))` to `out` and return `out`.

    Refuses (`SplitError`) to overwrite an existing manifest: the held-out half
    is frozen once written, and a re-split is the owner's call (his label on a
    PR that deletes the old file first). Creates the parent folder if needed.
    Run once, in E2's step 3, under `approved-by-owner`.
    """
    raise NotImplementedError("E2: write_manifest")


def load_heldout_ids(path: Path = MANIFEST_PATH) -> frozenset[str]:
    """The held-out ids from the manifest.

    Raises `FileNotFoundError` if the manifest doesn't exist, and `SplitError`
    if its `version` or `method` is unknown, `heldout_ids` holds a repeat, or
    `heldout_count` doesn't match it.
    """
    raise NotImplementedError("E2: load_heldout_ids")


def halves(
    rows: Sequence[LabelRow], heldout_ids: frozenset[str]
) -> tuple[tuple[LabelRow, ...], tuple[LabelRow, ...]]:
    """`(dev, heldout)`: `rows` partitioned by membership in `heldout_ids`, each sorted by id.

    The only way eval code and prompt work get a half. A row added to
    labels.jsonl after the freeze is dev. Raises `SplitError` if a held-out id
    is no longer in `rows` (a held-out label was deleted). A changed label or
    topic on a held-out row is allowed (the owner's relabel); the row stays
    held out.
    """
    raise NotImplementedError("E2: halves")
