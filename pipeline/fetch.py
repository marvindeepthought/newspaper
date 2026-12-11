"""Stage 1, fetch: the edition date, its fixed window, feed download and parsing (issue P1).

TDD section 6 stage 1 and section 10; pipeline/README.md (`--now`, `--feeds`, `--health`).

- The edition date is the IST date of the run's clock; the window is the 24 hours before
  05:07 IST on that date, so a late start or a retry gets the same window.
- Online (no `--replies`): each feed is downloaded into `<feeds>/<source id>.xml` with a
  15 s timeout and 2 retries; a feed that still fails has no file there.
- Then every feed file is parsed. A feed has failed when its file is missing or doesn't
  parse: it is skipped and logged, and the others are kept.
- Per-feed consecutive failure counts are rewritten in `--health` for the source-down alert (P9).
"""
from __future__ import annotations

import json
import logging
import os
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as dtime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from pipeline.ids import canonical_url, story_id
from pipeline.models import FeedItem, FetchOutput, RunContext
from pipeline.sources import Feed, load_sources

log = logging.getLogger("pipeline.fetch")

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # no daylight saving, so a fixed offset is exact
EDITION_START = dtime(5, 7)  # the edition's nominal start, IST
WINDOW = timedelta(hours=24)

FEED_TIMEOUT_S = 15.0
FEED_RETRIES = 2  # after the first attempt, so 3 attempts at most
RETRY_BACKOFF_S = 2.0
MAX_FEED_BYTES = 10 * 1024 * 1024
# A plain user agent with no personal details (TDD section 9).
USER_AGENT = "newspaper-pipeline/1.0 (daily news digest; feed reader)"


# --- edition date and window ---------------------------------------------------------------


def edition_date(now: datetime) -> date:
    """The IST date of `now`. `now` must carry its offset."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError(f"--now needs an offset: {now.isoformat()}")
    return now.astimezone(IST).date()


def fetch_window(day: date) -> tuple[datetime, datetime]:
    """[start, end): the 24 hours before 05:07 IST on `day`."""
    end = datetime.combine(day, EDITION_START, IST)
    return end - WINDOW, end


def in_window(published: datetime, window: tuple[datetime, datetime]) -> bool:
    start, end = window
    return start <= published < end


# --- download ---------------------------------------------------------------------------------


class FeedFetchError(Exception):
    """A feed that couldn't be downloaded after its retries."""


@dataclass(frozen=True)
class Response:
    status: int
    content: bytes


# One HTTP GET with a timeout: (url, headers, timeout seconds) -> Response.
# It raises on a transport failure (timeout, connection error).
Getter = Callable[[str, dict[str, str], float], Response]


def httpx_getter(client: Any | None = None) -> Getter:
    """The production getter, on `httpx2` (already in the lockfile through the `anthropic` SDK).
    Tests pass a client built on `httpx2.MockTransport`."""
    import httpx2

    owned = client or httpx2.Client(follow_redirects=True)

    def get(url: str, headers: dict[str, str], timeout: float) -> Response:
        r = owned.get(url, headers=headers, timeout=httpx2.Timeout(timeout))
        return Response(r.status_code, r.content)

    return get


@dataclass(frozen=True)
class FinalResponse:
    """A response with the URL it ended on after redirects (the scoring eval's pages, E1a)."""

    status: int
    final_url: str
    content: bytes


# One HTTP GET that also reports the final URL: (url, headers, timeout seconds) -> FinalResponse.
FinalGetter = Callable[[str, dict[str, str], float], FinalResponse]


def httpx_final_getter(client: Any | None = None) -> FinalGetter:
    """Like `httpx_getter`, redirects followed, but also returns the URL the last redirect
    ended on, so the eval can tell a story moved to the home page or another host
    (pipeline/eval/pages.py). The production getter is unchanged."""
    import httpx2

    owned = client or httpx2.Client(follow_redirects=True)

    def get(url: str, headers: dict[str, str], timeout: float) -> FinalResponse:
        r = owned.get(url, headers=headers, timeout=httpx2.Timeout(timeout))
        return FinalResponse(r.status_code, str(r.url), r.content)

    return get


