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
  don't count. A story past the cap uses its RSS text with no request.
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

from pipeline.fetch import Getter
from pipeline.models import ClusterOutput, FullTextOutput, RunContext, SelectOutput, ThinOutput

PAGE_TIMEOUT_S = 10.0
MAX_PAGES = 20
THIN_WORDS = 40
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_ROBOTS_BYTES = 512 * 1024


def extract_text(html: str) -> str:
    """The article's readable text: the text of `<p>` elements (only those inside `<article>`
    when the page has one), outside script, style and page furniture, paragraphs joined by a
    blank line, entities decoded."""
    raise NotImplementedError


def paywalled(html: str) -> bool:
    """True when the page marks itself not free (schema.org `"isAccessibleForFree": false`)."""
    raise NotImplementedError


def word_count(text: str) -> int:
    return len(text.split())


def run(ctx: RunContext, selected: SelectOutput, clusters: ClusterOutput, get: Getter | None = None) -> FullTextOutput:
    """Full text for each selected story (see the module docstring)."""
    raise NotImplementedError


def thin(ctx: RunContext, selected: SelectOutput, bodies: FullTextOutput) -> ThinOutput:
    """Skip stories under 40 words of source text (see the module docstring)."""
    raise NotImplementedError
