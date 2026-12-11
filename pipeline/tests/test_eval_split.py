"""E2 unit tests: the stratified held-out split and its manifest (pipeline/eval/split.py).

Issue E2 criterion: "split stratified by label and topic, seed recorded". Black-box, from the
contract in pipeline/eval/split.py. Every row here is synthetic (example.test URLs, made-up
titles): no title or URL from config/testset/labels.jsonl is copied into a test, since that would
itself be a held-out leak.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

import pytest

from pipeline.eval.split import (
    LABEL_ORDER,
    LABELS_PATH,
    METHOD,
    SEED,
    LabelRow,
    Split,
    SplitError,
    StratumCount,
    halves,
    load_heldout_ids,
    load_labels,
    manifest,
    split_labels,
    write_manifest,
)

# --- synthetic rows -------------------------------------------------------------------------


def _id_for(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def make_row(n: int, label: str, topic: str, *, prefix: str = "s") -> LabelRow:
    url = f"https://example.test/{prefix}/{label}/{topic}/{n}"
    return LabelRow(
        id=_id_for(url),
        title=f"Synthetic {prefix} headline {n} on {topic} marked {label}",
        source="Example Wire",
        topic=topic,
        batch="b0-2000-01-01",
        url=url,
        label=label,  # type: ignore[arg-type]
    )


def make_rows(shape: dict[tuple[str, str], int], *, prefix: str = "s") -> list[LabelRow]:
    rows: list[LabelRow] = []
    n = 0
    for (label, topic), count in shape.items():
        for _ in range(count):
            rows.append(make_row(n, label, topic, prefix=prefix))
            n += 1
    return rows


# The stratum shape (label, topic) -> count of the 122-row set of 10 Dec, counts only.
REAL_SHAPE: dict[tuple[str, str], int] = {
    ("must", "business"): 3, ("must", "science"): 1, ("must", "tech"): 1, ("must", "world"): 2,
    ("out", "economy"): 1, ("out", "india"): 9, ("out", "science"): 3, ("out", "sports"): 16,
    ("out", "tech"): 2, ("out", "world"): 6,
    ("in", "business"): 8, ("in", "economy"): 7, ("in", "india"): 13, ("in", "science"): 13,
    ("in", "sports"): 4, ("in", "tech"): 19, ("in", "world"): 14,
}

SMALL_SHAPE: dict[tuple[str, str], int] = {
    ("must", "tech"): 3, ("must", "world"): 1,
    ("out", "sports"): 5, ("out", "india"): 2,
    ("in", "tech"): 6, ("in", "science"): 3, ("in", "world"): 1,
}


def _ids(rows: Iterable[LabelRow]) -> list[str]:
    return [r.id for r in rows]


def _reference_heldout_ids(rows: list[LabelRow], seed: int) -> set[str]:
    """The split rule of the contract (module docstring, steps 1 to 4), written out literally."""
    rng = random.Random(seed)
    strata: dict[tuple[str, str], list[LabelRow]] = defaultdict(list)
    for r in rows:
        strata[(r.label, r.topic)].append(r)
    rank = {label: i for i, label in enumerate(LABEL_ORDER)}
    order = sorted(strata, key=lambda k: (rank[k[0]], k[1]))  # type: ignore[index]
    odd: list[tuple[str, str]] = []
    for label in LABEL_ORDER:
        per_label = [k for k in order if k[0] == label and len(strata[k]) % 2 == 1]
        rng.shuffle(per_label)
        odd.extend(per_label)
    extra = {k for i, k in enumerate(odd) if i % 2 == 0}
    held: set[str] = set()
    for k in order:
        members = sorted(strata[k], key=lambda r: r.id)
        rng.shuffle(members)
        take = len(members) // 2 + (1 if k in extra else 0)
        held.update(r.id for r in members[:take])
    return held


def _write_jsonl(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _row_json(row: LabelRow, **override: object) -> str:
    obj: dict[str, object] = {
        "id": row.id, "title": row.title, "source": row.source, "topic": row.topic,
        "batch": row.batch, "url": row.url, "label": row.label,
    }
    obj.update(override)
    return json.dumps(obj)


# --- stratified by label and topic ----------------------------------------------------------


def test_stratified_stratum_is_label_then_topic() -> None:
    row = make_row(1, "out", "sports")
    assert row.stratum == ("out", "sports")


def test_stratified_halves_are_disjoint_complete_and_sorted_by_id() -> None:
    rows = make_rows(SMALL_SHAPE)
    split = split_labels(rows, seed=7)
    assert isinstance(split, Split)
    dev, held = _ids(split.dev), _ids(split.heldout)
    assert not set(dev) & set(held)
    assert sorted(dev + held) == sorted(_ids(rows))
    assert len(dev) + len(held) == len(rows)
    assert dev == sorted(dev)
    assert held == sorted(held)
    by_id = {r.id: r for r in rows}
    assert all(by_id[r.id] == r for r in split.dev + split.heldout)


def test_stratified_each_stratum_is_halved() -> None:
    rows = make_rows(SMALL_SHAPE)
    split = split_labels(rows, seed=11)
    held: Counter[tuple[str, str]] = Counter(r.stratum for r in split.heldout)
    dev: Counter[tuple[str, str]] = Counter(r.stratum for r in split.dev)
    for key, m in SMALL_SHAPE.items():
        assert held[key] + dev[key] == m
        assert held[key] in (m // 2, m // 2 + (m % 2)), key


def test_stratified_strata_counts_keyed_label_slash_topic() -> None:
    rows = make_rows(SMALL_SHAPE)
    split = split_labels(rows, seed=3)
    assert set(split.strata) == {f"{label}/{topic}" for label, topic in SMALL_SHAPE}
    held: Counter[tuple[str, str]] = Counter(r.stratum for r in split.heldout)
    for (label, topic), m in SMALL_SHAPE.items():
        count = split.strata[f"{label}/{topic}"]
        assert isinstance(count, StratumCount)
        assert count.total == m
        assert count.heldout == held[(label, topic)]
        assert count.dev == m - held[(label, topic)]


@pytest.mark.parametrize("seed", [SEED, 0, 1, 42, 99991])
def test_stratified_real_shape_gives_61_heldout_and_fixed_per_label_counts(seed: int) -> None:
    """Contract: on the 17-strata shape of 10 Dec, whatever the seed: must 4/3, out 18/19, in 39/39."""
    rows = make_rows(REAL_SHAPE)
    assert len(rows) == 122
    split = split_labels(rows, seed=seed)
    assert len(split.heldout) == 61
    assert len(split.dev) == 61
    held = Counter(r.label for r in split.heldout)
    dev = Counter(r.label for r in split.dev)
    assert (held["must"], dev["must"]) == (4, 3)
    assert (held["out"], dev["out"]) == (18, 19)
    assert (held["in"], dev["in"]) == (39, 39)


@pytest.mark.parametrize("seed", [SEED, 5, 123])
def test_stratified_follows_the_contract_rule_exactly(seed: int) -> None:
    """The held-out ids equal the module docstring's rule run literally with random.Random(seed)."""
    for shape in (REAL_SHAPE, SMALL_SHAPE):
        rows = make_rows(shape)
        split = split_labels(rows, seed=seed)
        assert set(_ids(split.heldout)) == _reference_heldout_ids(rows, seed)


