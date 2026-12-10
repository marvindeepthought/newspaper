"""P7 tests for article hosts listed per feed (owner's decision, 10 Dec), written from the decision and
the contracts of `pipeline.sources` and `pipeline.assemble` (allowed_hosts, link_errors) only.

The decision: edition links may point at article hosts listed per feed. A feed in
`config/sources.yaml` may carry an optional `hosts` list, e.g.
`- {name: ..., topic: ..., url: "https://feeds.example.test/rss", hosts: [www.example.test]}`.
Allowed hosts for validation = each feed URL's own host plus its listed hosts, lower-cased, port
dropped, exact match only (no subdomain or suffix matching). A feed with no `hosts` allows only its
feed host, as before.

Contract assumed for the feed model (the builder must meet it): `Feed.hosts`, a field holding the
listed hosts as strings in file order, default empty, so `Feed(name=..., topic=..., url=...)` still
works and `Feed(..., hosts=[...])` sets it. The loader (`parse_sources` / `load_sources`) raises
`SourcesError` for a `hosts` value that isn't a list, an item that isn't a string, an item with a
scheme or a path, or an empty item.

Every host here is synthetic (`*.example.test`) except in the check of the repo's own feed list. No
test opens a socket.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from pipeline import assemble
from pipeline.ids import story_id
from pipeline.sources import Feed, SourcesError, load_sources, parse_sources

ROOT = Path(__file__).resolve().parents[2]
FEED_HOST = "feeds.example.test"
ARTICLE_HOST = "www.example.test"
ARTICLE_HOST2 = "example.test"
PLAIN_HOST = "news.example.test"  # a feed with no `hosts`
VOCAB = "amber birch cobalt dune ember fjord glade heron iris juniper kelp lichen moss nectar opal".split()


# --- helpers --------------------------------------------------------------------------------------


def hosts_of(feed: Feed) -> list[str]:
    """The feed's listed hosts (`Feed.hosts`), as a list; KeyError if the model has no such field."""
    return list(dataclasses.asdict(feed)["hosts"])


def make_feed(name: str, url: str, hosts: Sequence[str] | None = None) -> Feed:
    fields: dict[str, Any] = {"name": name, "topic": "world", "url": url}
    if hosts is not None:
        fields["hosts"] = list(hosts)
    return Feed(**fields)


def sources_text(*entries: str) -> str:
    return "feeds:\n" + "".join(f"  - {{{e}}}\n" for e in entries)


GOOD_ENTRY = f'name: Wire A, topic: world, url: "https://{FEED_HOST}/rss", hosts: [{ARTICLE_HOST}]'


def entry_with_hosts(hosts_value: str) -> str:
    return f'name: Wire A, topic: world, url: "https://{FEED_HOST}/rss", hosts: {hosts_value}'


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def edition_with_sources(urls: Sequence[str]) -> dict[str, Any]:
    """A one-story edition (shaped as the schema expects) whose sources are `urls`."""
    story = {"id": story_id(urls[0]), "headline": words(8), "summary": words(60, 1), "why": words(30, 2),
             "topic": "World", "score": 7, "is_update": False,
             "sources": [{"name": f"Wire {i}", "url": u} for i, u in enumerate(urls)]}
    return {"schema_version": 1, "edition_date": "2026-12-11", "edition_version": 1,
            "published_at": "2026-12-11T05:07:00+05:30", "stories": [story]}


def decision_hosts() -> frozenset[str]:
    """Allowed hosts for a feed list with one feed listing two article hosts and one plain feed."""
    feeds = [make_feed("Wire A", f"https://{FEED_HOST}/rss", [ARTICLE_HOST, ARTICLE_HOST2]),
             make_feed("Wire B", f"https://{PLAIN_HOST}/feed.xml")]
    return assemble.allowed_hosts(feeds)


# --- loading sources.yaml with and without `hosts` ------------------------------------------------


