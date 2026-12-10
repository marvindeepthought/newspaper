"""Stage 2, cluster: group items about the same event (issue P2; TDD section 6 stage 2, 7, 10).

- One model call (prompt `pipeline/prompts/cluster_v1.md`, Haiku, effort low, structured output
  against `pipeline/schemas/cluster_reply.schema.json`) over every fetched item: its source
  name, url, title and the first 200 characters of its description, each item in its own
  `<source name="...">` block.
- Split only when that request would pass the meter's 80K-token request cap: items are split, in
  order, into the fewest calls under the cap (`cluster-0`, `cluster-1`, ...), and a code pass with
  `rapidfuzz` then merges clusters from different calls whose headlines match, so one event
  can't become two stories.
- A call that fails (an API error after the SDK's retries, a refusal, a `max_tokens` stop, or a
  reply that isn't valid JSON for the schema, or that names fewer than half its items) falls back
  to headline-similarity clustering in code for that call's items, and is logged. Meter errors
  (cost cap, refused request, bad cost file) and a missing recorded reply are not model failures:
  they stop the run.
- A reply that names an unknown url (ignored), a url twice (first kept) or misses some items
  (each becomes its own cluster) is repaired and logged.

A cluster's id is the story id of its earliest item (pipeline/README.md); its items are ordered
earliest first. Clusters are ordered by their first item in fetch order.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from html import unescape

import jsonschema
from rapidfuzz import fuzz, utils

from pipeline import llm
from pipeline.ids import canonical_url, story_id
from pipeline.meter import Meter, MeterError
from pipeline.models import Cluster, ClusterOutput, FeedItem, FetchOutput, RunContext

log = logging.getLogger("pipeline.cluster")

PROMPT_VERSION = "cluster_v1"
MAX_TOKENS = 16_000  # output, thinking included; TDD section 7 guesses ~6K a run
EFFORT = "low"
DESCRIPTION_CHARS = 200
# Headline similarity (rapidfuzz token_sort_ratio, 0 to 100, after lower-casing and stripping
# punctuation) at or above which two items are the same event in the fallback and the merge.
SAME_EVENT_SCORE = 85.0
MIN_NAMED_SHARE = 0.5  # a reply naming fewer than this share of its items counts as failed


class ClusterReplyError(Exception):
    """A cluster reply that can't be used for its call."""


# --- request ------------------------------------------------------------------------------------


def item_block(item: FeedItem) -> str:
    text = f"url: {item.url}\ntitle: {item.title}\ndescription: {item.description[:DESCRIPTION_CHARS]}"
    return llm.source_block(item.source, text)


def build_request(items: Sequence[FeedItem], prompt: llm.Prompt, schema: Mapping[str, object]) -> dict[str, object]:
    body = "\n\n".join(item_block(item) for item in items)
    return {
        "model": llm.MODEL,
        "max_tokens": MAX_TOKENS,
        "system": prompt.text,
        "messages": [{
            "role": "user",
            "content": [{"type": "text", "text": f"Group these {len(items)} items by event.\n\n{body}"}],
        }],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": dict(schema)}},
    }


def split(items: Sequence[FeedItem], fits: Callable[[Sequence[FeedItem]], bool]) -> list[list[FeedItem]]:
    """Items, in order, in the fewest consecutive chunks that each `fits` (greedy, with a binary
    search for each chunk's end; `fits` must be monotonic). An item too big to fit even alone
    gets a chunk of its own, which `run` clusters without a model call."""
    chunks: list[list[FeedItem]] = []
    start = 0
    while start < len(items):
        if fits(items[start:]):
            chunks.append(list(items[start:]))
            break
        lo, hi = start + 1, len(items) - 1  # the largest end in [lo, hi] that fits
        best = start
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(items[start:mid]):
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        end = max(best, start + 1)
        chunks.append(list(items[start:end]))
        start = end
    return chunks


# --- reply ----------------------------------------------------------------------------------------


def parse_reply(reply: Mapping[str, object], items: Sequence[FeedItem], schema: Mapping[str, object],
                name: str) -> list[list[FeedItem]]:
    """The reply's groups as lists of this call's items. Raises ClusterReplyError (or
    llm.ReplyError) when the call should fall back."""
    data = llm.reply_json(reply)
    try:
        jsonschema.Draft202012Validator(schema).validate(data)
    except jsonschema.ValidationError as e:
        raise ClusterReplyError(f"reply does not match the schema: {e.message}") from e
    assert isinstance(data, dict)
    by_url: dict[str, FeedItem] = {}
    for item in items:
        by_url.setdefault(item.url, item)
        by_url.setdefault(canonical_url(item.url), item)
    seen: set[str] = set()  # item urls already placed
    groups: list[list[FeedItem]] = []
    unknown = duplicate = 0
    for cluster in data["clusters"]:
        group: list[FeedItem] = []
        for url in cluster["urls"]:
            found = by_url.get(url) or by_url.get(unescape(url)) or by_url.get(canonical_url(unescape(url)))
            if found is None:
                unknown += 1
                continue
            if found.url in seen:
                duplicate += 1
                continue
            seen.add(found.url)
            group.append(found)
        if group:
            groups.append(group)
    missing = [item for item in items if item.url not in seen]
    if items and len(seen) < MIN_NAMED_SHARE * len(items):
        raise ClusterReplyError(f"reply names {len(seen)} of {len(items)} items")
    if unknown or duplicate or missing:
        log.warning("cluster: %s repaired: %d unknown urls ignored, %d repeated urls dropped, "
                    "%d missing items kept alone", name, unknown, duplicate, len(missing))
    groups.extend([item] for item in missing)
    return groups