# --- odd strata -----------------------------------------------------------------------------


def test_odd_strata_leftovers_alternate_across_labels_starting_heldout() -> None:
    """One singleton stratum per label: the leftover list is must, out, in, so H, D, H."""
    rows = [make_row(1, "must", "tech"), make_row(2, "out", "sports"), make_row(3, "in", "world")]
    for seed in (SEED, 1, 2, 3):
        split = split_labels(rows, seed=seed)
        assert {r.label for r in split.heldout} == {"must", "in"}
        assert {r.label for r in split.dev} == {"out"}


def test_odd_strata_singleton_goes_whole_to_one_side() -> None:
    rows = make_rows({("must", "tech"): 1, ("must", "world"): 1, ("in", "science"): 2})
    split = split_labels(rows, seed=SEED)
    must_held = [r for r in split.heldout if r.label == "must"]
    must_dev = [r for r in split.dev if r.label == "must"]
    assert len(must_held) == 1 and len(must_dev) == 1
    assert must_held[0].topic != must_dev[0].topic
    assert sum(1 for r in split.heldout if r.label == "in") == 1


@pytest.mark.parametrize("seed", [SEED, 8, 77])
def test_odd_strata_each_label_sides_differ_by_at_most_one(seed: int) -> None:
    shape = {
        ("must", "a"): 1, ("must", "b"): 3, ("must", "c"): 5, ("must", "d"): 1,
        ("out", "a"): 7, ("out", "b"): 1,
        ("in", "a"): 3, ("in", "b"): 2, ("in", "c"): 9,
    }
    rows = make_rows(shape)
    split = split_labels(rows, seed=seed)
    held = Counter(r.label for r in split.heldout)
    dev = Counter(r.label for r in split.dev)
    for label in LABEL_ORDER:
        assert abs(held[label] - dev[label]) <= 1, label