def test_hosts_loader_reads_a_hosts_list() -> None:
    feeds = parse_sources(sources_text(
        f'name: Wire A, topic: world, url: "https://{FEED_HOST}/rss", hosts: [{ARTICLE_HOST}, {ARTICLE_HOST2}]'))
    assert len(feeds) == 1
    assert (feeds[0].name, feeds[0].topic, feeds[0].url) == ("Wire A", "world", f"https://{FEED_HOST}/rss")
    assert hosts_of(feeds[0]) == [ARTICLE_HOST, ARTICLE_HOST2]


def test_hosts_loader_accepts_quoted_host_items() -> None:
    feeds = parse_sources(sources_text(entry_with_hosts(f"[\"{ARTICLE_HOST}\", '{ARTICLE_HOST2}']")))
    assert hosts_of(feeds[0]) == [ARTICLE_HOST, ARTICLE_HOST2]


def test_hosts_loader_feed_without_hosts_has_none(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(sources_text(GOOD_ENTRY, f'name: Wire B, topic: india, url: "https://{PLAIN_HOST}/feed.xml"'),
                    encoding="utf-8")
    feeds = load_sources(path)
    assert [f.name for f in feeds] == ["Wire A", "Wire B"]
    assert hosts_of(feeds[0]) == [ARTICLE_HOST]
    assert hosts_of(feeds[1]) == []


def test_hosts_feed_model_defaults_to_no_hosts() -> None:
    assert hosts_of(Feed(name="Wire B", topic="india", url=f"https://{PLAIN_HOST}/feed.xml")) == []
    assert hosts_of(make_feed("Wire A", f"https://{FEED_HOST}/rss", [ARTICLE_HOST])) == [ARTICLE_HOST]


# --- bad `hosts` values are rejected by the loader -----------------------------------------------


@pytest.mark.parametrize("bad", [
    pytest.param(ARTICLE_HOST, id="bare-string-not-a-list"),
    pytest.param(f'"{ARTICLE_HOST}"', id="quoted-string-not-a-list"),
    pytest.param(f"{{a: {ARTICLE_HOST}}}", id="mapping-not-a-list"),
    pytest.param("[[www.example.test]]", id="item-is-a-list"),
    pytest.param("[{a: www.example.test}]", id="item-is-a-mapping"),
    pytest.param("[123]", id="item-is-a-number"),
    pytest.param("[true]", id="item-is-a-boolean"),
    pytest.param(f"[\"https://{ARTICLE_HOST}\"]", id="item-has-https-scheme"),
    pytest.param(f"[\"http://{ARTICLE_HOST}\"]", id="item-has-http-scheme"),
    pytest.param(f"[{ARTICLE_HOST}/news]", id="item-has-a-path"),
    pytest.param(f"[{ARTICLE_HOST}/]", id="item-has-a-trailing-slash"),
    pytest.param('[""]', id="empty-quoted-item"),
    pytest.param(f'[{ARTICLE_HOST}, ""]', id="empty-item-after-a-good-one"),
])
def test_hosts_loader_rejects_bad_hosts_value(bad: str, tmp_path: Path) -> None:
    # Control: the same file with a good hosts list loads, so the rejection below is about the value.
    good = tmp_path / "good.yaml"
    good.write_text(sources_text(GOOD_ENTRY), encoding="utf-8")
    assert hosts_of(load_sources(good)[0]) == [ARTICLE_HOST]

    path = tmp_path / "sources.yaml"
    path.write_text(sources_text(entry_with_hosts(bad)), encoding="utf-8")
    with pytest.raises(SourcesError):
        load_sources(path)


# --- allowed_hosts: feed hosts plus listed hosts, normalised --------------------------------------


def test_hosts_allowed_hosts_are_feed_hosts_plus_listed_hosts() -> None:
    assert decision_hosts() == frozenset({FEED_HOST, ARTICLE_HOST, ARTICLE_HOST2, PLAIN_HOST})


def test_hosts_allowed_hosts_normalises_listed_hosts() -> None:
    feeds = [make_feed("Wire A", "https://Feeds.Example.TEST:8443/rss", ["WWW.Example.Test", "example.test:8080"])]
    assert assemble.allowed_hosts(feeds) == frozenset({FEED_HOST, ARTICLE_HOST, ARTICLE_HOST2})


def test_hosts_allowed_hosts_feed_without_hosts_allows_only_its_feed_host() -> None:
    feeds = [make_feed("Wire A", f"https://{FEED_HOST}/rss", [ARTICLE_HOST]),
             make_feed("Wire B", f"https://{PLAIN_HOST}/feed.xml"),
             make_feed("Wire C", f"https://{PLAIN_HOST}/other.xml", [])]
    hosts = assemble.allowed_hosts(feeds)
    assert hosts == frozenset({FEED_HOST, ARTICLE_HOST, PLAIN_HOST})
    assert assemble.link_errors(edition_with_sources([f"https://{ARTICLE_HOST2}/story-1"]), hosts) != []


def test_hosts_allowed_hosts_from_a_loaded_sources_file(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(sources_text(entry_with_hosts(f"[{ARTICLE_HOST}, {ARTICLE_HOST2}]"),
                                 f'name: Wire B, topic: india, url: "https://{PLAIN_HOST}/feed.xml"'),
                    encoding="utf-8")
    assert assemble.allowed_hosts(load_sources(path)) == frozenset({FEED_HOST, ARTICLE_HOST, ARTICLE_HOST2,
                                                                     PLAIN_HOST})


# --- link_errors with listed hosts -----------------------------------------------------------------


def test_hosts_link_on_a_listed_host_is_accepted() -> None:
    edition = edition_with_sources([f"https://{ARTICLE_HOST}/news/story-1", f"https://{ARTICLE_HOST2}/story-2",
                                    f"https://{PLAIN_HOST}/story-3", f"https://{FEED_HOST}/item-4"])
    assert assemble.link_errors(edition, decision_hosts()) == []


def test_hosts_link_on_a_listed_host_ignores_case_and_port() -> None:
    edition = edition_with_sources([f"https://{ARTICLE_HOST}/news/story-1",
                                    "https://WWW.Example.Test:443/news/story-2"])
    assert assemble.link_errors(edition, decision_hosts()) == []


@pytest.mark.parametrize("bad", [
    pytest.param("https://evil.www.example.test/news/x", id="subdomain-of-listed-host"),
    pytest.param("https://news.www.example.test/news/x", id="other-subdomain-of-listed-host"),
    pytest.param("https://www.example.test.evil.test/news/x", id="listed-host-as-prefix"),
    pytest.param("https://evilwww.example.test/news/x", id="listed-host-as-suffix"),
    pytest.param("https://www.example.test@evil.test/news/x", id="user-info-hides-real-host"),
    pytest.param("https://elsewhere.example.org/news/x", id="unlisted-host"),
    pytest.param("https://www.news.example.test/news/x", id="subdomain-of-plain-feed-host"),
])
def test_hosts_link_on_a_subdomain_suffix_or_unlisted_host_is_rejected(bad: str) -> None:
    hosts = decision_hosts()
    good = f"https://{ARTICLE_HOST}/news/story-1"
    assert assemble.link_errors(edition_with_sources([good]), hosts) == []
    errors = assemble.link_errors(edition_with_sources([good, bad]), hosts)
    assert errors
    assert all(e.startswith("stories/0/sources/1") for e in errors), errors


# --- the repo's feed list ---------------------------------------------------------------------------


def repo_feeds() -> list[Feed]:
    return load_sources(ROOT / "config" / "sources.yaml")


def test_hosts_repo_config_lists_hosts_for_every_feeds_dot_feed() -> None:
    feeds = [f for f in repo_feeds() if (urlsplit(f.url).hostname or "").startswith("feeds.")]
    assert feeds, "expected the repo's feed list to have feeds.* feeds (BBC, Ars Technica)"
    missing = [f.name for f in feeds if not hosts_of(f)]
    assert missing == []


def test_hosts_repo_config_bbc_and_ars_article_hosts_are_allowed() -> None:
    allowed = assemble.allowed_hosts(repo_feeds())
    assert {"www.bbc.co.uk", "www.bbc.com", "arstechnica.com"} <= allowed
