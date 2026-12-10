"""P1 unit tests: edition date, fixed window, feed download (timeouts, retries), parsing,
failure counts and the user agent. Feeds are synthetic, on a made-up host; no network
(a mock transport stands in for HTTP)."""
from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx2
import pytest

from pipeline import fetch
from pipeline.fetch import IST
from pipeline.ids import canonical_url, story_id
from pipeline.models import RunContext
from pipeline.sources import SourcesError, load_sources, parse_sources, source_id

HOST = "news.example.test"
ROOT = Path(__file__).resolve().parents[2]


def rss(items: list[tuple[str, datetime | None]]) -> bytes:
    body = "".join(
        f"<item><title>Title {key}</title><link>https://{HOST}/story/{key}</link>"
        f"<description>lamp river stone {key}</description>"
        + (f"<pubDate>{format_datetime(when)}</pubDate>" if when else "")
        + "</item>"
        for key, when in items
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{body}</channel></rss>'.encode()


def sources_file(tmp_path: Path, names: list[str]) -> Path:
    lines = ["# synthetic", "feeds:"] + [
        f'  - {{name: {n}, topic: india, url: "https://{HOST}/{source_id(n)}.rss"}}' for n in names
    ]
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "sources.yaml"
    path.write_text("\n".join(lines) + "\n")
    return path


def make_ctx(tmp_path: Path, now: datetime, names: list[str], *, offline: bool = True,
             health: bool = True) -> RunContext:
    return RunContext(
        now=now,
        edition_date=fetch.edition_date(now),
        edition_version=1,
        feeds_dir=tmp_path / "feeds",
        replies_dir=tmp_path / "replies" if offline else None,
        sources_file=sources_file(tmp_path, names),
        health_file=tmp_path / "health.json" if health else None,
        out_dir=tmp_path / "runs" / "v1",
    )


def log_rows(ctx: RunContext) -> list[dict[str, object]]:
    return [json.loads(line) for line in (ctx.out_dir / "log.jsonl").read_text().splitlines()]


# --- edition date and window -------------------------------------------------------------------


def test_edition_date_is_the_ist_date() -> None:
    assert fetch.edition_date(datetime(2026, 12, 10, 23, 37, tzinfo=UTC)) == date(2026, 12, 11)
    assert fetch.edition_date(datetime(2026, 12, 10, 18, 29, tzinfo=UTC)) == date(2026, 12, 10)


def test_edition_date_needs_an_offset() -> None:
    with pytest.raises(ValueError):
        fetch.edition_date(datetime(2026, 12, 11, 5, 7))


def test_window_is_the_24_hours_before_0507_ist() -> None:
    start, end = fetch.fetch_window(date(2026, 12, 11))
    assert end == datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    assert start == datetime(2026, 12, 10, 5, 7, tzinfo=IST)
    assert fetch.in_window(start, (start, end))
    assert not fetch.in_window(end, (start, end))


def test_late_start_at_0640_ist_gets_the_same_window_as_0507(tmp_path: Path) -> None:
    on_time = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    late = datetime(2026, 12, 11, 6, 40, tzinfo=IST)
    assert fetch.fetch_window(fetch.edition_date(late)) == fetch.fetch_window(fetch.edition_date(on_time))

    # Through the stage: an item published at 05:30 IST (after the window, before the late start)
    # is out for both runs; one from the window is in for both.
    feed = rss([
        ("inside", datetime(2026, 12, 10, 20, 0, tzinfo=IST)),
        ("after", datetime(2026, 12, 11, 5, 30, tzinfo=IST)),
        ("before", datetime(2026, 12, 10, 5, 0, tzinfo=IST)),
    ])
    kept = []
    for i, now in enumerate((on_time, late)):
        ctx = make_ctx(tmp_path / str(i), now, ["Wire"])
        ctx.feeds_dir.mkdir(parents=True)
        (ctx.feeds_dir / "wire.xml").write_bytes(feed)
        kept.append([item.url for item in fetch.run(ctx).items])
    assert kept[0] == kept[1] == [f"https://{HOST}/story/inside"]


# --- download: timeouts, retries, user agent ---------------------------------------------------


class Recorder:
    """A mock transport: per-path behaviour, every request recorded."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        action = self.routes[request.url.path]
        if isinstance(action, Exception):
            raise action
        if isinstance(action, int):
            return httpx2.Response(action)
        assert isinstance(action, bytes)
        return httpx2.Response(200, content=action)

    def getter(self) -> fetch.Getter:
        return fetch.httpx_getter(httpx2.Client(transport=httpx2.MockTransport(self)))

    def hits(self, path: str) -> list[httpx2.Request]:
        return [r for r in self.requests if r.url.path == path]


def test_a_feed_that_times_out_is_skipped_and_logged_and_others_kept(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    now = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    inside = datetime(2026, 12, 10, 20, 0, tzinfo=IST)
    rec = Recorder({
        "/slow-wire.rss": httpx2.ReadTimeout("timed out"),
        "/good-wire.rss": rss([("a", inside), ("b", inside)]),
    })
    sleeps: list[float] = []
    ctx = make_ctx(tmp_path, now, ["Slow Wire", "Good Wire"], offline=False)

    with caplog.at_level(logging.WARNING, logger="pipeline.fetch"):
        out = fetch.run(ctx, get=rec.getter(), sleep=sleeps.append)

    assert [i.url for i in out.items] == [f"https://{HOST}/story/a", f"https://{HOST}/story/b"]
    assert all(i.source == "Good Wire" for i in out.items)
    assert len(rec.hits("/slow-wire.rss")) == 1 + fetch.FEED_RETRIES == 3
    assert len(rec.hits("/good-wire.rss")) == 1
    assert len(sleeps) == 2
    assert any("slow-wire" in r.getMessage() and "ReadTimeout" in r.getMessage() for r in caplog.records)
    assert not (ctx.feeds_dir / "slow-wire.xml").exists()
    for request in rec.requests:
        timeout = request.extensions["timeout"]
        assert all(timeout[k] == 15.0 for k in ("connect", "read", "write", "pool")), timeout
    assert json.loads(ctx.health_file.read_text()) == {"good-wire": 0, "slow-wire": 1}  # type: ignore[union-attr]


def test_feed_timeout_and_retries_are_15s_and_2() -> None:
    assert fetch.FEED_TIMEOUT_S == 15.0
    assert fetch.FEED_RETRIES == 2


def test_5xx_is_retried_and_other_4xx_is_not() -> None:
    rec = Recorder({"/busy.rss": 503, "/gone.rss": 403})
    get = rec.getter()
    with pytest.raises(fetch.FeedFetchError, match="HTTP 503 after 3"):
        fetch.download(f"https://{HOST}/busy.rss", get, sleep=lambda s: None)
    with pytest.raises(fetch.FeedFetchError, match="HTTP 403 after 1"):
        fetch.download(f"https://{HOST}/gone.rss", get, sleep=lambda s: None)
    assert len(rec.hits("/busy.rss")) == 3
    assert len(rec.hits("/gone.rss")) == 1


def test_a_retry_that_succeeds_keeps_the_feed() -> None:
    calls: list[int] = []

    def flaky(url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
        calls.append(1)
        if len(calls) < 3:
            raise httpx2.ConnectError("refused")
        return fetch.Response(200, b"<rss/>")

    assert fetch.download(f"https://{HOST}/x.rss", flaky, sleep=lambda s: None) == b"<rss/>"
    assert len(calls) == 3


def test_a_failed_download_removes_a_stale_feed_file(tmp_path: Path) -> None:
    rec = Recorder({"/wire.rss": httpx2.ConnectError("refused")})
    feeds = load_sources(sources_file(tmp_path, ["Wire"]))
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "wire.xml").write_bytes(rss([]))
    failed = fetch.download_feeds(feeds, tmp_path / "feeds", rec.getter(), sleep=lambda s: None)
    assert set(failed) == {"wire"}
    assert not (tmp_path / "feeds" / "wire.xml").exists()


def test_user_agent_has_no_personal_details() -> None:
    ua = fetch.USER_AGENT
    assert ua.startswith("newspaper-pipeline/")
    assert "@" not in ua and "://" not in ua and "github" not in ua.lower()
    rec = Recorder({"/wire.rss": rss([])})
    fetch.download(f"https://{HOST}/wire.rss", rec.getter())
    assert rec.requests[0].headers["user-agent"] == ua


def test_offline_runs_never_download(tmp_path: Path) -> None:
    def no_network(url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
        raise AssertionError("offline run made a request")

    ctx = make_ctx(tmp_path, datetime(2026, 12, 11, 5, 7, tzinfo=IST), ["Wire"])
    assert fetch.run(ctx, get=no_network).items == []


# --- parsing -----------------------------------------------------------------------------------


def test_missing_or_broken_feed_is_failed_and_others_kept(tmp_path: Path) -> None:
    now = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    ctx = make_ctx(tmp_path, now, ["Missing", "Broken", "Fine"])
    ctx.feeds_dir.mkdir(parents=True)
    (ctx.feeds_dir / "broken.xml").write_bytes(b"<rss><channel><item>")
    (ctx.feeds_dir / "fine.xml").write_bytes(rss([("a", datetime(2026, 12, 10, 20, 0, tzinfo=IST))]))
    out = fetch.run(ctx)
    assert [i.url for i in out.items] == [f"https://{HOST}/story/a"]
    assert json.loads(ctx.health_file.read_text()) == {"broken": 1, "fine": 0, "missing": 1}  # type: ignore[union-attr]


def test_log_has_one_line_per_item(tmp_path: Path) -> None:
    now = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    ctx = make_ctx(tmp_path, now, ["Wire"])
    ctx.feeds_dir.mkdir(parents=True)
    (ctx.feeds_dir / "wire.xml").write_bytes(rss([
        ("in", datetime(2026, 12, 10, 20, 0, tzinfo=IST)),
        ("old", datetime(2026, 12, 9, 20, 0, tzinfo=IST)),
        ("undated", None),
    ]))
    fetch.run(ctx)
    rows = log_rows(ctx)
    assert [(r["id"], r["decision"], r["kept"]) for r in rows] == [
        (story_id(f"https://{HOST}/story/in"), "in_window", True),
        (story_id(f"https://{HOST}/story/old"), "out_of_window", False),
        (story_id(f"https://{HOST}/story/undated"), "out_of_window", False),
    ]
    assert all(r["stage"] == "fetch" and r["topic"] is None and r["score"] is None for r in rows)


def test_items_follow_source_order_then_feed_order_and_duplicates_drop(tmp_path: Path) -> None:
    now = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
    t = datetime(2026, 12, 10, 20, 0, tzinfo=IST)
    ctx = make_ctx(tmp_path, now, ["Zeta", "Alpha"])
    ctx.feeds_dir.mkdir(parents=True)
    (ctx.feeds_dir / "zeta.xml").write_bytes(rss([("z2", t), ("z1", t + timedelta(hours=1))]))
    (ctx.feeds_dir / "alpha.xml").write_bytes(rss([("a1", t), ("z2", t)]))
    out = fetch.run(ctx)
    assert [i.url.rsplit("/", 1)[1] for i in out.items] == ["z2", "z1", "a1"]


def test_atom_feeds_parse() -> None:
    atom = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><title>T</title>'
        f'<entry><title>One</title><link rel="alternate" href="https://{HOST}/story/one"/>'
        "<summary>lamp river</summary><published>2026-12-10T20:00:00+05:30</published></entry>"
        f'<entry><title>Two</title><link href="https://{HOST}/story/two"/>'
        "<content>stone</content><updated>2026-12-10T14:00:00Z</updated></entry></feed>"
    ).encode()
    items = fetch.parse_feed(atom)
    assert [(i.url, i.description) for i in items] == [
        (f"https://{HOST}/story/one", "lamp river"),
        (f"https://{HOST}/story/two", "stone"),
    ]
    assert items[1].published == datetime(2026, 12, 10, 14, 0, tzinfo=UTC)


def test_not_a_feed_is_a_parse_error() -> None:
    with pytest.raises(fetch.FeedParseError):
        fetch.parse_feed(b"<html><body>nope</body></html>")
    with pytest.raises(fetch.FeedParseError):
        fetch.parse_feed(b"not xml")


def test_external_entities_are_not_fetched() -> None:
    doc = (
        b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
        b"<rss><channel><item><title>&x;</title></item></channel></rss>"
    )
    with pytest.raises(fetch.FeedParseError):
        fetch.parse_feed(doc)


def test_dates_without_a_zone_are_utc_and_junk_is_none() -> None:
    assert fetch.parse_date("Thu, 10 Dec 2026 12:00:00 -0000") == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert fetch.parse_date("2026-12-10T12:00:00") == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert fetch.parse_date("yesterday") is None
    assert fetch.parse_date("") is None


# --- failure counts ----------------------------------------------------------------------------


def test_failure_counts_persist_increment_and_reset(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    feeds = load_sources(sources_file(tmp_path, ["One", "Two"]))
    path.write_text(json.dumps({"one": 2, "two": 5, "retired": 4}))
    assert fetch.update_health(path, feeds, ["one"]) == {"one": 3, "two": 0, "retired": 4}
    assert json.loads(path.read_text()) == {"one": 3, "two": 0, "retired": 4}
    assert fetch.update_health(path, feeds, []) == {"one": 0, "two": 0, "retired": 4}


def test_failure_counts_start_at_zero_without_a_file(tmp_path: Path) -> None:
    feeds = load_sources(sources_file(tmp_path, ["One"]))
    assert fetch.update_health(tmp_path / "new" / "health.json", feeds, ["one"]) == {"one": 1}


def test_no_health_flag_persists_nothing(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, datetime(2026, 12, 11, 5, 7, tzinfo=IST), ["Wire"], health=False)
    fetch.run(ctx)
    assert not (tmp_path / "health.json").exists()


# --- sources and ids ---------------------------------------------------------------------------


def test_the_real_feed_list_parses() -> None:
    feeds = load_sources(ROOT / "config" / "sources.yaml")
    assert len(feeds) == 12
    assert feeds[0].id == "the-hindu-national"
    assert all(f.url.startswith("https://") for f in feeds)


def test_source_id_rule() -> None:
    assert source_id("The Hindu (national)") == "the-hindu-national"
    assert source_id("  BBC -- World!  ") == "bbc-world"


@pytest.mark.parametrize("text", [
    "",
    "items:\n  - {name: A, topic: india, url: x}\n",
    "feeds:\n  - name: A\n",
    "feeds:\n  - {name: A, topic: india}\n",
    "feeds:\n  - {name: A, topic: india, url: x, extra: y}\n",
    "feeds:\n  - {name: A, topic: india, url: x}\n  - {name: a, topic: india, url: y}\n",
])
def test_malformed_feed_lists_are_errors(text: str) -> None:
    with pytest.raises(SourcesError):
        parse_sources(text)


def test_quoted_values_and_comments() -> None:
    feeds = parse_sources("# c\nfeeds:\n  # c\n  - {name: 'A, B', topic: \"india\", url: \"x\"}\n")
    assert [(f.name, f.topic, f.url) for f in feeds] == [("A, B", "india", "x")]


def test_canonical_url() -> None:
    assert canonical_url("HTTPS://News.Example.Test/a/b/?q=1#frag") == f"https://{HOST}/a/b"
    assert story_id(f"https://{HOST}/a/b/") == story_id(f"https://{HOST}/a/b")
