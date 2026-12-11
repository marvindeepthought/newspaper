"""R1 fix round 2: red tests for the held-out filter in a recording run.

Written from issue R1, the owner's approval of 11 Dec ("lets do it then") as relayed, and the
contract in pipeline/README.md "Real recordings (issue R1)", section "Held-out filter (fix round 2)":

- A run that records (`recordings.record_dir_for` returns a folder) drops every fetched item that
  matches a held-out label (same canonical URL, or same title after `leak.normalise_title`) before
  `state/fetch.json` is written, so cluster, score and summarise never see it.
- A run that doesn't record (live key, both keys, no key, `--replies` replay, shallow `--out`)
  never filters and never reads the split files.
- Nothing in `state/fetch.json`, the set's `feeds/`, `state/` or `replies/`, or any model request,
  names a held-out id, URL or title (checked with `leak.scan_text`).
- The count goes to the console log (`heldout_dropped: <n>`) and the manifest (`heldout_dropped`);
  import accepts it.
- Split files that can't be read while recording stop the run before any model call; the error
  and the logs never name a held-out title or URL.

Seams (README): `recordings.HELDOUT_LABELS`, `recordings.HELDOUT_MANIFEST` (read at call time),
`recordings.load_heldout`, `recordings.heldout_filter`, `finish(..., heldout_dropped=...)`,
`Manifest.heldout_dropped`.

Every label, feed item and reply is synthetic and built in tmp_path (made-up words on a made-up
host); the real test set is never read by these tests. No network (feeds and pages are served by
an in-memory getter, the live transport by an in-memory fake), dummy keys only, fixed clock.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pipeline import fetch, llm, recordings
from pipeline import run as runner
from pipeline.__main__ import main as cli_main
from pipeline.eval import leak, split
from pipeline.eval.split import LabelRow
from pipeline.ids import canonical_url, story_id
from pipeline.meter import RecordedTransport
from pipeline.models import FeedItem, FetchOutput
from pipeline.recordings import Manifest, RecordingError, import_set
from pipeline.tests.test_recordings import (
    DAY_S,
    ENV,
    NOW,
    PRICES_FILE,
    PROMPTS,
    Run,
    edit_manifest,
    make_artifact,
    recording,
    rss_bytes,
    write_json,
)

KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_DEV", "ANTHROPIC_AUTH_TOKEN")
LIVE = "sk-ant-dummy-live-key-not-real-1111"
DEV = "sk-ant-dummy-dev-key-not-real-2222"

HOST = "https://news.example.test/story/"
TEST_FEED = "https://news.example.test/feed/test.rss"
OTHER_FEED = "https://news.example.test/feed/other.rss"
SOURCES_YAML = (
    "feeds:\n"
    f'  - {{name: Test Wire, topic: india, url: "{TEST_FEED}"}}\n'
    f'  - {{name: Other Wire, topic: world, url: "{OTHER_FEED}"}}\n'
)

SYN = ("gorvil tamsek ploven drusk weltar fennic olbra quisset marnow zeltic harrop vindle "
       "cospar lunmet briskal tovane").split()


def syn(n: int, offset: int) -> str:
    return " ".join(SYN[(i + offset) % len(SYN)] for i in range(n))


AT = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)  # 01:30 IST on the edition date: inside the window


def item(source: str, slug: str, title: str, k: int) -> FeedItem:
    # 45-word descriptions, so no kept story is thin on RSS text and summarise is called for each.
    return FeedItem(source=source, url=HOST + slug, title=title, description=syn(45, k),
                    published_at=AT + timedelta(minutes=k))


# Fetched items. A and B match held-out labels; C matches a dev-half label; D and E match nothing.
A = item("Test Wire", "heldout-by-url", "Copper kestrel files a ledger", 1)
B = item("Other Wire", "renamed-elsewhere", "Velvet Otter’s Bridge—Reopens!", 2)
C = item("Test Wire", "dev-half-story", "Marigold tram swaps its bell", 3)
D = item("Other Wire", "plain-one", "Granite heron paints a fence", 4)
E = item("Test Wire", "plain-two", "Saffron glacier counts its kites", 5)
ITEMS = [A, B, C, D, E]
KEPT = [C, D, E]
DROPPED = [A, B]


def label_id(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()[:12]


def label(url: str, title: str, lab: str = "in") -> dict[str, str]:
    return {"id": label_id(url), "title": title, "source": "Test Wire", "topic": "World",
            "batch": "synthetic-1", "url": url, "label": lab}


# Held-out rows. H1 has A's URL in another spelling (canonical URLs equal) and an unrelated title;
# H2 has B's title written differently (normalised titles equal) on another URL; H3 matches nothing.
H1 = label("HTTPS://News.Example.Test/story/heldout-by-url/?utm=feed#top", "Zinnia quarrel over lantern tolls")
H2 = label(HOST + "velvet-original", "velvet otter's bridge -- reopens", "must")
H3 = label(HOST + "never-fetched", "Obsidian walrus wins the pageant", "out")
DEV_ROW = label(HOST + "dev-half-story", "Marigold tram swaps its bell")  # dev half: never filtered
LABELS = [H1, H2, H3, DEV_ROW]
HELDOUT_IDS = [H1["id"], H2["id"], H3["id"]]
HELDOUT_TEXTS = [H1["url"], H2["url"], H3["url"], H1["title"], H2["title"], H3["title"], A.url, A.title,
                 B.url, B.title]


def rows_of(labels: Sequence[Mapping[str, str]]) -> list[LabelRow]:
    return [LabelRow(**{f: r[f] for f in split.REQUIRED_FIELDS}) for r in labels]  # type: ignore[arg-type]


HELD_ROWS = rows_of([H1, H2, H3])

# The new seams, reached through an `Any` alias so the file type-checks the same before and after
# the builder adds them (no `type: ignore` that would turn unused).
REC: Any = recordings


def write_split(folder: Path, labels: Sequence[Mapping[str, str]] = LABELS,
                heldout_ids: Sequence[str] = HELDOUT_IDS) -> tuple[Path, Path]:
    labels_path = folder / "labels.jsonl"
    manifest_path = folder / "split.json"
    folder.mkdir(parents=True, exist_ok=True)
    labels_path.write_text("".join(json.dumps(r) + "\n" for r in labels), encoding="utf-8")
    write_json(manifest_path, {"version": split.MANIFEST_VERSION, "method": split.METHOD,
                               "heldout_ids": list(heldout_ids), "heldout_count": len(heldout_ids)})
    return labels_path, manifest_path


def point_split(monkeypatch: pytest.MonkeyPatch, labels_path: Path, manifest_path: Path) -> None:
    # raising=False: before the builder adds the attributes, the test fails on its assertions
    # (not-implemented), not in setup.
    monkeypatch.setattr(recordings, "HELDOUT_LABELS", labels_path, raising=False)
    monkeypatch.setattr(recordings, "HELDOUT_MANIFEST", manifest_path, raising=False)


def held_leaks(name: str, text: str, kinds: tuple[str, ...] = ("id", "url", "title")) -> list[leak.Leak]:
    return [f for f in leak.scan_text(Path(name), text, HELD_ROWS) if f.kind in kinds]


# --- environment -----------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")
    for name, value in (("GITHUB_RUN_ID", "4242"), ("GITHUB_RUN_ATTEMPT", "1"), ("GITHUB_SHA", "f" * 40)):
        monkeypatch.setenv(name, value)


KEY_CASES: dict[str, dict[str, str]] = {
    "live-key": {"ANTHROPIC_API_KEY": LIVE},
    "both-keys": {"ANTHROPIC_API_KEY": LIVE, "ANTHROPIC_API_KEY_DEV": DEV},
    "no-key": {},
}


def set_keys(monkeypatch: pytest.MonkeyPatch, keys: Mapping[str, str]) -> None:
    for name, value in keys.items():
        monkeypatch.setenv(name, value)


def serve_feeds(monkeypatch: pytest.MonkeyPatch, items: Sequence[FeedItem] = ITEMS) -> list[str]:
    """`fetch.httpx_getter` (feeds and full-text pages both use it) replaced by an in-memory getter:
    the two synthetic feeds, 404 for everything else (robots.txt, pages). Returns the URLs asked."""
    feeds = {TEST_FEED: rss_bytes([i for i in items if i.source == "Test Wire"]),
             OTHER_FEED: rss_bytes([i for i in items if i.source == "Other Wire"])}
    asked: list[str] = []

    def get(url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
        asked.append(url)
        body = feeds.get(url)
        return fetch.Response(200, body) if body is not None else fetch.Response(404, b"")

    monkeypatch.setattr(fetch, "httpx_getter", lambda client=None: get)
    return asked


# --- a live transport that never opens a socket ------------------------------------------------------


def score_reply(clusters: Sequence[FeedItem]) -> str:
    topics = ["India", "World", "Business"]
    return json.dumps({"scores": [
        {"cluster_id": story_id(it.url), "topic": topics[i % 3], "score": 7, "excluded": False,
         "reason": "7 to 8: synthetic reason gorvil tamsek ploven", "continues": None, "new_fact": None}
        for i, it in enumerate(clusters)]})


def summarise_reply() -> str:
    return json.dumps({"headline": "Synthetic gorvil tamsek ploven drusk", "summary": syn(55, 7),
                       "why": syn(20, 3)})


def fake_replies(folder: Path) -> Path:
    """Replies for the filtered day (C, D, E, each its own cluster)."""
    replies = {
        "cluster-0": recording("cluster", json.dumps({"clusters": [{"urls": [it.url]} for it in KEPT]})),
        "score-0": recording("score", score_reply(KEPT)),
    }
    for it in KEPT:
        replies[f"summarise-{story_id(it.url)}"] = recording("summarise", summarise_reply())
    for name, rec in replies.items():
        write_json(folder / f"{name}.json", rec)
    return folder


class FakeLive:
    """Stands in for `llm.AnthropicTransport()`: serves `replies_dir` and keeps every request."""

    replies_dir: Path
    requests: list[Mapping[str, object]]
    calls: list[str]

    def __init__(self) -> None:
        self._inner = RecordedTransport(type(self).replies_dir)

    def count_tokens(self, request: Mapping[str, object]) -> int:
        type(self).calls.append("count_tokens")
        type(self).requests.append(request)
        return self._inner.count_tokens(request)

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        type(self).calls.append(f"send {reply_name}")
        type(self).requests.append(request)
        return self._inner.send(request, reply_name)


def fake_live(monkeypatch: pytest.MonkeyPatch, replies_dir: Path) -> type[FakeLive]:
    cls = type("FakeLiveH", (FakeLive,), {"replies_dir": replies_dir, "requests": [], "calls": []})
    monkeypatch.setattr(llm, "AnthropicTransport", cls)
    return cls


# --- a run -----------------------------------------------------------------------------------------


class Day:
    """A run folder layout in tmp_path: dev/runs/<date>/v1/ (deep, dev-run's layout) or a shallow one."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, out: Path | None = None) -> None:
        monkeypatch.chdir(tmp_path)
        self.tmp = tmp_path
        self.out = out if out is not None else tmp_path / "dev" / "runs" / DAY_S / "v1"
        self.record = tmp_path / "dev" / "recordings"
        self.feeds = tmp_path / "feeds"
        self.feeds.mkdir()
        self.sources = tmp_path / "sources.yaml"
        self.sources.write_text(SOURCES_YAML, encoding="utf-8")
        self.asked = serve_feeds(monkeypatch)
        self.fake = fake_live(monkeypatch, fake_replies(tmp_path / "fake"))

    def argv(self, *extra: str) -> list[str]:
        return ["run", "--now", NOW.isoformat(), "--feeds", str(self.feeds), "--sources", str(self.sources),
                "--out", str(self.out), *extra]

    def fetched(self) -> list[str]:
        path = self.out / "state" / "fetch.json"
        assert path.is_file(), "state/fetch.json was not written"
        return [it.url for it in FetchOutput.model_validate_json(path.read_bytes()).items]


def seen_text(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], out: Path) -> str:
    captured = capsys.readouterr()
    summary = out / "summary.txt"
    return caplog.text + captured.out + captured.err + (summary.read_text(encoding="utf-8") if summary.exists() else "")


