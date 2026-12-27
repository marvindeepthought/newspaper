"""Stages 5 and 6, full text and thin check (issue P5; PRD section 5.1 step 5 and 5.2 "Thin
sources"; TDD section 6 stages 5 and 6, section 9 "Fetching misbehaves", section 10).

How it works (this is the contract the tests are written from):

- **Inputs.** `run(ctx, selected, clusters, get=None)`. Only selected stories are fetched. Each
  story's RSS text per source is the `description` of the cluster item whose URL is that
  `Selected.sources` entry's URL.
- **One page per story.** The page is the story's first source (`sources[0].url`, the earliest
  item, whose URL gives the story id). Other sources in the cluster use their RSS text.
- **Online** (`ctx.replies_dir` is None, production only). `get` is a `pipeline.fetch.Getter`
  (`(url, headers, timeout) -> Response`), defaulting to `pipeline.fetch.httpx_getter()`.
  Before the first page on a host, `<scheme>://<host>/robots.txt` is requested once for the run
  (same user agent, `PAGE_TIMEOUT_S`, no retry): 2xx is parsed with `urllib.robotparser`;
  401 or 403 disallows the whole host; any other 4xx allows it; 5xx, a transport error or a
  file over `MAX_ROBOTS_BYTES` disallows it. A page robots.txt disallows for `USER_AGENT` gets
  **no request** and uses its RSS text. An allowed page is requested **once** (no retry) with
  `PAGE_TIMEOUT_S` (10 s); a transport error (timeout, connection error), a non-2xx status or a
  body over `MAX_PAGE_BYTES` uses the RSS text.
- **Offline** (`ctx.replies_dir` set): `get` is never called. The page is
  `<ctx.pages_dir>/<story id>.html`; no file (or no `pages_dir`) is a failed fetch.
- **Page or RSS.** A page's text is `extract_text(html)`. It is used only when the page is not
  marked paywalled (`paywalled(html)`: schema.org `"isAccessibleForFree": false`) and its text
  has more words than that source's RSS text; otherwise the RSS text is used (a paywall
  teaser, or an extraction miss).
- **Cap.** At most `MAX_PAGES` (20) page attempts a run, online or offline; robots.txt requests
  don't count. A story past the cap uses its RSS text with no request. 🆕 O7: reserves tried by
  promotion (pipeline/promote.py) have their own `Pages` and so their own cap of 20, so a run
  attempts at most 40 pages (approved on the owner's card, 27 Dec; Locked line in docs/decisions.md).
- **Output.** `FullTextOutput`, one `Body` per selected story in selected order: `sources` one
  `SourceText` per `Selected.sources` entry in the same order; `text` their texts joined by a
  blank line; `from_rss` true when every source is RSS text.
- **Where the text goes.** Never under `ctx.out_dir` (the run folder is committed to the public
  `data` branch), never in `log.jsonl`, never in a log message. The runner writes the output to
  `<ctx.artifacts_dir>/full_text.json` (the run's artifact folder, `artifacts/<date>/v<version>/`
  under the working directory; `/artifacts/` is git-ignored and the data branch is checked out
  at `./data/`, so the data-branch writer never sees it) and reuses it on a restart.

- **Thin check.** `thin(ctx, selected, bodies)`: a story whose `Body.text` has fewer than
  `THIN_WORDS` (40) words (whitespace-separated) is thin, as is a selected story with no body.
  Each thin story gets one `log.jsonl` line `{"stage": "thin_check", "id": <story id>, "topic",
  "score", "kept": false, "decision": "thin_source", "reason": "<n> words of source text, under
  40"}`. `ThinOutput.kept` and `.thin` list story ids in selected order.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from pipeline import fetch
from pipeline.fetch import Getter
from pipeline.models import (
    Body,
    ClusterOutput,
    FeedItem,
    FullTextOutput,
    RunContext,
    Selected,
    SelectOutput,
    SourceText,
    ThinOutput,
)

log = logging.getLogger("pipeline.fulltext")

PAGE_TIMEOUT_S = 10.0
MAX_PAGES = 20
THIN_WORDS = 40
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_ROBOTS_BYTES = 512 * 1024

PAGE_HEADERS = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html, application/xhtml+xml;q=0.9"}
ROBOTS_HEADERS = {"User-Agent": fetch.USER_AGENT, "Accept": "text/plain"}


# --- extraction -------------------------------------------------------------------------------

# Elements whose text is never article text, even inside a <p>.
SKIP = {"script", "style", "noscript", "template", "nav", "header", "footer", "aside", "form", "figcaption", "svg"}
# Void elements never close, so they must not count as open skip elements.
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Paragraphs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.article = 0
        self.in_p = 0
        self.current: list[str] = []
        self.all: list[str] = []
        self.in_article: list[str] = []
        self.p_in_article = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in VOID:
            return
        if tag in SKIP:
            self.skip += 1
        elif tag == "article":
            self.article += 1
        elif tag == "p":
            if self.in_p:  # an unclosed <p> ends at the next one, as in HTML
                self._close()
            self.in_p = 1
            self.p_in_article = self.article > 0
            self.current = []

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP and self.skip:
            self.skip -= 1
        elif tag == "article" and self.article:
            self.article -= 1
        elif tag == "p" and self.in_p:
            self._close()

    def handle_data(self, data: str) -> None:
        if self.in_p and not self.skip:
            self.current.append(data)

    def _close(self) -> None:
        text = " ".join("".join(self.current).split())
        self.in_p = 0
        self.current = []
        if text:
            self.all.append(text)
            if self.p_in_article:
                self.in_article.append(text)

    def close(self) -> None:
        super().close()
        if self.in_p:
            self._close()


def extract_text(html: str) -> str:
    """The article's readable text: the text of `<p>` elements (only those inside `<article>`
    when the page has one), outside script, style and page furniture, paragraphs joined by a
    blank line, entities decoded."""
    parser = _Paragraphs()
    parser.feed(html)
    parser.close()
    return "\n\n".join(parser.in_article or parser.all)


NOT_FREE = re.compile(r'"isAccessibleForFree"\s*:\s*(?:false|"false")', re.IGNORECASE)


def paywalled(html: str) -> bool:
    """True when the page marks itself not free (schema.org `"isAccessibleForFree": false`)."""
    return NOT_FREE.search(html) is not None


def word_count(text: str) -> int:
    return len(text.split())


def _decode(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


# --- robots.txt -------------------------------------------------------------------------------


class Robots:
    """robots.txt per host, fetched once a run with no retry (see the module docstring)."""

    def __init__(self, get: Getter) -> None:
        self.get = get
        self.hosts: dict[str, RobotFileParser | bool] = {}

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme.lower()}://{parts.netloc.lower()}"
        if host not in self.hosts:
            self.hosts[host] = self._load(host)
        rules = self.hosts[host]
        if isinstance(rules, bool):
            return rules
        return rules.can_fetch(fetch.USER_AGENT, url)

    def _load(self, host: str) -> RobotFileParser | bool:
        url = f"{host}/robots.txt"
        try:
            r = self.get(url, ROBOTS_HEADERS, PAGE_TIMEOUT_S)
        except Exception as e:  # timeout, connection error: treat the host as disallowed
            log.info("full_text: robots.txt for %s failed (%s); host disallowed", host, type(e).__name__)
            return False
        if 200 <= r.status < 300:
            if len(r.content) > MAX_ROBOTS_BYTES:
                log.info("full_text: robots.txt for %s is over %d bytes; host disallowed", host, MAX_ROBOTS_BYTES)
                return False
            rules = RobotFileParser(url)
            rules.parse(_decode(r.content).splitlines())
            return rules
        if r.status in (401, 403):
            log.info("full_text: robots.txt for %s is HTTP %d; host disallowed", host, r.status)
            return False
        if 400 <= r.status < 500:
            return True  # no robots.txt: everything is allowed
        log.info("full_text: robots.txt for %s is HTTP %d; host disallowed", host, r.status)
        return False


# --- full text --------------------------------------------------------------------------------


def _rss_texts(story: Selected, items: Iterable[FeedItem]) -> list[str]:
    """Each source's RSS text: the description of the item at that source's URL (else the
    source's first item, else empty)."""
    items = list(items)
    by_url = {i.url: i for i in items}
    out = []
    for src in story.sources:
        item = by_url.get(src.url) or next((i for i in items if i.source == src.name), None)
        out.append(item.description if item else "")
    return out


class Pages:
    """The page attempts of one run: at most MAX_PAGES, robots.txt checked online. 🆕 O7: promotion
    makes its own `Pages` for the reserves with `cap=promote.MAX_RESERVE_PAGES`, so they have their
    own cap (README). `cap` defaults to MAX_PAGES."""

    def __init__(self, ctx: RunContext, get: Getter | None, cap: int | None = None) -> None:
        self.ctx = ctx
        self.cap = MAX_PAGES if cap is None else cap
        self.offline = ctx.replies_dir is not None
        self._get = get
        self._robots: Robots | None = None
        self.attempts = 0

    def getter(self) -> Getter:
        if self._get is None:
            self._get = fetch.httpx_getter()
        return self._get

    def html(self, story: Selected) -> tuple[str | None, str]:
        """The page's HTML, or None and why not. Never logs page text."""
        url = story.sources[0].url
        if self.offline:
            if self.ctx.pages_dir is None:
                return None, "no --pages"
            path = self.ctx.pages_dir / f"{story.story_id}.html"
            if not path.exists():
                return None, "no page file"
            if not self._take():
                return None, f"page cap of {self.cap} reached"
            return _decode(path.read_bytes()), "page file"
        if self._robots is None:
            self._robots = Robots(self.getter())
        if not self._robots.allowed(url):
            return None, "robots.txt disallows"
        if not self._take():
            return None, f"page cap of {self.cap} reached"
        try:
            r = self.getter()(url, PAGE_HEADERS, PAGE_TIMEOUT_S)
        except Exception as e:  # timeout or connection error: no retry
            return None, f"request failed ({type(e).__name__})"
        if not 200 <= r.status < 300:
            return None, f"HTTP {r.status}" + (" (paywall)" if r.status in (401, 402, 403) else "")
        if len(r.content) > MAX_PAGE_BYTES:
            return None, f"page over {MAX_PAGE_BYTES} bytes"
        return _decode(r.content), "fetched"

    def _take(self) -> bool:
        if self.attempts >= self.cap:
            return False
        self.attempts += 1
        return True


def _body(story: Selected, rss: list[str], page_text: str | None) -> Body:
    parts = []
    for n, (src, text) in enumerate(zip(story.sources, rss, strict=True)):
        if n == 0 and page_text is not None:
            parts.append(SourceText(name=src.name, url=src.url, text=page_text, from_rss=False))
        else:
            parts.append(SourceText(name=src.name, url=src.url, text=text, from_rss=True))
    return Body(story_id=story.story_id, text="\n\n".join(p.text for p in parts if p.text),
                from_rss=all(p.from_rss for p in parts), sources=parts)


def run(ctx: RunContext, selected: SelectOutput, clusters: ClusterOutput, get: Getter | None = None,
        *, pages: Pages | None = None) -> FullTextOutput:
    """Full text for each selected story (see the module docstring). 🆕 O7: `pages` shares one page
    budget across calls (promotion's reserve cap); by default each call has its own."""
    by_id = {c.id: c for c in clusters.clusters}
    pages = pages if pages is not None else Pages(ctx, get)
    bodies = []
    fetched = 0
    for story in selected.stories:
        cluster = by_id.get(story.cluster_id)
        rss = _rss_texts(story, cluster.items if cluster else [])
        html, how = pages.html(story)
        page_text: str | None = None
        if html is not None:
            text = extract_text(html)
            if paywalled(html):
                how = "marked not free (paywall)"
            elif word_count(text) <= word_count(rss[0]):
                how = f"page text ({word_count(text)} words) no longer than the RSS text ({word_count(rss[0])})"
            else:
                page_text = text
        if page_text is None:
            log.info("full_text: %s uses RSS text: %s", story.story_id, how)
        else:
            fetched += 1
        bodies.append(_body(story, rss, page_text))
    log.info("full_text: %d of %d stories have full text (%d page attempts)",
             fetched, len(selected.stories), pages.attempts)
    return FullTextOutput(bodies=bodies)


# --- thin check -------------------------------------------------------------------------------


def thin(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput) -> ThinOutput:
    """Skip stories under 40 words of source text (see the module docstring)."""
    by_id = {b.story_id: b for b in bodies.bodies}
    kept: list[str] = []
    dropped: list[str] = []
    rows = []
    for story in selected.stories:
        body = by_id.get(story.story_id)
        n = word_count(body.text) if body else 0
        if n >= THIN_WORDS:
            kept.append(story.story_id)
            continue
        dropped.append(story.story_id)
        how = "RSS text only" if body is None or body.from_rss else "with full text"
        rows.append({"stage": "thin_check", "id": story.story_id, "topic": story.topic, "score": story.score,
                     "kept": False, "decision": "thin_source",
                     "reason": f"{n} words of source text, under {THIN_WORDS} ({how})"})
    if rows:
        ctx.out_dir.mkdir(parents=True, exist_ok=True)
        with (ctx.out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    log.info("thin_check: %d kept, %d thin (under %d words)", len(kept), len(dropped), THIN_WORDS)
    return ThinOutput(kept=kept, thin=dropped)
