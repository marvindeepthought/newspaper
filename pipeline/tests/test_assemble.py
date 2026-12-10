"""P7 unit tests for the validate and publish stages (pipeline/assemble.py), written from the issue's
criteria and the stage's contract (its module docstring) only.

Issue P7 criteria:
- Acceptance (criterion 10): a 71-word summary or a malformed edition fails validation and nothing
  is published. Covered end to end by tests/acceptance/pipeline/test_run.py (pending); the unit
  side is here (`test_criterion_10_*`).
- Unit: a source URL whose host isn't in sources.yaml, or not http(s), is rejected; story id = hash
  of the earliest item's canonical URL (`test_unit_link_*`).
- Unit: a 20-story edition serialises under 100 KB (`test_unit_20_story_edition_*`).
The rest test the contract: assemble, published_at, edition_errors, serialise, edition_path, the
validate stage's files and console lines, publish, and the runner's exits 3 and 4.

Hosts: the allowed-hosts rule is pending the owner's decision on article hosts versus feed hosts, so
every fixture uses synthetic feed hosts equal to the article hosts. Fixtures are synthetic: made-up
words on made-up hosts, never fetched article text. No test opens a socket (pytest-socket).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import assemble, stages
from pipeline.__main__ import main
from pipeline.edition import validate_edition
from pipeline.ids import story_id
from pipeline.models import (
    ClusterOutput,
    FetchOutput,
    FullTextOutput,
    PublishOutput,
    RunContext,
    ScoreOutput,
    Selected,
    SelectOutput,
    Source,
    SummariseOutput,
    Summary,
    ThinOutput,
    Topic,
    ValidateOutput,
)
from pipeline.sources import Feed

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 10, 23, 37, tzinfo=UTC)  # 05:07 IST on 11 Dec
DATE = date(2026, 12, 11)
HOST = "news.example.test"
HOST2 = "wire.example.test"
HOSTS = frozenset({HOST, HOST2})
LOGGER = "pipeline.assemble"
VOCAB = "amber birch cobalt dune ember fjord glade heron iris juniper kelp lichen moss nectar opal".split()
STORY_KEYS = ["id", "headline", "summary", "why", "topic", "score", "is_update", "sources"]
TOP_KEYS = ["schema_version", "edition_date", "edition_version", "published_at", "stories"]
TOPICS: list[Topic] = ["India", "World", "Business", "Economy", "Sports", "Tech", "Science"]


# --- fixtures -------------------------------------------------------------------------------------


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def url(name: str, host: str = HOST) -> str:
    return f"https://{host}/story/{name}"


def sid(name: str) -> str:
    return story_id(url(name))


def selected(name: str, score: int = 7, topic: Topic = "India", update: bool = False,
             new_fact: str | None = None, extra: Sequence[str] = ()) -> Selected:
    """A selected story whose first source is url(name); `extra` are further source URLs."""
    sources = [Source(name="Wire", url=url(name))] + [Source(name=f"Wire {i}", url=u) for i, u in enumerate(extra)]
    return Selected(cluster_id=sid(name), story_id=sid(name), topic=topic, score=score, is_update=update,
                    new_fact=new_fact, sources=sources)


def summary(name: str, summary_words: int = 60, why: str | None = "default", headline_words: int = 8) -> Summary:
    return Summary(story_id=sid(name), headline=words(headline_words), summary=words(summary_words, 1),
                   why=words(30, 2) if why == "default" else why)


def ctx(tmp_path: Path, editions: Path | None = None, version: int = 1, sources: Path | None = None,
        now: datetime = NOW) -> RunContext:
    out = tmp_path / "runs" / "2026-12-11" / f"v{version}"
    out.mkdir(parents=True, exist_ok=True)
    return RunContext(now=now, edition_date=DATE, edition_version=version, feeds_dir=tmp_path / "feeds",
                      editions_dir=editions, sources_file=sources or write_sources(tmp_path, [HOST, HOST2]),
                      out_dir=out)


def write_sources(tmp_path: Path, hosts: Sequence[str], name: str = "sources.yaml") -> Path:
    lines = ["feeds:"] + [f'  - {{name: Wire {i}, topic: india, url: "https://{h}/feed.xml"}}'
                          for i, h in enumerate(hosts)]
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def inputs(stories: Sequence[Selected], summaries: Sequence[Summary]) -> tuple[SelectOutput, SummariseOutput]:
    return SelectOutput(stories=list(stories)), SummariseOutput(summaries=list(summaries))


def story_dict(name: str, score: int = 7, topic: str = "India", sources: Sequence[str] | None = None,
               id_: str | None = None) -> dict[str, Any]:
    """A schema-valid story dict, built by hand (not through assemble)."""
    urls = list(sources) if sources is not None else [url(name)]
    return {"id": id_ if id_ is not None else story_id(urls[0]), "headline": words(8), "summary": words(60, 1),
            "why": words(30, 2), "topic": topic, "score": score, "is_update": False,
            "sources": [{"name": f"Wire {i}", "url": u} for i, u in enumerate(urls)]}


def edition_dict(stories: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": 1, "edition_date": "2026-12-11", "edition_version": 1,
            "published_at": "2026-12-11T05:07:00+05:30", "stories": list(stories)}


def errors_at(errors: Sequence[str], path_re: str) -> list[str]:
    """Errors whose `<path>: ` prefix matches path_re."""
    return [e for e in errors if re.match(rf"^(?:{path_re}): ", e)]


def messages(caplog: pytest.LogCaptureFixture, level: int = logging.INFO) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno >= level]


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


# --- allowed_hosts and published_at ----------------------------------------------------------------


def test_allowed_hosts_are_the_feed_hosts_lower_cased_without_port() -> None:
    feeds = [Feed(name="Wire A", topic="india", url="https://News.Example.TEST:8443/feed.xml"),
             Feed(name="Wire B", topic="world", url="http://wire.example.test/rss"),
             Feed(name="Wire C", topic="world", url="https://wire.example.test/other")]
    assert assemble.allowed_hosts(feeds) == frozenset({"news.example.test", "wire.example.test"})


def test_published_at_is_now_in_ist_to_the_second() -> None:
    assert assemble.published_at(NOW) == "2026-12-11T05:07:00+05:30"
    assert assemble.published_at(datetime(2026, 12, 11, 5, 7, 9, 654321, tzinfo=IST)) == "2026-12-11T05:07:09+05:30"
    assert assemble.published_at(datetime(2026, 12, 11, 3, 0, tzinfo=timezone(timedelta(hours=1)))) == \
        "2026-12-11T07:30:00+05:30"


# --- assemble ----------------------------------------------------------------------------------------


def test_assemble_top_level_fields_in_order(tmp_path: Path) -> None:
    c = ctx(tmp_path, version=2)
    edition = assemble.assemble(c, *inputs([selected("a")], [summary("a")]))
    assert list(edition) == TOP_KEYS
    assert edition["schema_version"] == assemble.SCHEMA_VERSION == 1
    assert edition["edition_date"] == "2026-12-11"
    assert edition["edition_version"] == 2
    assert edition["published_at"] == "2026-12-11T05:07:00+05:30"


def test_assemble_story_fields_come_from_select_and_summarise(tmp_path: Path) -> None:
    s = selected("a", score=9, topic="Tech", update=True, new_fact="a synthetic new fact",
                 extra=[url("a2", HOST2), url("a3")])
    m = summary("a")
    edition = assemble.assemble(ctx(tmp_path), *inputs([s], [m]))
    stories = edition["stories"]
    assert isinstance(stories, list) and len(stories) == 1
    story = stories[0]
    assert list(story) == STORY_KEYS, "nothing else: no new_fact, cluster id, reason or cost"
    assert story == {
        "id": sid("a"), "headline": m.headline, "summary": m.summary, "why": m.why, "topic": "Tech",
        "score": 9, "is_update": True,
        "sources": [{"name": "Wire", "url": url("a")}, {"name": "Wire 0", "url": url("a2", HOST2)},
                    {"name": "Wire 1", "url": url("a3")}],
    }
    assert [list(src) for src in story["sources"]] == [["name", "url"]] * 3


def test_assemble_keeps_a_null_why(tmp_path: Path) -> None:
    edition = assemble.assemble(ctx(tmp_path), *inputs([selected("a")], [summary("a", why=None)]))
    stories = edition["stories"]
    assert isinstance(stories, list)
    assert stories[0]["why"] is None


def test_assemble_follows_select_order_not_summary_order(tmp_path: Path) -> None:
    sel = [selected("a", 9), selected("b", 8), selected("c", 8), selected("d", 6)]
    sums = [summary("d"), summary("b"), summary("a"), summary("c")]
    edition = assemble.assemble(ctx(tmp_path), *inputs(sel, sums))
    stories = edition["stories"]
    assert isinstance(stories, list)
    assert [s["id"] for s in stories] == [sid("a"), sid("b"), sid("c"), sid("d")]
    assert [s["score"] for s in stories] == [9, 8, 8, 6]


def test_assemble_leaves_out_a_selected_story_with_no_summary(tmp_path: Path) -> None:
    sel = [selected("a", 9), selected("thin", 8), selected("c", 7)]
    edition = assemble.assemble(ctx(tmp_path), *inputs(sel, [summary("a"), summary("c")]))
    stories = edition["stories"]
    assert isinstance(stories, list)
    assert [s["id"] for s in stories] == [sid("a"), sid("c")]


def test_assemble_ignores_a_summary_not_in_select(tmp_path: Path) -> None:
    edition = assemble.assemble(ctx(tmp_path), *inputs([selected("a")], [summary("a"), summary("stray")]))
    stories = edition["stories"]
    assert isinstance(stories, list)
    assert [s["id"] for s in stories] == [sid("a")]


def test_assemble_with_no_stories_is_an_empty_list(tmp_path: Path) -> None:
    edition = assemble.assemble(ctx(tmp_path), *inputs([selected("a")], []))
    assert edition["stories"] == []
    assert list(edition) == TOP_KEYS


def test_assemble_is_pure_and_repeatable(tmp_path: Path) -> None:
    c = ctx(tmp_path, editions=tmp_path / "editions")
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    args = inputs([selected("a", 9), selected("b", 7)], [summary("a"), summary("b")])
    first = assemble.assemble(c, *args)
    second = assemble.assemble(c, *args)
    assert first == second
    assert assemble.serialise(first) == assemble.serialise(second)
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before, "assemble does no I/O"


def test_assembled_edition_is_valid(tmp_path: Path) -> None:
    sel = [selected("a", 9, extra=[url("a2", HOST2)]), selected("b", 8, "World"), selected("c", 8, "Sports")]
    edition = assemble.assemble(ctx(tmp_path), *inputs(sel, [summary("a"), summary("b", why=None), summary("c")]))
    assert validate_edition(edition) == []
    assert assemble.edition_errors(edition, HOSTS) == []


# --- link_errors: unit criterion (host, scheme, story id) ------------------------------------------


def test_unit_link_valid_edition_has_no_link_errors() -> None:
    edition = edition_dict([story_dict("a", 9, sources=[url("a"), url("a2", HOST2)]), story_dict("b", 7)])
    assert assemble.link_errors(edition, HOSTS) == []


def test_unit_link_source_host_not_in_sources_yaml_is_rejected() -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), "https://elsewhere.example.test/story/x"])])
    errors = assemble.link_errors(edition, HOSTS)
    assert errors and errors_at(errors, r"stories/0/sources/1(?:/url)?") == errors
    assert assemble.edition_errors(edition, HOSTS) != []


def test_unit_link_first_source_host_not_in_sources_yaml_is_rejected() -> None:
    edition = edition_dict([story_dict("a", sources=["https://elsewhere.example.test/story/a"])])
    assert errors_at(assemble.link_errors(edition, HOSTS), r"stories/0/sources/0(?:/url)?")


@pytest.mark.parametrize("bad", [
    "https://evil.news.example.test/story/x",  # a subdomain is another host
    "https://news.example.test.evil.test/story/x",  # a suffix is another host
    "https://news.example.test@evil.test/story/x",  # user info: the host is evil.test
    "https://evilnews.example.test/story/x",
])
def test_unit_link_host_must_match_exactly(bad: str) -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), bad])])
    assert errors_at(assemble.link_errors(edition, HOSTS), r"stories/0/sources/1(?:/url)?")


def test_unit_link_host_check_ignores_case_and_port() -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), "https://NEWS.Example.Test:8443/story/x",
                                                     "http://wire.example.test:80/story/y"])])
    assert assemble.link_errors(edition, HOSTS) == []


@pytest.mark.parametrize("bad", [
    "ftp://news.example.test/story/x",
    "file://news.example.test/story/x",
    "javascript://news.example.test/story/x",
    "news.example.test/story/x",
])
def test_unit_link_source_not_http_or_https_is_rejected(bad: str) -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), bad])])
    assert errors_at(assemble.link_errors(edition, HOSTS), r"stories/0/sources/1(?:/url)?")
    assert assemble.edition_errors(edition, HOSTS) != []


def test_unit_link_http_and_https_both_pass() -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), f"http://{HOST2}/story/b"])])
    assert assemble.link_errors(edition, HOSTS) == []


def test_unit_link_story_id_is_hash_of_first_sources_canonical_url() -> None:
    first = "https://NEWS.example.test/story/a/?utm_source=x#top"
    edition = edition_dict([story_dict("a", sources=[first, url("b")], id_=story_id(url("a")))])
    assert story_id(first) == story_id(url("a"))
    assert assemble.link_errors(edition, HOSTS) == []


def test_unit_link_story_id_not_matching_first_source_is_rejected() -> None:
    edition = edition_dict([story_dict("a", sources=[url("a"), url("b")], id_=story_id(url("b")))])
    errors = assemble.link_errors(edition, HOSTS)
    assert errors_at(errors, r"stories/0(?:/id)?"), errors


def test_unit_link_made_up_story_id_is_rejected() -> None:
    edition = edition_dict([story_dict("a", id_="0123456789abcdef")])
    assert validate_edition(edition) == [], "the schema can't see this"
    assert errors_at(assemble.link_errors(edition, HOSTS), r"stories/0(?:/id)?")
    assert assemble.edition_errors(edition, HOSTS) != []


def test_link_two_stories_with_the_same_id_are_rejected() -> None:
    edition = edition_dict([story_dict("a", 9), story_dict("a", 8)])
    assert validate_edition(edition) == []
    errors = assemble.link_errors(edition, HOSTS)
    assert errors_at(errors, r"stories/[01](?:/id)?"), errors


def test_link_rising_score_is_rejected() -> None:
    edition = edition_dict([story_dict("a", 9), story_dict("b", 7), story_dict("c", 8)])
    errors = assemble.link_errors(edition, HOSTS)
    assert errors_at(errors, r"stories/2(?:/score)?"), errors
    assert not errors_at(errors, r"stories/[01](?:/score)?")


def test_link_equal_scores_are_allowed() -> None:
    edition = edition_dict([story_dict("a", 8), story_dict("b", 8), story_dict("c", 0)])
    assert assemble.link_errors(edition, HOSTS) == []


def test_link_errors_are_sorted_one_line_each() -> None:
    edition = edition_dict([
        story_dict("a", 5, sources=[url("a"), "ftp://news.example.test/x"]),
        story_dict("b", 9, id_="0123456789abcdef"),
        story_dict("c", 9, sources=[url("c"), "https://elsewhere.example.test/x"]),
    ])
    errors = assemble.link_errors(edition, HOSTS)
    assert len(errors) >= 4
    assert errors == sorted(errors)
    assert all(isinstance(e, str) and "\n" not in e and re.match(r"^\S+: \S", e) for e in errors), errors


def test_link_errors_with_no_stories_is_empty() -> None:
    assert assemble.link_errors(edition_dict([]), HOSTS) == []


MALFORMED: list[object] = [
    None,
    [],
    "edition",
    42,
    {},
    {"stories": None},
    {"stories": "x"},
    {"stories": [None, 1, "x", []]},
    {"stories": [{}]},
    {"stories": [{"id": 5, "score": "high", "sources": "x"}]},
    {"stories": [{"id": None, "score": None, "sources": [None, 3, {"name": "x"}, {"url": 5}, {"url": None}]}]},
    {"stories": [{"id": "abc", "score": 9.5, "sources": []}, {"id": "abc", "score": True, "sources": [{}]}]},
    {"stories": [{"sources": [{"url": ""}, {"url": "https://"}, {"url": "http://[::1"}, {"url": "::::"}]}]},
    edition_dict([{**story_dict("a"), "score": "9"}, {**story_dict("b"), "score": 10}]),
]


@pytest.mark.parametrize("edition", MALFORMED, ids=range(len(MALFORMED)))
def test_link_and_edition_errors_never_raise_on_a_malformed_edition(edition: object) -> None:
    link = assemble.link_errors(copy.deepcopy(edition), HOSTS)
    assert isinstance(link, list) and all(isinstance(e, str) for e in link)
    errors = assemble.edition_errors(copy.deepcopy(edition), HOSTS)
    assert errors and all(isinstance(e, str) for e in errors), "a malformed edition is never valid"
    assert errors == sorted(errors)


# --- edition_errors ---------------------------------------------------------------------------------


def test_edition_errors_valid_edition_is_empty() -> None:
    assert assemble.edition_errors(edition_dict([story_dict("a", 9), story_dict("b", 7)]), HOSTS) == []


def test_criterion_10_71_word_summary_is_a_schema_error() -> None:
    story = {**story_dict("a"), "summary": words(71)}
    errors = assemble.edition_errors(edition_dict([story]), HOSTS)
    assert errors_at(errors, "stories/0/summary"), errors


@pytest.mark.parametrize(("field", "value", "ok"), [
    ("summary", 50, True), ("summary", 70, True), ("summary", 49, False), ("summary", 71, False),
    ("headline", 12, True), ("headline", 13, False),
    ("why", 45, True), ("why", 46, False),
])
def test_edition_errors_word_limits(field: str, value: int, ok: bool) -> None:
    story = {**story_dict("a"), field: words(value)}
    errors = assemble.edition_errors(edition_dict([story]), HOSTS)
    assert (errors == []) is ok, errors
    if not ok:
        assert errors_at(errors, f"stories/0/{field}"), errors


@pytest.mark.parametrize(("change", "path"), [
    ({"topic": "Weather"}, "stories/0/topic"),
    ({"score": 11}, "stories/0/score"),
    ({"new_fact": "x"}, "stories/0"),
    ({"sources": []}, "stories/0/sources"),
])
def test_criterion_10_malformed_story_is_an_error(change: dict[str, Any], path: str) -> None:
    story = {**story_dict("a"), **change}
    errors = assemble.edition_errors(edition_dict([story]), HOSTS)
    assert errors_at(errors, path), errors


def test_edition_errors_more_than_20_stories() -> None:
    edition = edition_dict([story_dict(f"s{i}", 5) for i in range(21)])
    assert errors_at(assemble.edition_errors(edition, HOSTS), "stories"), "at most 20 stories"


def test_edition_errors_missing_and_extra_top_level_keys() -> None:
    edition = edition_dict([story_dict("a")])
    del edition["published_at"]
    edition["cost"] = 0.1
    assert errors_at(assemble.edition_errors(edition, HOSTS), r"\(root\)")


@pytest.mark.parametrize("edition", [
    edition_dict([{**story_dict("a"), "summary": words(71)},
                  story_dict("b", 9, sources=[url("b"), "https://elsewhere.example.test/x"])]),
    edition_dict([story_dict("a", 7, sources=[url("a"), "ftp://news.example.test/x"]), story_dict("b", 9)]),
    edition_dict([story_dict("a", id_="0123456789abcdef"), {**story_dict("b"), "topic": "Weather"}]),
    edition_dict([story_dict("a")]),
], ids=["summary_and_host", "scheme_and_order", "id_and_topic", "valid"])
def test_edition_errors_is_schema_and_link_errors_sorted(edition: dict[str, Any]) -> None:
    errors = assemble.edition_errors(edition, HOSTS)
    assert errors == sorted(validate_edition(edition) + assemble.link_errors(edition, HOSTS))


def test_edition_errors_reports_both_kinds_at_once() -> None:
    edition = edition_dict([{**story_dict("a", 9), "summary": words(71)},
                            story_dict("b", 7, sources=[url("b"), "https://elsewhere.example.test/x"])])
    errors = assemble.edition_errors(edition, HOSTS)
    assert errors_at(errors, "stories/0/summary"), errors
    assert errors_at(errors, r"stories/1/sources/1(?:/url)?"), errors


# --- serialise and size: unit criterion -------------------------------------------------------------


def test_serialise_format() -> None:
    edition = edition_dict([{**story_dict("a"), "headline": "Café ₹ 5 crore — naïve test"}])
    data = assemble.serialise(edition)
    assert isinstance(data, bytes)
    assert data == (json.dumps(edition, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    text = data.decode("utf-8")
    assert "Café ₹ 5 crore — naïve test" in text, "ensure_ascii=False"
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert json.loads(text) == edition


def test_serialise_keeps_the_contract_key_order(tmp_path: Path) -> None:
    edition = assemble.assemble(ctx(tmp_path), *inputs([selected("a")], [summary("a")]))
    parsed = json.loads(assemble.serialise(edition))
    assert list(parsed) == TOP_KEYS
    assert list(parsed["stories"][0]) == STORY_KEYS


def twenty_story_edition_at_the_limits(tmp_path: Path, sources_per_story: int = 3) -> dict[str, Any]:
    long_words = [w * 3 for w in VOCAB]  # 9 to 21 characters each

    def lw(n: int, offset: int = 0) -> str:
        return " ".join(long_words[(offset + i) % len(long_words)] for i in range(n))

    sel, sums = [], []
    for i in range(20):
        name = f"{'x' * 60}-{i}"
        extra = [f"https://{HOST2}/{'y' * 80}/{i}/{j}" for j in range(sources_per_story - 1)]
        sel.append(selected(name, score=10 - i // 2, topic=TOPICS[i % len(TOPICS)], extra=extra))
        sums.append(Summary(story_id=sid(name), headline=lw(12, i), summary=lw(70, i + 1), why=lw(45, i + 2)))
    return assemble.assemble(ctx(tmp_path), *inputs(sel, sums))


def test_unit_20_story_edition_serialises_under_100_kb(tmp_path: Path) -> None:
    edition = twenty_story_edition_at_the_limits(tmp_path)
    stories = edition["stories"]
    assert isinstance(stories, list) and len(stories) == 20
    assert assemble.edition_errors(edition, HOSTS) == [], "at the word limits, still valid"
    assert assemble.MAX_EDITION_BYTES == 100_000
    assert len(assemble.serialise(edition)) < assemble.MAX_EDITION_BYTES


# --- edition_path -----------------------------------------------------------------------------------


def test_edition_path() -> None:
    assert assemble.edition_path(Path("/e"), date(2026, 12, 11), 1) == Path("/e/2026-12-11.v1.json")
    assert assemble.edition_path(Path("eds"), date(2027, 1, 5), 2) == Path("eds/2027-01-05.v2.json")


# --- the validate stage (run) -----------------------------------------------------------------------


def test_run_valid_writes_edition_json_and_returns_it(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    c = ctx(tmp_path)
    args = inputs([selected("a", 9), selected("b", 7, extra=[url("b2", HOST2)])], [summary("a"), summary("b")])
    out = assemble.run(c, *args)
    edition = assemble.assemble(c, *args)
    assert out == ValidateOutput(edition=edition, errors=[])
    assert (c.out_dir / assemble.EDITION_FILE).read_bytes() == assemble.serialise(edition)
    assert assemble.EDITION_FILE == "edition.json"
    assert files(c.out_dir) == ["edition.json"], "no temp file left, nothing written to log.jsonl"
    assert "validate: 2 stories, valid" in messages(caplog)


def test_stages_validate_is_the_assemble_run(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    args = inputs([selected("a")], [summary("a")])
    assert stages.validate(c, *args) == assemble.run(c, *args)


def test_criterion_10_run_invalid_writes_no_edition_json(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    c = ctx(tmp_path)
    args = inputs([selected("a", 9), selected("b", 7)], [summary("a", summary_words=71), summary("b")])
    out = assemble.run(c, *args)
    edition = assemble.assemble(c, *args)
    assert out.edition == edition, "the whole edition is returned, nothing dropped or repaired"
    assert out.errors == assemble.edition_errors(edition, HOSTS)
    assert errors_at(out.errors, "stories/0/summary")
    assert not (c.out_dir / "edition.json").exists()
    assert files(c.out_dir) == []
    pattern = re.compile(rf"^validate: invalid \({len(out.errors)} errors?\): {re.escape(out.errors[0])}$")
    assert any(pattern.match(m) for m in messages(caplog)), messages(caplog)


def test_run_hosts_come_from_the_sources_file(tmp_path: Path) -> None:
    only_news = write_sources(tmp_path, [HOST], "news-only.yaml")
    args = inputs([selected("a", extra=[url("a2", HOST2)])], [summary("a")])
    c = ctx(tmp_path, sources=only_news)
    out = assemble.run(c, *args)
    assert errors_at(out.errors, r"stories/0/sources/1(?:/url)?"), out.errors
    assert not (c.out_dir / "edition.json").exists()

    both = write_sources(tmp_path, [HOST2, HOST], "both.yaml")
    c = ctx(tmp_path, sources=both)
    assert assemble.run(c, *args).errors == []
    assert (c.out_dir / "edition.json").exists()


def test_run_invalid_removes_a_stale_edition_json(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    (c.out_dir / "edition.json").write_text('{"stale": true}\n', encoding="utf-8")
    out = assemble.run(c, *inputs([selected("a")], [summary("a", headline_words=13)]))
    assert out.errors
    assert not (c.out_dir / "edition.json").exists()


def test_run_zero_stories_is_valid_but_writes_no_edition_json(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    (c.out_dir / "edition.json").write_text('{"stale": true}\n', encoding="utf-8")
    out = assemble.run(c, *inputs([selected("thin")], []))
    assert out.errors == []
    assert out.edition["stories"] == []
    assert not (c.out_dir / "edition.json").exists(), "a stale one is removed too"


def test_run_rewrites_an_earlier_edition_json_when_valid(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    (c.out_dir / "edition.json").write_text('{"stale": true}\n', encoding="utf-8")
    args = inputs([selected("a")], [summary("a")])
    assemble.run(c, *args)
    assert (c.out_dir / "edition.json").read_bytes() == assemble.serialise(assemble.assemble(c, *args))


def test_run_size_over_the_limit_only_warns(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    c = ctx(tmp_path)
    sel, sums = [], []
    for i in range(20):
        name = f"big{i}"
        extra = [f"https://{HOST2}/{'z' * 150}/{i}/{j}" for j in range(40)]
        sel.append(selected(name, score=9, extra=extra))
        sums.append(summary(name))
    edition_args = inputs(sel, sums)
    edition = assemble.assemble(c, *edition_args)
    assert len(assemble.serialise(edition)) >= assemble.MAX_EDITION_BYTES, "fixture is over the limit"
    out = assemble.run(c, *edition_args)
    assert out.errors == [], "size is not a validation rule"
    assert (c.out_dir / "edition.json").exists()
    assert messages(caplog, logging.WARNING), "over the size limit logs a warning"


def test_run_small_edition_logs_no_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    assemble.run(ctx(tmp_path), *inputs([selected("a")], [summary("a")]))
    assert messages(caplog, logging.WARNING) == []


RenameFn = Callable[..., Any]


def _break_renames(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[str, str]] | None = None,
                   fail: bool = True) -> None:
    """Spy on os.replace and os.rename (pathlib's replace and rename call them); optionally make
    them fail, as a crash between writing the temporary file and the rename would."""
    for name in ("replace", "rename"):
        real: RenameFn = getattr(os, name)

        def spy(src: Any, dst: Any, *a: Any, _real: RenameFn = real, **k: Any) -> Any:
            if calls is not None:
                calls.append((os.fspath(src), os.fspath(dst)))
            if fail:
                raise OSError("simulated crash before the rename")
            return _real(src, dst, *a, **k)

        monkeypatch.setattr(os, name, spy)


def test_run_writes_edition_json_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = ctx(tmp_path)
    args = inputs([selected("a")], [summary("a")])
    _break_renames(monkeypatch)
    with pytest.raises(OSError):
        assemble.run(c, *args)
    assert not (c.out_dir / "edition.json").exists(), "a crash never leaves a partial edition.json"


# --- publish ----------------------------------------------------------------------------------------


def valid(c: RunContext, names: Sequence[str] = ("a", "b")) -> ValidateOutput:
    args = inputs([selected(n, 9 - i) for i, n in enumerate(names)], [summary(n) for n in names])
    return ValidateOutput(edition=assemble.assemble(c, *args), errors=[])


def test_publish_writes_the_serialised_edition(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    editions = tmp_path / "data" / "editions"  # doesn't exist yet: publish creates it
    c = ctx(tmp_path, editions=editions)
    v = valid(c)
    out = assemble.publish(c, v)
    target = editions / "2026-12-11.v1.json"
    assert out == PublishOutput(path=target)
    assert target.read_bytes() == assemble.serialise(v.edition)
    assert files(editions) == ["2026-12-11.v1.json"], "no temp file left"
    assert f"publish: wrote {target}" in messages(caplog)


def test_publish_matches_edition_json_bytes(tmp_path: Path) -> None:
    c = ctx(tmp_path, editions=tmp_path / "editions")
    args = inputs([selected("a")], [summary("a")])
    v = assemble.run(c, *args)
    path = assemble.publish(c, v).path
    assert path is not None
    assert path.read_bytes() == (c.out_dir / "edition.json").read_bytes()


def test_publish_names_the_file_by_version(tmp_path: Path) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions, version=2)
    out = assemble.publish(c, valid(c))
    assert out.path == assemble.edition_path(editions, DATE, 2) == editions / "2026-12-11.v2.json"
    assert out.path.exists()


def test_stages_publish_is_the_assemble_publish(tmp_path: Path) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions)
    assert stages.publish(c, valid(c)).path == editions / "2026-12-11.v1.json"


def test_criterion_10_publish_refuses_an_edition_with_errors(tmp_path: Path) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions)
    v = valid(c)
    bad = ValidateOutput(edition=v.edition, errors=["stories/0/summary: too long"])
    with pytest.raises(assemble.PublishRefused):
        assemble.publish(c, bad)
    assert files(editions) == [], "nothing written"


def test_publish_refuses_an_edition_with_no_stories(tmp_path: Path) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions)
    empty = assemble.assemble(c, *inputs([], []))
    with pytest.raises(assemble.PublishRefused):
        assemble.publish(c, ValidateOutput(edition=empty, errors=[]))
    assert files(editions) == []


def test_publish_without_editions_writes_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    c = ctx(tmp_path, editions=None)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    assert assemble.publish(c, valid(c)) == PublishOutput(path=None)
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
    assert "publish: no --editions; nothing written" in messages(caplog)


def test_publish_never_rewrites_an_edition_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    editions = tmp_path / "editions"
    editions.mkdir()
    target = editions / "2026-12-11.v1.json"
    target.write_bytes(b'{"published": "earlier"}\n')
    c = ctx(tmp_path, editions=editions)
    assert assemble.publish(c, valid(c)) == PublishOutput(path=target)
    assert target.read_bytes() == b'{"published": "earlier"}\n'
    assert files(editions) == ["2026-12-11.v1.json"]
    assert messages(caplog, logging.WARNING), "a console warning"


def test_publish_leaves_other_editions_alone(tmp_path: Path) -> None:
    editions = tmp_path / "editions"
    editions.mkdir()
    (editions / "2026-12-10.v1.json").write_bytes(b"yesterday\n")
    c = ctx(tmp_path, editions=editions, version=2)
    (editions / "2026-12-11.v1.json").write_bytes(b"version one\n")
    assemble.publish(c, valid(c))
    assert (editions / "2026-12-10.v1.json").read_bytes() == b"yesterday\n"
    assert (editions / "2026-12-11.v1.json").read_bytes() == b"version one\n"
    assert files(editions) == ["2026-12-10.v1.json", "2026-12-11.v1.json", "2026-12-11.v2.json"]


def test_publish_goes_through_a_temporary_file_then_a_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions)
    v = valid(c)
    calls: list[tuple[str, str]] = []
    _break_renames(monkeypatch, calls, fail=False)
    out = assemble.publish(c, v)
    target = editions / "2026-12-11.v1.json"
    into = [(src, dst) for src, dst in calls if Path(dst) == target]
    assert into, f"the edition file is renamed into place: {calls}"
    assert not into[-1][0].endswith(".json"), f"the temporary name doesn't end in .json: {into[-1][0]}"
    assert out.path == target and target.read_bytes() == assemble.serialise(v.edition)


def test_publish_crash_before_rename_leaves_no_edition_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    editions = tmp_path / "editions"
    c = ctx(tmp_path, editions=editions)
    v = valid(c)
    _break_renames(monkeypatch)
    with pytest.raises(OSError):
        assemble.publish(c, v)
    assert [n for n in files(editions) if n.endswith(".json")] == [], "no partial edition"


# --- the runner: exits 3 and 4 ----------------------------------------------------------------------


def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stories: Sequence[Selected],
           summaries: Sequence[Summary], hosts: Sequence[str] = (HOST, HOST2)) -> tuple[list[str], Path, Path]:
    """Stages up to summarise return the given outputs; validate and publish run for real."""
    sel, sums = inputs(stories, summaries)
    monkeypatch.setattr(stages, "fetch", lambda ctx: FetchOutput(items=[]))
    monkeypatch.setattr(stages, "cluster", lambda ctx, fetched: ClusterOutput(clusters=[]))
    monkeypatch.setattr(stages, "score", lambda ctx, clusters: ScoreOutput(scores=[]))
    monkeypatch.setattr(stages, "select", lambda ctx, clusters, scores: sel)
    monkeypatch.setattr(stages, "full_text", lambda ctx, selected, clusters: FullTextOutput(bodies=[]))
    monkeypatch.setattr(stages, "thin_check", lambda ctx, selected, bodies: ThinOutput(
        kept=[s.story_id for s in selected.stories], thin=[]))
    monkeypatch.setattr(stages, "summarise", lambda ctx, selected, bodies, thin: sums)
    sources = write_sources(tmp_path, hosts)
    out = tmp_path / "runs" / "2026-12-11" / "v1"
    editions = tmp_path / "editions"
    editions.mkdir()
    (tmp_path / "feeds").mkdir()
    (tmp_path / "replies").mkdir()
    argv = ["run", "--now", "2026-12-11T05:07:00+05:30", "--sources", str(sources), "--feeds",
            str(tmp_path / "feeds"), "--replies", str(tmp_path / "replies"), "--out", str(out),
            "--editions", str(editions)]
    return argv, out, editions


def summary_lines(out: Path) -> list[str]:
    return (out / "summary.txt").read_text(encoding="utf-8").splitlines()


def test_criterion_10_runner_invalid_exits_3_with_first_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stories = [selected("a", 9), selected("b", 7)]
    sums = [summary("a"), summary("b", summary_words=71)]
    argv, out, editions = runner(tmp_path, monkeypatch, stories, sums)
    assert main(argv) == 3
    c = RunContext(now=datetime(2026, 12, 11, 5, 7, tzinfo=IST), edition_date=DATE, edition_version=1,
                   feeds_dir=tmp_path / "feeds", out_dir=out)
    errors = assemble.edition_errors(assemble.assemble(c, *inputs(stories, sums)), HOSTS)
    assert errors_at(errors, "stories/1/summary")
    assert summary_lines(out) == [f"invalid: {errors[0]}"]
    assert files(editions) == [], "nothing published"
    assert not (out / "edition.json").exists()


def test_runner_off_list_host_exits_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stories = [selected("a", 9, extra=[url("a2", HOST2)])]
    argv, out, editions = runner(tmp_path, monkeypatch, stories, [summary("a")], hosts=[HOST])
    assert main(argv) == 3
    line = summary_lines(out)
    assert len(line) == 1 and re.match(r"^invalid: stories/0/sources/1(?:/url)?: ", line[0]), line
    assert files(editions) == []


def test_runner_zero_stories_exits_4_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argv, out, editions = runner(tmp_path, monkeypatch, [selected("thin")], [])
    assert main(argv) == 4
    assert summary_lines(out) == ["empty: 0 stories"]
    assert files(editions) == []
    assert not (out / "edition.json").exists()


def test_runner_valid_edition_is_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The exit and summary line after publishing are P8's and P9's; only the file is P7's.
    argv, out, editions = runner(tmp_path, monkeypatch, [selected("a", 9), selected("b", 8)],
                                 [summary("a"), summary("b")])
    main(argv)
    assert files(editions) == ["2026-12-11.v1.json"]
    assert (editions / "2026-12-11.v1.json").read_bytes() == (out / "edition.json").read_bytes()
    edition = json.loads((out / "edition.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in edition["stories"]] == [sid("a"), sid("b")]
    assert edition["published_at"] == "2026-12-11T05:07:00+05:30"