def recording_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Day:
    point_split(monkeypatch, *write_split(tmp_path / "split"))
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    return day


# =================================================================================================
# The seam: heldout_filter and load_heldout
# =================================================================================================


def predicate() -> Callable[[FeedItem], bool]:
    return REC.heldout_filter(rows_of(LABELS), frozenset(HELDOUT_IDS))  # type: ignore[no-any-return]


@pytest.mark.parametrize("url", [
    HOST + "heldout-by-url",
    "https://NEWS.EXAMPLE.TEST/story/heldout-by-url/",
    "https://news.example.test/story/heldout-by-url?utm=rss",
    "https://news.example.test/story/heldout-by-url#comments",
], ids=["same", "host-case-trailing-slash", "query", "fragment"])
def test_criterion_1_heldout_filter_drops_an_item_with_a_held_out_url(url: str) -> None:
    it = A.model_copy(update={"url": url, "title": "An unrelated synthetic heading"})
    assert predicate()(it) is True


@pytest.mark.parametrize("title", [
    "velvet otter's bridge -- reopens",
    "Velvet Otter’s Bridge—Reopens!",
    "VELVET   OTTER S BRIDGE: REOPENS",
], ids=["as-labelled", "typographic", "upper-and-punctuation"])
def test_criterion_1_heldout_filter_drops_an_item_with_a_held_out_title_after_normalise_title(title: str) -> None:
    it = D.model_copy(update={"title": title, "url": HOST + "some-other-place"})
    assert leak.normalise_title(title) == leak.normalise_title(H2["title"])
    assert predicate()(it) is True


