"""Story text for the scoring eval: one short blurb per label, fetched at run time (issue E1a).

Unit tests: pipeline/tests/test_eval_pages.py (and the C2 tests in test_eval_scoring.py).

Why
---
The score stage sees, per cluster item, the source name, the title and the first
`pipeline.score.DESCRIPTION_CHARS` (200) characters of the RSS description. A label row in
`config/testset/labels.jsonl` holds only the title and the link: blurbs and article text are never
committed (the repo is public; config/testset/README.md). So the eval fetches each label's page
once per eval run and takes a blurb from it, standing in for the RSS description.

Blurb (`extract_blurb`)
-----------------------
From the page's HTML, the first non-empty of, in order: `<meta property="og:description">`,
`<meta name="description">`, `<meta name="twitter:description">` (attribute names and values
matched case-insensitively, entities unescaped, whitespace collapsed); else the first
`DESCRIPTION_CHARS` characters of `pipeline.fulltext.extract_text(html)`. Truncated to
`DESCRIPTION_CHARS`. Empty → the label is missing with reason `no_text`.

Fetching (online; `get` given or `pipeline.fetch.httpx_final_getter()` built lazily)
-----------------------------------------------------------------------------------
For each label, in id order, before any model call:

1. **Host.** The URL's host (lower-cased, port dropped) must be in
   `pipeline.assemble.allowed_hosts(load_sources(sources))`: a feed's own host or one it lists
   under `hosts` (Locked 10 Dec). Otherwise no request is made: reason `host_not_allowed`
   (new hosts are the owner's, G7).
2. **robots.txt**, once per host per eval run, with `pipeline.fulltext.Robots` (the same rules as
   full text). Disallowed → no page request: reason `robots`.
3. **One GET**, no retry, `pipeline.fulltext.PAGE_HEADERS`, timeout `PAGE_TIMEOUT_S` (10 s),
   redirects followed. Transport error → `network`; 404 or 410 → `gone`; 401, 402 or 403 →
   `forbidden`; any other non-2xx → `http_<status>`; a body over `MAX_PAGE_BYTES` → `too_large`.
   A redirect that ends on another host, or on a path of `/` (a removed story sent to the home
   page), is `redirected`: this needs the final URL, so the eval's getter is `PageGetter`, which
   returns it (live: `pipeline.fetch.httpx_final_getter`, beside `pipeline.fetch.httpx_getter`;
   the production getter is unchanged).
4. At most `MAX_PAGES` page requests per eval run; a label past it is `page_cap`.

A label with any reason above is **missing**: it is excluded from every metric, listed in the
result by id and reason (never its title or URL), and counted (`counts.missing`). A page that is
paywalled is not missing: its meta description is still a blurb.

Offline (`pages_dir` given; tests and recorded runs)
----------------------------------------------------
No request of any kind. The page is `<pages_dir>/<label id>.html`; no file → missing, reason
`no_page_file`. The host check still applies.

Cache: only in the run's artifact folder
----------------------------------------
Each outcome is written to `<artifacts>/pages.jsonl`, one `{"id", "status", "reason", "blurb"}`
per line (`blurb` null when missing), appended as each label is done. A rerun of the same eval
(same `--artifacts`) reuses it and requests nothing for a label already there, so the three reps
and any resume see the same blurb. The raw HTML is never written anywhere. `<artifacts>` must be
outside anything committed or uploaded: the CLI refuses (exit 3, before any request) an
artifacts folder that is inside `--out` or `--results`, or that is inside the working directory
but not under its git-ignored `artifacts/` folder (`.gitignore`, `/artifacts/`). A folder outside
the working directory (a test's tmp folder) is allowed. dev-run.yml never uploads `artifacts/`.
Blurbs never go into `--out`, the result file, a log line or a log message.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pipeline import fetch, fulltext
from pipeline.eval.split import LabelRow
from pipeline.score import DESCRIPTION_CHARS

log = logging.getLogger("pipeline.eval.pages")

MAX_PAGES = 200
"""Page requests per eval run; above the 122 labels so a full-set run never hits it."""

CACHE_FILE = "pages.jsonl"

MAX_PAGE_BYTES = fulltext.MAX_PAGE_BYTES
"""A page body over this is `too_large` (the full-text stage's cap, 5 MiB)."""

PAGE_TIMEOUT_S = fulltext.PAGE_TIMEOUT_S

MissingReason = Literal[
    "host_not_allowed", "robots", "network", "gone", "forbidden", "too_large", "redirected",
    "page_cap", "no_text", "no_page_file",
]
"""Plus `http_<status>` for any other non-2xx status (a str)."""


@dataclass(frozen=True)
class PageResponse:
    """What `PageGetter` returns: the final status, the final URL after redirects, the body."""

    status: int
    final_url: str
    content: bytes


PageGetter = Callable[[str, dict[str, str], float], PageResponse]
"""(url, headers, timeout seconds) -> PageResponse; raises on a transport failure."""


@dataclass(frozen=True)
class Blurb:
    """One label's outcome. `text` is set only when `ok`; `reason` only when not."""

    label_id: str
    ok: bool
    text: str | None
    reason: str | None


# --- blurb ----------------------------------------------------------------------------------------

# (attribute, value) pairs that name a description, in preference order.
_META = (("property", "og:description"), ("name", "description"), ("name", "twitter:description"))


class _Meta(HTMLParser):
    """Collects the first non-empty content of each description meta tag."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: dict[tuple[str, str], str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        values = {name.lower(): (value or "") for name, value in attrs}
        content = " ".join(values.get("content", "").split())
        if not content:
            return
        for attr, wanted in _META:
            if values.get(attr, "").strip().lower() == wanted:
                self.found.setdefault((attr, wanted), content)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def meta_description(html: str) -> str:
    """The first non-empty description meta content of one page, read as `extract_blurb` reads it,
    but whole (no `DESCRIPTION_CHARS` cut) and with no fallback to the page text; empty if none.
    E1b and E3 use it as a paywalled page's source (pipeline/README.md, E1b "Inputs"). Pure."""
    parser = _Meta()
    parser.feed(html)
    parser.close()
    for key in _META:
        if key in parser.found:
            return parser.found[key]
    return ""


def extract_blurb(html: str) -> str:
    """The blurb of one page, by "Blurb" in the module docstring; empty if none. Pure."""
    meta = meta_description(html)
    if meta:
        return meta[:DESCRIPTION_CHARS]
    text = fulltext.extract_text(html)
    return text[:DESCRIPTION_CHARS] if text.strip() else ""


# --- fetching ---------------------------------------------------------------------------------------


def _host(url: str) -> str | None:
    try:
        return urlsplit(url.strip()).hostname or None
    except ValueError:
        return None


def _live_getter() -> PageGetter:
    """The live getter, built only when a page must be requested (never in tests)."""
    final = fetch.httpx_final_getter()

    def get(url: str, headers: dict[str, str], timeout: float) -> PageResponse:
        r = final(url, headers, timeout)
        return PageResponse(r.status, r.final_url, r.content)

    return get


def _status_reason(status: int) -> str | None:
    if 200 <= status < 300:
        return None
    if status in (404, 410):
        return "gone"
    if status in (401, 402, 403):
        return "forbidden"
    return f"http_{status}"


def _redirected(url: str, final_url: str) -> bool:
    if final_url == url:
        return False
    try:
        parts = urlsplit(final_url)
    except ValueError:
        return True
    return (parts.hostname or "") != (_host(url) or "") or parts.path in ("", "/")


def _from_html(label_id: str, html: str) -> Blurb:
    text = extract_blurb(html)
    if not text:
        return Blurb(label_id=label_id, ok=False, text=None, reason="no_text")
    return Blurb(label_id=label_id, ok=True, text=text, reason=None)


def _gone(label_id: str, reason: str) -> Blurb:
    return Blurb(label_id=label_id, ok=False, text=None, reason=reason)


def _read_cache(path: Path) -> dict[str, Blurb]:
    """The cached outcomes, first per id. A line that isn't a cache line raises ValueError."""
    cached: dict[str, Blurb] = {}
    if not path.exists():
        return cached
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            label_id, status, reason, blurb = obj["id"], obj["status"], obj["reason"], obj["blurb"]
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ValueError(f"{path} line {number}: not a cache line ({type(e).__name__})") from None
        if status == "ok" and isinstance(blurb, str) and blurb:
            cached.setdefault(label_id, Blurb(label_id=label_id, ok=True, text=blurb, reason=None))
        elif status == "missing" and isinstance(reason, str) and reason:
            cached.setdefault(label_id, _gone(label_id, reason))
        else:
            raise ValueError(f"{path} line {number}: not a cache line")
    return cached


def _cache_line(b: Blurb) -> str:
    return json.dumps({"id": b.label_id, "status": "ok" if b.ok else "missing", "reason": b.reason,
                       "blurb": b.text}, ensure_ascii=False)


class _Online:
    """Host-checked, robots-checked, capped page requests for one eval run."""

    def __init__(self, get: PageGetter | None) -> None:
        self._get = get
        self._robots: fulltext.Robots | None = None
        self.requests = 0

    def getter(self) -> PageGetter:
        if self._get is None:
            self._get = _live_getter()
        return self._get

    def robots(self) -> fulltext.Robots:
        if self._robots is None:
            get = self.getter()

            def plain(url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
                r = get(url, headers, timeout)
                return fetch.Response(r.status, r.content)

            self._robots = fulltext.Robots(plain)
        return self._robots

    def page(self, row: LabelRow) -> tuple[str | None, str | None]:
        """`(html, None)` for a page fetched by "Fetching" steps 2 to 4, else `(None, reason)`.
        The host check (step 1) is the caller's. Shared with the summary eval (faithfulness.py)."""
        if not self.robots().allowed(row.url):
            return None, "robots"
        if self.requests >= MAX_PAGES:
            return None, "page_cap"
        self.requests += 1
        try:
            r = self.getter()(row.url, dict(fulltext.PAGE_HEADERS), PAGE_TIMEOUT_S)
        except Exception as e:  # any transport failure; one GET, no retry
            log.info("eval pages: %s: %s", row.id, type(e).__name__)
            return None, "network"
        reason = _status_reason(r.status)
        if reason is None and _redirected(row.url, r.final_url):
            reason = "redirected"
        if reason is None and len(r.content) > MAX_PAGE_BYTES:
            reason = "too_large"
        if reason is not None:
            return None, reason
        return r.content.decode("utf-8", errors="replace"), None

    def blurb(self, row: LabelRow) -> Blurb:
        html, reason = self.page(row)
        if html is None:
            return _gone(row.id, reason or "network")
        return _from_html(row.id, html)


def fetch_blurbs(
    rows: Sequence[LabelRow],
    allowed_hosts: frozenset[str],
    artifacts_dir: Path,
    *,
    pages_dir: Path | None = None,
    get: PageGetter | None = None,
) -> dict[str, Blurb]:
    """One `Blurb` per row, keyed by label id: from the cache, else offline (`pages_dir`), else
    online (`get`). Appends new outcomes to `<artifacts_dir>/pages.jsonl`. Never logs page text."""
    cache = artifacts_dir / CACHE_FILE
    cached = _read_cache(cache)
    online = _Online(get)
    out: dict[str, Blurb] = {}
    for row in sorted(rows, key=lambda r: r.id):
        if row.id in out:
            continue
        if row.id in cached:
            out[row.id] = cached[row.id]
            continue
        if _host(row.url) not in allowed_hosts:
            b = _gone(row.id, "host_not_allowed")
        elif pages_dir is not None:
            page = pages_dir / f"{row.id}.html"
            b = _from_html(row.id, page.read_text(encoding="utf-8", errors="replace")) if page.is_file() \
                else _gone(row.id, "no_page_file")
        else:
            b = online.blurb(row)
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        with cache.open("a", encoding="utf-8") as f:
            f.write(_cache_line(b) + "\n")
        out[row.id] = b
    gone = missing(out.values())
    log.info("eval pages: %d of %d labels have a blurb (%d from the cache, %d page requests), %d missing",
             len(out) - len(gone), len(out), sum(1 for i in out if i in cached), online.requests, len(gone))
    return out


def missing(blurbs: Iterable[Blurb]) -> list[tuple[str, str]]:
    """`(label id, reason)` for every blurb that isn't ok, sorted by id."""
    return sorted((b.label_id, b.reason or "unknown") for b in blurbs if not b.ok)
