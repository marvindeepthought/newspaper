"""Story text for the scoring eval: one short blurb per label, fetched at run time (issue E1a).

Step-0 contract: every body raises NotImplementedError until E1a's step 3.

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

Fetching (online; `get` given or `pipeline.fetch.httpx_getter()` built lazily)
-----------------------------------------------------------------------------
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
   returns it (step 3 adds it beside `pipeline.fetch.httpx_getter`; the production getter is
   unchanged).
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

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pipeline.eval.split import LabelRow

MAX_PAGES = 200
"""Page requests per eval run; above the 122 labels so a full-set run never hits it."""

CACHE_FILE = "pages.jsonl"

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


def extract_blurb(html: str) -> str:
    """The blurb of one page, by "Blurb" in the module docstring; empty if none. Pure."""
    raise NotImplementedError("E1a step 3")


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
    raise NotImplementedError("E1a step 3")


def missing(blurbs: Iterable[Blurb]) -> list[tuple[str, str]]:
    """`(label id, reason)` for every blurb that isn't ok, sorted by id."""
    raise NotImplementedError("E1a step 3")