# --- sizes ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "shape",
    [
        {("in", "tech"): 1},
        {("in", "tech"): 2},
        {("out", "india"): 3, ("in", "tech"): 4},
        {("must", "world"): 1, ("out", "india"): 1, ("in", "tech"): 1, ("in", "science"): 1},
        SMALL_SHAPE,
        REAL_SHAPE,
    ],
)
def test_sizes_heldout_is_ceil_half(shape: dict[tuple[str, str], int]) -> None:
    rows = make_rows(shape)
    split = split_labels(rows, seed=SEED)
    assert len(split.heldout) == math.ceil(len(rows) / 2)
    assert len(split.dev) == len(rows) - math.ceil(len(rows) / 2)


def test_sizes_empty_input_is_refused() -> None:
    with pytest.raises(SplitError):
        split_labels([], seed=SEED)


def test_sizes_repeated_id_is_refused() -> None:
    row = make_row(1, "in", "tech")
    with pytest.raises(SplitError):
        split_labels([row, make_row(2, "in", "tech"), row], seed=SEED)


# --- determinism and the seed ---------------------------------------------------------------


def test_seed_recorded_on_split_and_default_is_SEED() -> None:
    rows = make_rows(SMALL_SHAPE)
    assert split_labels(rows, seed=5).seed == 5
    default = split_labels(rows)
    assert default.seed == SEED == 20261210
    assert default == split_labels(rows, seed=SEED)


def test_determinism_same_seed_same_split_whatever_the_input_order() -> None:
    rows = make_rows(REAL_SHAPE)
    first = split_labels(rows, seed=SEED)
    for shuffle_seed in (1, 2, 3):
        shuffled = list(rows)
        random.Random(shuffle_seed).shuffle(shuffled)
        assert split_labels(shuffled, seed=SEED) == first
    assert split_labels(reversed(rows), seed=SEED) == first
    assert split_labels(tuple(rows), seed=SEED) == first
    assert split_labels(iter(rows), seed=SEED) == first


def test_determinism_seed_decides_which_rows() -> None:
    rows = make_rows(REAL_SHAPE)
    held = {frozenset(_ids(split_labels(rows, seed=s).heldout)) for s in (SEED, 1, 2, 3)}
    assert len(held) > 1


def test_determinism_does_not_use_the_global_random_state() -> None:
    rows = make_rows(SMALL_SHAPE)
    random.seed(1)
    a = split_labels(rows, seed=SEED)
    random.seed(2)
    b = split_labels(rows, seed=SEED)
    assert a == b


def test_determinism_split_is_pure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    split_labels(make_rows(SMALL_SHAPE), seed=SEED)
    assert list(tmp_path.iterdir()) == []


# --- manifest -------------------------------------------------------------------------------


def test_seed_recorded_in_manifest_format() -> None:
    rows = make_rows(SMALL_SHAPE)
    split = split_labels(rows, seed=SEED)
    sha = "ab" * 32
    m = manifest(split, sha)
    assert set(m) == {
        "version", "method", "seed", "source", "source_sha256", "total",
        "heldout_count", "dev_count", "strata", "heldout_ids",
    }
    assert m["version"] == 1
    assert m["method"] == METHOD == "stratified-label-topic-v1"
    assert m["seed"] == SEED
    assert m["source"] == "config/testset/labels.jsonl"
    assert m["source_sha256"] == sha
    assert m["total"] == len(rows)
    assert m["heldout_count"] == len(split.heldout)
    assert m["dev_count"] == len(split.dev)
    assert m["heldout_ids"] == sorted(_ids(split.heldout))
    assert m["strata"] == {
        key: {"total": c.total, "heldout": c.heldout, "dev": c.dev} for key, c in split.strata.items()
    }