def _retryable_status(status: int) -> bool:
    return status == 429 or status >= 500


def download(
    url: str,
    get: Getter,
    *,
    timeout: float = FEED_TIMEOUT_S,
    retries: int = FEED_RETRIES,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    """The feed's bytes. A timeout, connection error, 429 or 5xx is retried `retries` times;
    any other non-2xx fails at once. Raises FeedFetchError naming the last failure."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9"}
    last = ""
    for attempt in range(retries + 1):
        if attempt:
            sleep(RETRY_BACKOFF_S * attempt)
        try:
            r = get(url, headers, timeout)
        except Exception as e:  # any transport failure (timeout, connection error) is a failed attempt
            last = f"{type(e).__name__}: {e}"
            continue
        if 200 <= r.status < 300:
            if len(r.content) > MAX_FEED_BYTES:
                raise FeedFetchError(f"feed larger than {MAX_FEED_BYTES} bytes")
            return r.content
        last = f"HTTP {r.status}"
        if not _retryable_status(r.status):
            break
    raise FeedFetchError(f"{last} after {attempt + 1} attempt(s)")


def download_feeds(
    feeds: Iterable[Feed],
    feeds_dir: Path,
    get: Getter,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    """Write each feed to `<feeds_dir>/<source id>.xml`. A feed that fails leaves no file
    (a stale one is removed), so the parse step counts it as failed. Returns the failures."""
    feeds_dir.mkdir(parents=True, exist_ok=True)
    failed: dict[str, str] = {}
    for feed in feeds:
        path = feeds_dir / f"{feed.id}.xml"
        try:
            body = download(feed.url, get, sleep=sleep)
        except FeedFetchError as e:
            path.unlink(missing_ok=True)
            failed[feed.id] = str(e)
            continue
        tmp = path.with_suffix(".xml.tmp")
        tmp.write_bytes(body)
        tmp.replace(path)
    return failed


# --- parse -----------------------------------------------------------------------------------


class FeedParseError(ValueError):
    """A feed file that isn't RSS 2.0 or Atom."""


ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class RawItem:
    url: str
    title: str
    description: str
    published: datetime | None


def _text(el: ET.Element | None) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def parse_date(value: str) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom); a time with no zone is taken as UTC. None if unreadable."""
    value = value.strip()
    if not value:
        return None
    parsed: datetime | None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_feed(data: bytes) -> list[RawItem]:
    """Items in feed order. Raises FeedParseError when it isn't RSS 2.0 or Atom.
    ElementTree never fetches external entities or DTDs."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise FeedParseError(f"not XML: {e}") from e
    items: list[RawItem] = []
    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("RSS without a channel")
        for it in channel.findall("item"):
            link = _text(it.find("link"))
            guid = it.find("guid")
            if not link and guid is not None and guid.get("isPermaLink", "true").lower() == "true":
                link = _text(guid)
            items.append(RawItem(link, _text(it.find("title")), _text(it.find("description")),
                                 parse_date(_text(it.find("pubDate")))))
    elif root.tag == f"{ATOM}feed":
        for entry in root.findall(f"{ATOM}entry"):
            link = ""
            for el in entry.findall(f"{ATOM}link"):
                if el.get("rel", "alternate") == "alternate" and el.get("href"):
                    link = el.get("href", "")
                    break
            body = _text(entry.find(f"{ATOM}summary")) or _text(entry.find(f"{ATOM}content"))
            when = _text(entry.find(f"{ATOM}published")) or _text(entry.find(f"{ATOM}updated"))
            items.append(RawItem(link, _text(entry.find(f"{ATOM}title")), body, parse_date(when)))
    else:
        raise FeedParseError(f"not RSS 2.0 or Atom: root element {root.tag!r}")
    return items


# --- the stage -------------------------------------------------------------------------------


