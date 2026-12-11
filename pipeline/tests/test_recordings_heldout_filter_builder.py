"""R1 fix round 2, builder tests: the held-out filter is at least as wide as import rule 8.

pipeline/README.md, "Held-out filter (fix round 2)": besides the equality cases (canonical URL,
whole normalised title) the filter also drops an item whose title, URL or description
`leak.scan_text` would flag for a held-out row, e.g. a held-out title inside a longer title. So a
filtered set is never refused by rule 8 for a fetched item. All data is synthetic (the helpers
and rows of test_recordings_heldout_filter.py); no network, dummy keys, fixed clock.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from pipeline import recordings
from pipeline import run as runner
from pipeline.__main__ import main as cli_main
from pipeline.models import FeedItem
from pipeline.tests.test_recordings_heldout_filter import (
    DEV,
    DEV_ROW,
    H1,
    H2,
    HELDOUT_IDS,
    LABELS,
    Day,
    _env,  # noqa: F401  (autouse: no real keys, dummy GitHub env)
    held_leaks,
    item,
    point_split,
    rows_of,
    serve_feeds,
    set_keys,
    write_split,
)

# H1's title inside a longer title, on an unrelated URL: rule 8 flags it, the equality rule doesn't.
CONTAINS_TITLE = item("Test Wire", "longer-heading", f"Breaking: {H1['title']}, officials say", 6)
# H2's URL (another spelling) written into the description of an unrelated item.
URL_IN_DESCRIPTION = item("Other Wire", "mentions-a-url", "Amber lynx sorts the mail", 7).model_copy(
    update={"description": f"Earlier coverage at {H2['url']}?ref=feed gorvil tamsek"})
# Shares a phrase of H1's title, not the whole title: not a leak, so it is kept.
PHRASE_ONLY = item("Test Wire", "phrase-only", "Zinnia quarrel ends early", 8)
PLAIN = item("Other Wire", "plain-three", "Cobalt finch tunes a harp", 9)


def drop_of() -> Callable[[FeedItem], bool]:
    return recordings.heldout_filter(rows_of(LABELS), frozenset(HELDOUT_IDS))


def test_builder_filter_drops_an_item_whose_title_contains_a_held_out_title() -> None:
    drop = drop_of()
    assert drop(CONTAINS_TITLE) is True
    assert held_leaks("fetch.json", CONTAINS_TITLE.model_dump_json()), "the case must be one rule 8 flags"


def test_builder_filter_drops_an_item_whose_description_holds_a_held_out_url() -> None:
    assert drop_of()(URL_IN_DESCRIPTION) is True


def test_builder_filter_keeps_a_shared_phrase_and_unrelated_items() -> None:
    drop = drop_of()
    assert drop(PHRASE_ONLY) is False
    assert drop(PLAIN) is False


def test_builder_filter_never_matches_on_dev_half_rows_inside_a_longer_title() -> None:
    it = item("Test Wire", "dev-inside", f"Update: {DEV_ROW['title']} at noon", 10)
    assert drop_of()(it) is False


def test_builder_recording_run_drops_containment_cases_and_fetch_json_passes_rule_8(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    point_split(monkeypatch, *write_split(tmp_path / "split"))
    day = Day(tmp_path, monkeypatch)
    items = [CONTAINS_TITLE, URL_IN_DESCRIPTION, PHRASE_ONLY, PLAIN]
    day.asked = serve_feeds(monkeypatch, items)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    with caplog.at_level(logging.INFO):
        assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted([PHRASE_ONLY.url, PLAIN.url])
    assert "heldout_dropped: 2" in caplog.text
    text = (day.out / "state" / "fetch.json").read_text(encoding="utf-8")
    assert not held_leaks("fetch.json", text)
    for path in sorted((day.record / "feeds").glob("*.xml")):
        assert not held_leaks(path.name, path.read_text(encoding="utf-8"))


def test_builder_non_recording_run_keeps_containment_cases(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split(monkeypatch, *write_split(tmp_path / "split"))
    day = Day(tmp_path, monkeypatch)
    items = [CONTAINS_TITLE, URL_IN_DESCRIPTION, PHRASE_ONLY, PLAIN]
    day.asked = serve_feeds(monkeypatch, items)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY": "sk-ant-dummy-live-key-not-real-1111"})
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in items)
