"""E2 repo-level tests: the frozen held-out half of the real test set.

Issue E2 criterion: "split stratified by label and topic, seed recorded; a test fails if any
held-out id appears in a prompt or fixture". These read the real config/testset/labels.jsonl and
pipeline/eval/heldout/split.json but never print a title or URL. Until the manifest is frozen
(E2 step 3, under approved-by-owner) they fail, on purpose, because the manifest is missing; they
are never skipped.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pipeline.eval.leak import find_leaks
from pipeline.eval.split import (
    HELDOUT_DIR,
    LABELS_PATH,
    MANIFEST_PATH,
    SEED,
    halves,
    load_heldout_ids,
    load_labels,
    manifest,
    split_labels,
)

REPO = Path(__file__).resolve().parents[2]
LABELS = REPO / LABELS_PATH
FROZEN = REPO / MANIFEST_PATH


def _require_manifest() -> None:
    assert FROZEN.is_file(), (
        f"{MANIFEST_PATH} does not exist: the held-out half has not been frozen yet "
        "(E2 step 3 writes it with split.write_manifest under approved-by-owner)"
    )


def test_leak_guard_no_heldout_story_in_any_prompt_or_fixture() -> None:
    _require_manifest()
    rows = load_labels(LABELS)
    ids = load_heldout_ids(FROZEN)
    _, held = halves(rows, ids)
    assert len(held) == len(ids) > 0
    leaks = find_leaks(held, repo_root=REPO)
    report = "\n".join(f"  {leak.path}:{leak.line} {leak.kind} {leak.label_id}" for leak in leaks)
    assert leaks == [], f"held-out stories appear in prompts or fixtures:\n{report}"


def test_seed_recorded_frozen_manifest_matches_split_of_labels() -> None:
    _require_manifest()
    sha = hashlib.sha256(LABELS.read_bytes()).hexdigest()
    data = json.loads(FROZEN.read_text(encoding="utf-8"))
    assert data["source_sha256"] == sha, (
        f"{LABELS_PATH} changed since the freeze: its SHA-256 no longer matches the manifest's source_sha256"
    )
    assert data["seed"] == SEED
    expected = manifest(split_labels(load_labels(LABELS), SEED), sha)
    assert data == expected
    assert FROZEN.read_text(encoding="utf-8") == json.dumps(expected, indent=2, sort_keys=True) + "\n"


def test_stratified_frozen_manifest_halves_every_label_and_stratum() -> None:
    _require_manifest()
    data = json.loads(FROZEN.read_text(encoding="utf-8"))
    rows = load_labels(LABELS)
    assert data["total"] == len(rows)
    assert data["heldout_count"] == len(data["heldout_ids"]) == (len(rows) + 1) // 2
    assert data["dev_count"] == len(rows) - data["heldout_count"]
    by_label: dict[str, list[int]] = {}
    for key, count in data["strata"].items():
        label = key.split("/", 1)[0]
        assert count["heldout"] + count["dev"] == count["total"], key
        assert abs(count["heldout"] - count["dev"]) <= 1, key
        side = by_label.setdefault(label, [0, 0])
        side[0] += count["heldout"]
        side[1] += count["dev"]
    for label, (h, d) in by_label.items():
        assert abs(h - d) <= 1, label
    assert sum(c["total"] for c in data["strata"].values()) == len(rows)


def test_seed_recorded_frozen_folder_holds_ids_only() -> None:
    _require_manifest()
    assert sorted(p.name for p in (REPO / HELDOUT_DIR).iterdir()) == ["split.json"]
    text = FROZEN.read_text(encoding="utf-8")
    for row in load_labels(LABELS):
        assert row.title not in text, f"manifest holds the title of {row.id}"
        assert row.url not in text, f"manifest holds the URL of {row.id}"