@dataclass(frozen=True)
class LogRow:
    id: str
    kept: bool
    decision: str  # in_window or out_of_window
    reason: str

    def as_json(self) -> dict[str, object]:
        return {"stage": "fetch", "id": self.id, "topic": None, "score": None,
                "kept": self.kept, "decision": self.decision, "reason": self.reason}


@dataclass(frozen=True)
class FetchResult:
    output: FetchOutput
    rows: list[LogRow]
    failed: dict[str, str]  # source id -> why


def collect(feeds: list[Feed], feeds_dir: Path, window: tuple[datetime, datetime]) -> FetchResult:
    """Parse every feed file and keep the items in the window, by source order then feed order.
    An item whose canonical URL was already seen is dropped (the cluster reply names each URL once)."""
    items: list[FeedItem] = []
    rows: list[LogRow] = []
    failed: dict[str, str] = {}
    seen: set[str] = set()
    for feed in feeds:
        path = feeds_dir / f"{feed.id}.xml"
        if not path.is_file():
            failed[feed.id] = "no feed file"
            continue
        try:
            raw = parse_feed(path.read_bytes())
        except FeedParseError as e:
            failed[feed.id] = str(e)
            continue
        for item in raw:
            if not item.url.lower().startswith(("http:", "https:")):
                log.info("fetch: %s: item without an http(s) link skipped", feed.id)
                continue
            canon = canonical_url(item.url)
            if canon in seen:
                log.info("fetch: %s: duplicate of an item already kept: %s", feed.id, canon)
                continue
            sid = story_id(item.url)
            if item.published is None:
                rows.append(LogRow(sid, False, "out_of_window", f"{feed.id}: no readable publish date"))
                continue
            if not in_window(item.published, window):
                rows.append(LogRow(sid, False, "out_of_window",
                                   f"{feed.id}: published {item.published.astimezone(IST).isoformat()}"))
                continue
            seen.add(canon)
            items.append(FeedItem(source=feed.name, url=item.url, title=item.title,
                                  description=item.description, published_at=item.published))
            rows.append(LogRow(sid, True, "in_window", f"{feed.id}: published "
                               f"{item.published.astimezone(IST).isoformat()}"))
    return FetchResult(FetchOutput(items=items), rows, failed)


def update_health(path: Path, feeds: list[Feed], failed: Iterable[str]) -> dict[str, int]:
    """Consecutive failure counts: +1 for a failed feed, 0 for one that worked. Counts for ids
    no longer in the feed list are kept as they were. Written atomically."""
    counts: dict[str, int] = {}
    if path.exists():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict) or not all(isinstance(v, int) for v in loaded.values()):
            raise ValueError(f"{path}: expected {{\"<source id>\": <count>}}")
        counts = {str(k): int(v) for k, v in loaded.items()}
    bad = set(failed)
    for feed in feeds:
        counts[feed.id] = counts.get(feed.id, 0) + 1 if feed.id in bad else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return counts


def append_log(out_dir: Path, rows: Iterable[LogRow]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row.as_json()) + "\n")


def run(ctx: RunContext, get: Getter | None = None, sleep: Callable[[float], None] = time.sleep) -> FetchOutput:
    """The fetch stage. Offline (`replies_dir` set) it only reads `feeds_dir`; online it downloads
    first, through `get` (default: `httpx_getter()`)."""
    feeds = load_sources(ctx.sources_file)
    window = fetch_window(ctx.edition_date)
    download_failures: dict[str, str] = {}
    if ctx.replies_dir is None:
        download_failures = download_feeds(feeds, ctx.feeds_dir, get or httpx_getter(), sleep=sleep)
    result = collect(feeds, ctx.feeds_dir, window)
    failed = {**result.failed, **download_failures}
    for sid in sorted(failed):
        log.warning("fetch: feed %s skipped: %s", sid, failed[sid])
    append_log(ctx.out_dir, result.rows)
    if ctx.health_file is not None:
        update_health(ctx.health_file, feeds, failed)
    log.info("fetch: %d items in window from %d of %d feeds", len(result.output.items),
             len(feeds) - len(failed), len(feeds))
    return result.output