def test_seed_recorded_manifest_holds_no_title_or_url_text() -> None:
    rows = make_rows(SMALL_SHAPE)
    text = json.dumps(manifest(split_labels(rows, seed=SEED), "cd" * 32))
    for r in rows:
        assert r.title not in text
        assert r.url not in text
        assert "example.test" not in text
        assert "Synthetic" not in text


def test_write_manifest_writes_sorted_indented_json_with_the_labels_hash(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    labels = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(r) for r in rows])
    split = split_labels(rows, seed=SEED)
    out = tmp_path / "nested" / "heldout" / "split.json"
    returned = write_manifest(split, labels_path=labels, out=out)
    assert Path(returned) == out
    assert out.is_file()
    sha = hashlib.sha256(labels.read_bytes()).hexdigest()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["source_sha256"] == sha
    assert data == manifest(split, sha)
    assert out.read_text(encoding="utf-8") == json.dumps(data, indent=2, sort_keys=True) + "\n"


def test_write_manifest_refuses_to_overwrite(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    labels = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(r) for r in rows])
    out = tmp_path / "split.json"
    write_manifest(split_labels(rows, seed=SEED), labels_path=labels, out=out)
    before = out.read_bytes()
    with pytest.raises(SplitError):
        write_manifest(split_labels(rows, seed=1), labels_path=labels, out=out)
    assert out.read_bytes() == before


def test_write_manifest_refuses_any_existing_file(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    labels = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(r) for r in rows])
    out = tmp_path / "split.json"
    out.write_text("{}\n", encoding="utf-8")
    with pytest.raises(SplitError):
        write_manifest(split_labels(rows, seed=SEED), labels_path=labels, out=out)
    assert out.read_text(encoding="utf-8") == "{}\n"


# --- load_heldout_ids -----------------------------------------------------------------------


def _manifest_file(tmp_path: Path, rows: list[LabelRow], **override: object) -> Path:
    data = manifest(split_labels(rows, seed=SEED), "ef" * 32)
    data.update(override)
    path = tmp_path / "split.json"
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def test_load_heldout_ids_round_trips(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    labels = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(r) for r in rows])
    split = split_labels(rows, seed=SEED)
    out = write_manifest(split, labels_path=labels, out=tmp_path / "heldout" / "split.json")
    ids = load_heldout_ids(out)
    assert isinstance(ids, frozenset)
    assert ids == frozenset(_ids(split.heldout))


def test_load_heldout_ids_missing_manifest_is_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_heldout_ids(tmp_path / "absent" / "split.json")


@pytest.mark.parametrize(
    "override",
    [{"version": 2}, {"method": "random-v0"}],
    ids=["unknown-version", "unknown-method"],
)
def test_load_heldout_ids_refuses_unknown_version_or_method(tmp_path: Path, override: dict[str, object]) -> None:
    path = _manifest_file(tmp_path, make_rows(SMALL_SHAPE), **override)
    with pytest.raises(SplitError):
        load_heldout_ids(path)