def test_criterion_1_heldout_filter_keeps_dev_half_and_unrelated_items() -> None:
    keep = predicate()
    assert [keep(it) for it in ITEMS] == [True, True, False, False, False]


def test_criterion_1_load_heldout_reads_the_module_paths_at_call_time(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split(monkeypatch, *write_split(tmp_path / "split"))
    rows = REC.load_heldout()
    assert sorted(r.id for r in rows) == sorted(HELDOUT_IDS)


def test_criterion_1_load_heldout_takes_explicit_paths(tmp_path: Path) -> None:
    labels_path, manifest_path = write_split(tmp_path / "split")
    rows = REC.load_heldout(labels_path, manifest_path)
    assert sorted(r.id for r in rows) == sorted(HELDOUT_IDS)


def _missing_labels(folder: Path) -> tuple[Path, Path, str]:
    labels_path, manifest_path = write_split(folder)
    labels_path.unlink()
    return labels_path, manifest_path, "labels.jsonl"


def _missing_manifest(folder: Path) -> tuple[Path, Path, str]:
    labels_path, manifest_path = write_split(folder)
    manifest_path.unlink()
    return labels_path, manifest_path, "split.json"


def _bad_manifest(folder: Path) -> tuple[Path, Path, str]:
    labels_path, manifest_path = write_split(folder)
    manifest_path.write_text('{"version": 99, "method": "unknown"}', encoding="utf-8")
    return labels_path, manifest_path, "split.json"


def _bad_labels(folder: Path) -> tuple[Path, Path, str]:
    labels_path, manifest_path = write_split(folder)
    # A broken line that holds a held-out title and URL: the error must not repeat them.
    labels_path.write_text(labels_path.read_text(encoding="utf-8")
                           + f'{{"title": "{H3["title"]}", "url": "{H3["url"]}"\n', encoding="utf-8")
    return labels_path, manifest_path, "labels.jsonl"


def _heldout_id_not_in_labels(folder: Path) -> tuple[Path, Path, str]:
    labels_path, manifest_path = write_split(folder, labels=[H2, H3, DEV_ROW])  # H1 deleted from the labels
    return labels_path, manifest_path, ""


UNREADABLE: dict[str, Callable[[Path], tuple[Path, Path, str]]] = {
    "labels-missing": _missing_labels,
    "manifest-missing": _missing_manifest,
    "manifest-bad": _bad_manifest,
    "labels-bad-line": _bad_labels,
    "heldout-id-not-in-labels": _heldout_id_not_in_labels,
}


@pytest.mark.parametrize("case", list(UNREADABLE), ids=list(UNREADABLE))
def test_criterion_1_load_heldout_unreadable_raises_recording_error_naming_no_title_or_url(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    labels_path, manifest_path, names = UNREADABLE[case](tmp_path / "split")
    point_split(monkeypatch, labels_path, manifest_path)
    with pytest.raises(RecordingError) as err:
        REC.load_heldout()
    message = str(err.value)
    if names:
        assert names in message
    assert not held_leaks("error.txt", message, ("url", "title"))
    assert not any(t in message for t in HELDOUT_TEXTS)


# =================================================================================================
# A recording run drops held-out items before state/fetch.json
# =================================================================================================


def test_criterion_1_recording_run_drops_held_out_items_by_url_and_by_title_before_fetch_json(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = recording_day(tmp_path, monkeypatch)
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert set(day.asked) >= {TEST_FEED, OTHER_FEED}  # it went live (through the fake getter)
    got = day.fetched()
    assert A.url not in got, "held-out by URL was kept"
    assert B.url not in got, "held-out by title was kept"
    # Fetch's order (source order, then feed order) with the held-out items taken out.
    assert got == [C.url, E.url, D.url]


def test_criterion_1_recording_run_keeps_every_item_when_none_is_held_out(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    point_split(monkeypatch, *write_split(tmp_path / "split", labels=[H3, DEV_ROW], heldout_ids=[H3["id"]]))
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    with caplog.at_level(logging.INFO):
        assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in ITEMS)
    assert "heldout_dropped: 0" in caplog.text
    assert json.loads((day.record / "manifest.json").read_text(encoding="utf-8"))["heldout_dropped"] == 0


def test_criterion_1_recording_run_logs_and_writes_the_dropped_count(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    day = recording_day(tmp_path, monkeypatch)
    with caplog.at_level(logging.INFO):
        assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert "heldout_dropped: 2" in caplog.text
    manifest = json.loads((day.record / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["heldout_dropped"] == 2


def test_criterion_1_recording_run_full_day_nothing_written_or_sent_names_a_held_out_story(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A whole recording run: no model request, no state file, no rebuilt feed and no reply in the
    set names a held-out id, URL or title (leak.scan_text, as import rule 8 does)."""
    day = recording_day(tmp_path, monkeypatch)
    cli_main(day.argv())
    assert any(c.startswith("send summarise-") for c in day.fake.calls), "the run never reached summarise"
    for i, request in enumerate(day.fake.requests):
        assert not held_leaks(f"request-{i}.json", json.dumps(request)), f"request {i} shows a held-out story"
    fetch_json = day.out / "state" / "fetch.json"
    assert not held_leaks("fetch.json", fetch_json.read_text(encoding="utf-8"))
    files = sorted(p for p in day.record.rglob("*") if p.is_file())
    rels = {p.relative_to(day.record).as_posix() for p in files}
    assert any(r.startswith("feeds/") for r in rels) and any(r.startswith("replies/") for r in rels)
    for path in files:
        rel = path.relative_to(day.record).as_posix()
        if rel == recordings.PAGE_WINDOWS:
            continue
        assert not held_leaks(rel, path.read_text(encoding="utf-8")), f"{rel} names a held-out story"


def test_criterion_1_recording_run_feeds_match_the_filtered_fetch_json(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = recording_day(tmp_path, monkeypatch)
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    feeds = "".join(p.read_text(encoding="utf-8") for p in sorted((day.record / "feeds").glob("*.xml")))
    for it in KEPT:
        assert it.url in feeds
    for it in DROPPED:
        assert it.url not in feeds
    assert not held_leaks("feeds.xml", feeds)


def test_criterion_1_recording_run_log_and_summary_name_no_held_out_title_or_url(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str]) -> None:
    day = recording_day(tmp_path, monkeypatch)
    with caplog.at_level(logging.DEBUG):
        cli_main(day.argv())
    seen = seen_text(caplog, capsys, day.out)
    assert "heldout_dropped: 2" in seen
    assert not held_leaks("console.log", seen, ("url", "title"))
    for it in DROPPED:
        assert it.url not in seen and it.title not in seen


# =================================================================================================
# A run that doesn't record never filters (and never reads the split files)
# =================================================================================================


def point_split_nowhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split(monkeypatch, tmp_path / "absent" / "labels.jsonl", tmp_path / "absent" / "split.json")


@pytest.mark.parametrize("keys", list(KEY_CASES.values()), ids=list(KEY_CASES))
def test_criterion_1_production_like_run_never_filters(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keys: dict[str, str]) -> None:
    point_split_nowhere(tmp_path, monkeypatch)
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, keys)
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in ITEMS)
    assert not day.record.exists()


def test_criterion_1_production_like_run_filters_nothing_even_with_readable_split_files(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split(monkeypatch, *write_split(tmp_path / "split"))
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, KEY_CASES["live-key"])
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in ITEMS)


def test_criterion_1_replay_run_never_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split_nowhere(tmp_path, monkeypatch)
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    (day.feeds / "test-wire.xml").write_bytes(rss_bytes([i for i in ITEMS if i.source == "Test Wire"]))
    (day.feeds / "other-wire.xml").write_bytes(rss_bytes([i for i in ITEMS if i.source == "Other Wire"]))
    replies = fake_replies(tmp_path / "replay")
    assert cli_main(day.argv("--replies", str(replies), "--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in ITEMS)
    assert not day.record.exists()


def test_criterion_1_shallow_out_run_never_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    point_split_nowhere(tmp_path, monkeypatch)
    day = Day(tmp_path, monkeypatch, out=Path("v1"))
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    assert cli_main(day.argv("--kill-after", "fetch")) == runner.EXIT_KILLED
    assert sorted(day.fetched()) == sorted(it.url for it in ITEMS)


# =================================================================================================
# Fail closed: unreadable split files stop a recording run before any model call
# =================================================================================================


@pytest.mark.parametrize("case", list(UNREADABLE), ids=list(UNREADABLE))
def test_criterion_1_recording_run_with_unreadable_split_fails_before_any_model_call(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str], case: str) -> None:
    labels_path, manifest_path, _ = UNREADABLE[case](tmp_path / "split")
    point_split(monkeypatch, labels_path, manifest_path)
    day = Day(tmp_path, monkeypatch)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    with caplog.at_level(logging.DEBUG):
        code = cli_main(day.argv())
    assert day.fake.calls == [], "a model call was made"
    assert code == runner.EXIT_ERROR
    assert not (day.out / "state" / "fetch.json").exists()
    for part in ("replies", "feeds", "state"):
        assert not (day.record / part).exists(), f"the set holds {part}/"
    line = (day.out / "summary.txt").read_text(encoding="utf-8")
    assert line.startswith("error: RecordingError")
    seen = seen_text(caplog, capsys, day.out)
    assert not held_leaks("console.log", seen, ("url", "title"))
    assert not any(t in seen for t in HELDOUT_TEXTS)


# =================================================================================================
# Manifest: heldout_dropped is written by finish and accepted by import
# =================================================================================================


def test_criterion_1_finish_writes_heldout_dropped_given(tmp_path: Path) -> None:
    run = Run(tmp_path)
    got = REC.finish(run.record, run.out, run.artifacts, run.sources, NOW, ENV, heldout_dropped=3)
    assert got.heldout_dropped == 3
    assert json.loads((run.record / "manifest.json").read_text(encoding="utf-8"))["heldout_dropped"] == 3


def test_criterion_1_finish_writes_heldout_dropped_0_by_default(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    assert json.loads((run.record / "manifest.json").read_text(encoding="utf-8"))["heldout_dropped"] == 0


def test_criterion_1_manifest_model_has_heldout_dropped_defaulting_to_0() -> None:
    assert "heldout_dropped" in Manifest.model_fields
    assert Manifest.model_fields["heldout_dropped"].default == 0


def test_criterion_1_import_accepts_a_manifest_with_heldout_dropped(tmp_path: Path) -> None:
    art = make_artifact(tmp_path)
    edit_manifest(art, heldout_dropped=5)
    dest = import_set(art, dest_root=tmp_path / "real", prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert json.loads((dest / "manifest.json").read_text(encoding="utf-8"))["heldout_dropped"] == 5


@pytest.mark.parametrize("value", [-1, True, "2", 1.5], ids=["negative", "bool", "string", "float"])
def test_criterion_1_import_refuses_a_bad_heldout_dropped(tmp_path: Path, value: Any) -> None:
    art = make_artifact(tmp_path)
    edit_manifest(art, heldout_dropped=value)
    with pytest.raises(RecordingError) as err:
        import_set(art, dest_root=tmp_path / "real", prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert "manifest.json" in str(err.value)
    assert not (tmp_path / "real" / DAY_S).exists()


def test_criterion_1_import_rule_8_reads_the_same_held_out_files_as_the_filter(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A synthetic held-out label whose title is one of the artifact's fetched titles: import
    (rule 8, the backstop) refuses the set when HELDOUT_LABELS/HELDOUT_MANIFEST point at it."""
    art = make_artifact(tmp_path)
    fetched = FetchOutput.model_validate_json((art / "state" / "fetch.json").read_bytes())
    planted = label(HOST + "elsewhere-entirely", fetched.items[-1].title)
    point_split(monkeypatch, *write_split(tmp_path / "split", labels=[planted, DEV_ROW],
                                          heldout_ids=[planted["id"]]))
    with pytest.raises(RecordingError) as err:
        import_set(art, dest_root=tmp_path / "real", prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert "rule 8" in str(err.value)
    assert planted["title"] not in str(err.value)
    assert not (tmp_path / "real" / DAY_S).exists()