# --- headline similarity ---------------------------------------------------------------------------


def same_event(a: FeedItem, b: FeedItem) -> bool:
    return fuzz.token_sort_ratio(a.title, b.title, processor=utils.default_process) >= SAME_EVENT_SCORE


class _Groups:
    """Union-find over indexes."""

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, i: int, j: int) -> None:
        a, b = self.find(i), self.find(j)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def by_headline(items: Sequence[FeedItem]) -> list[list[FeedItem]]:
    """Fallback clustering in code: items whose headlines match (directly or through a chain)
    share a cluster."""
    groups = _Groups(len(items))
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if same_event(items[i], items[j]):
                groups.union(i, j)
    out: dict[int, list[FeedItem]] = {}
    for i, item in enumerate(items):
        out.setdefault(groups.find(i), []).append(item)
    return list(out.values())


def merge_across_calls(calls: Sequence[Sequence[list[FeedItem]]]) -> list[list[FeedItem]]:
    """Merge groups from different calls when any of their headlines match. Groups from the
    same call are never merged with each other here: that call already decided them."""
    flat = [(n, group) for n, groups in enumerate(calls) for group in groups]
    groups = _Groups(len(flat))
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            (ci, gi), (cj, gj) = flat[i], flat[j]
            if ci != cj and groups.find(i) != groups.find(j) and any(same_event(a, b) for a in gi for b in gj):
                log.info("cluster: merged a cluster from cluster-%d into one from cluster-%d by headline", cj, ci)
                groups.union(i, j)
    out: dict[int, list[FeedItem]] = {}
    for i, (_, group) in enumerate(flat):
        out.setdefault(groups.find(i), []).extend(group)
    return list(out.values())


# --- the stage --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CallResult:
    groups: list[list[FeedItem]]
    fell_back: bool


def cluster_call(meter: Meter, n: int, items: Sequence[FeedItem], request: Mapping[str, object],
                 schema: Mapping[str, object]) -> CallResult:
    name = f"cluster-{n}"
    try:
        reply = meter.call(stage="cluster", prompt_version=PROMPT_VERSION, reply_name=name, request=request)
        return CallResult(parse_reply(reply, items, schema, name), fell_back=False)
    except (MeterError, FileNotFoundError):
        raise  # the cost cap, a refused request or a missing recording stops the run
    except Exception as e:
        log.warning("cluster: %s failed (%s: %s); %d items clustered by headline similarity instead",
                    name, type(e).__name__, e, len(items))
        return CallResult(by_headline(items), fell_back=True)


def to_output(groups: Sequence[Sequence[FeedItem]], order: Mapping[str, int]) -> ClusterOutput:
    clusters: list[Cluster] = []
    for group in sorted(groups, key=lambda g: min(order[i.url] for i in g)):
        ordered = sorted(group, key=lambda i: (i.published_at, order[i.url]))
        clusters.append(Cluster(id=story_id(ordered[0].url), items=ordered))
    return ClusterOutput(clusters=clusters)


def run(ctx: RunContext, fetched: FetchOutput, meter: Meter | None = None) -> ClusterOutput:
    items = fetched.items
    if not items:
        log.info("cluster: no items, no call")
        return ClusterOutput(clusters=[])
    meter = meter or llm.make_meter(ctx)
    prompt = llm.load_prompt(PROMPT_VERSION)
    schema = llm.load_schema("cluster_reply.schema.json")

    def fits(chunk: Sequence[FeedItem]) -> bool:
        return meter.transport.count_tokens(build_request(chunk, prompt, schema)) <= meter.request_token_cap

    chunks = split(items, fits)
    if len(chunks) > 1:
        log.info("cluster: %d items over the %d-token request cap, split into %d calls",
                 len(items), meter.request_token_cap, len(chunks))
    calls: list[list[list[FeedItem]]] = []
    n = 0
    for chunk in chunks:
        if len(chunk) == 1 and not fits(chunk):
            log.warning("cluster: item %s alone is over the request cap; kept as its own cluster", chunk[0].url)
            calls.append([chunk])
            continue
        result = cluster_call(meter, n, chunk, build_request(chunk, prompt, schema), schema)
        calls.append(result.groups)
        n += 1
    groups = merge_across_calls(calls) if len(calls) > 1 else calls[0]
    order = {item.url: i for i, item in enumerate(items)}
    out = to_output(groups, order)
    log.info("cluster: %d items in %d clusters from %d calls", len(items), len(out.clusters), n)
    return out