def test_load_heldout_ids_refuses_a_repeated_id(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    ids = sorted(_ids(split_labels(rows, seed=SEED).heldout))
    repeated = sorted(ids + [ids[0]])
    path = _manifest_file(tmp_path, rows, heldout_ids=repeated, heldout_count=len(repeated))
    with pytest.raises(SplitError):
        load_heldout_ids(path)


def test_load_heldout_ids_refuses_a_count_mismatch(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)
    n = len(split_labels(rows, seed=SEED).heldout)
    path = _manifest_file(tmp_path, rows, heldout_count=n + 1)
    with pytest.raises(SplitError):
        load_heldout_ids(path)


# --- halves ---------------------------------------------------------------------------------


def test_halves_partitions_by_membership_sorted_by_id() -> None:
    rows = make_rows(SMALL_SHAPE)
    split = split_labels(rows, seed=SEED)
    shuffled = list(rows)
    random.Random(4).shuffle(shuffled)
    dev, held = halves(shuffled, frozenset(_ids(split.heldout)))
    assert dev == split.dev
    assert held == split.heldout


def test_halves_row_added_after_freeze_is_dev() -> None:
    rows = make_rows(SMALL_SHAPE)
    held_ids = frozenset(_ids(split_labels(rows, seed=SEED).heldout))
    late = make_row(999, "must", "tech", prefix="late")
    dev, held = halves([*rows, late], held_ids)
    assert late in dev
    assert late not in held
    assert set(_ids(held)) == held_ids


def test_halves_deleted_heldout_row_is_refused() -> None:
    rows = make_rows(SMALL_SHAPE)
    held_ids = frozenset(_ids(split_labels(rows, seed=SEED).heldout))
    gone = next(iter(sorted(held_ids)))
    with pytest.raises(SplitError):
        halves([r for r in rows if r.id != gone], held_ids)


def test_halves_relabelled_heldout_row_stays_heldout() -> None:
    rows = make_rows(SMALL_SHAPE)
    held_ids = frozenset(_ids(split_labels(rows, seed=SEED).heldout))
    target = sorted(held_ids)[0]
    relabelled = [
        LabelRow(r.id, r.title, r.source, "economy", r.batch, r.url, "out") if r.id == target else r for r in rows
    ]
    _, held = halves(relabelled, held_ids)
    moved = [r for r in held if r.id == target]
    assert len(moved) == 1 and moved[0].label == "out" and moved[0].topic == "economy"


# --- load_labels ----------------------------------------------------------------------------


def test_load_labels_reads_rows_in_file_order_skipping_blanks_and_extra_fields(tmp_path: Path) -> None:
    rows = make_rows(SMALL_SHAPE)[:4]
    lines = [_row_json(rows[0]), "", _row_json(rows[1], note="extra"), "   ", _row_json(rows[2]), _row_json(rows[3])]
    loaded = load_labels(_write_jsonl(tmp_path / "labels.jsonl", lines))
    assert loaded == rows
    assert all(isinstance(r, LabelRow) for r in loaded)


def test_load_labels_default_path_is_the_owners_labels() -> None:
    assert LABELS_PATH == Path("config/testset/labels.jsonl")
    assert load_labels.__defaults__ == (LABELS_PATH,)
    # And the default path loads (from the repo root).
    repo = Path(__file__).resolve().parents[2]
    assert len(load_labels(repo / LABELS_PATH)) > 0


def _bad_line_cases() -> list[tuple[str, str]]:
    row = make_row(50, "in", "tech")
    obj = json.loads(_row_json(row))
    missing = {k: v for k, v in obj.items() if k != "topic"}
    return [
        ("not-json", "{not json"),
        ("not-an-object", json.dumps([obj])),
        ("missing-field", json.dumps(missing)),
        ("non-string-field", _row_json(row, batch=3)),
        ("null-field", _row_json(row, title=None)),
        ("unknown-label", _row_json(row, label="maybe")),
        ("uppercase-id", _row_json(row, id=row.id.upper() if row.id.upper() != row.id else "ABCDEF012345")),
        ("short-id", _row_json(row, id=row.id[:11])),
        ("long-id", _row_json(row, id=row.id + "0")),
        ("non-hex-id", _row_json(row, id="zz" + row.id[2:])),
    ]


@pytest.mark.parametrize("case,bad", _bad_line_cases(), ids=[c for c, _ in _bad_line_cases()])
def test_load_labels_refuses_bad_line_naming_its_number(tmp_path: Path, case: str, bad: str) -> None:
    good = make_rows(SMALL_SHAPE)[:2]
    path = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(good[0]), _row_json(good[1]), bad])
    with pytest.raises(SplitError) as info:
        load_labels(path)
    assert re.search(r"(?<!\d)3(?!\d)", str(info.value)), f"{case}: message should name line 3: {info.value}"


def test_load_labels_refuses_repeated_id_naming_its_line(tmp_path: Path) -> None:
    good = make_rows(SMALL_SHAPE)[:3]
    dup = _row_json(good[0], title="A different synthetic headline")
    path = _write_jsonl(tmp_path / "labels.jsonl", [_row_json(r) for r in good] + [dup])
    with pytest.raises(SplitError) as info:
        load_labels(path)
    assert re.search(r"(?<!\d)4(?!\d)", str(info.value)), str(info.value)
