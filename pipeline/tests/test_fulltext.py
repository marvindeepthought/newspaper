"""P5: full text and thin check, from the issue's criteria and the contract in pipeline/fulltext.py.

Unit tests drive `fulltext.run` with a fake getter (no network: pytest blocks sockets) and
`fulltext.thin` directly; the git-bound test runs the CLI offline through the acceptance
scenario. All text is synthetic, written for these tests; none is fetched.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from pipeline import fetch, fulltext
from pipeline.ids import story_id
from pipeline.models import (
    Body,
    Cluster,
    ClusterOutput,
    FeedItem,
    FullTextOutput,
    RunContext,
    Selected,
    SelectOutput,
    Source,
    SourceText,
)
from tests.acceptance.pipeline.scenario import Scenario, Story

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 11, 5, 7, tzinfo=UTC)
HOST = "news.example.test"
VOCAB = "amber birch cobalt dune ember fjord glade heron iris juniper kelp lichen moss nectar opal".split()


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def page(text: str, extra: str = "") -> bytes:
    return f"<html><head>{extra}</head><body><p>{text}</p></body></html>".encode()


class FakeGet:
    """A Getter that answers from a table and records every call. Unknown URLs raise."""

    def __init__(self, routes: dict[str, fetch.Response | Exception]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
        self.calls.append((url, headers, timeout))
        answer = self.routes.get(url, ConnectionError(f"no route for {url}"))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def urls(self) -> list[str]:
        return [c[0] for c in self.calls]

    def page_calls(self) -> list[str]:
        return [u for u in self.urls() if not u.endswith("/robots.txt")]


def ok(body: bytes | str) -> fetch.Response:
    return fetch.Response(200, body.encode() if isinstance(body, str) else body)


ALLOW_ALL = ok("User-agent: *\nDisallow:\n")


def ctx(tmp_path: Path, *, offline: bool = False, pages: Path | None = None) -> RunContext:
    return RunContext(
        now=NOW,
        edition_date=date(2026, 12, 11),
        edition_version=1,
        feeds_dir=tmp_path / "feeds",
        replies_dir=(tmp_path / "replies") if offline else None,
        pages_dir=pages,
        out_dir=tmp_path / "out",
    )


def make(keys: list[str], *, rss_words: int = 30, host: str = HOST,
         extra_sources: dict[str, list[tuple[str, str]]] | None = None) -> tuple[SelectOutput, ClusterOutput]:
    """One selected story per key, its first source on `host`; extra_sources[key] adds
    (source name, RSS text) items after it."""
    base = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    stories, clusters = [], []
    for n, key in enumerate(keys):
        url = f"https://{host}/story/{key}"
        items = [FeedItem(source="Wire One", url=url, title=f"t {key}", description=words(rss_words, n),
                          published_at=base)]
        for m, (name, text) in enumerate((extra_sources or {}).get(key, [])):
            items.append(FeedItem(source=name, url=f"https://other{m}.example.test/{key}", title=f"t {key}",
                                  description=text, published_at=base + timedelta(minutes=m + 1)))
        sid = story_id(url)
        clusters.append(Cluster(id=sid, items=items))
        stories.append(Selected(cluster_id=sid, story_id=sid, topic="India", score=8, is_update=False,
                                sources=[Source(name=i.source, url=i.url) for i in items]))
    return SelectOutput(stories=stories), ClusterOutput(clusters=clusters)


def url_of(key: str, host: str = HOST) -> str:
    return f"https://{host}/story/{key}"


def robots_of(host: str = HOST) -> str:
    return f"https://{host}/robots.txt"


# --- robots.txt -------------------------------------------------------------------------------


def test_robots_disallow_means_no_page_request_and_rss_text_used(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    get = FakeGet({robots_of(): ok("User-agent: *\nDisallow: /story/\n"), url_of("a"): ok(page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [], "a disallowed page is never requested"
    assert get.urls() == [robots_of()]
    body = out.bodies[0]
    assert body.from_rss is True
    assert body.text == cl.clusters[0].items[0].description


def test_robots_disallow_for_our_user_agent_only(tmp_path: Path) -> None:
    agent = fetch.USER_AGENT.split("/")[0]
    sel, cl = make(["a"])
    get = FakeGet({robots_of(): ok(f"User-agent: {agent}\nDisallow: /\n\nUser-agent: *\nDisallow:\n"),
                   url_of("a"): ok(page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == []
    assert out.bodies[0].from_rss is True


def test_robots_allow_fetches_the_page_once_with_a_10s_timeout_and_plain_agent(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    text = words(80, 3)
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): ok(page(text))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [url_of("a")]
    assert fulltext.PAGE_TIMEOUT_S == 10.0
    for _url, headers, timeout in get.calls:
        assert timeout == 10.0
        assert headers.get("User-Agent") == fetch.USER_AGENT
    body = out.bodies[0]
    assert body.from_rss is False
    assert body.text == text
    assert body.sources == [SourceText(name="Wire One", url=url_of("a"), text=text, from_rss=False)]


def test_robots_is_requested_once_per_host(tmp_path: Path) -> None:
    sel, cl = make(["a", "b", "c"])
    get = FakeGet({robots_of(): ALLOW_ALL, **{url_of(k): ok(page(words(80))) for k in "abc"}})

    fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.urls().count(robots_of()) == 1
    assert sorted(get.page_calls()) == sorted(url_of(k) for k in "abc")


@pytest.mark.parametrize(
    ("answer", "allowed"),
    [
        (fetch.Response(404, b""), True),
        (fetch.Response(410, b""), True),
        (fetch.Response(401, b""), False),
        (fetch.Response(403, b""), False),
        (fetch.Response(500, b""), False),
        (fetch.Response(503, b""), False),
        (TimeoutError("robots timed out"), False),
    ],
)
def test_robots_status_rules(tmp_path: Path, answer: fetch.Response | Exception, allowed: bool) -> None:
    sel, cl = make(["a"])
    get = FakeGet({robots_of(): answer, url_of("a"): ok(page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.urls().count(robots_of()) == 1, "robots.txt is not retried"
    assert (get.page_calls() == [url_of("a")]) is allowed
    assert out.bodies[0].from_rss is (not allowed)


def test_oversized_robots_disallows(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    big = ok(b"# " + b"x" * (fulltext.MAX_ROBOTS_BYTES + 10) + b"\nUser-agent: *\nDisallow:\n")
    get = FakeGet({robots_of(): big, url_of("a"): ok(page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == []
    assert out.bodies[0].from_rss is True


# --- timeout, no retry, failures -----------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [TimeoutError("read timed out"), ConnectionError("reset"), fetch.Response(500, b""),
     fetch.Response(404, b""), fetch.Response(429, b"")],
)
def test_a_failed_page_is_not_retried_and_uses_rss(tmp_path: Path, answer: fetch.Response | Exception) -> None:
    sel, cl = make(["a"])
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): answer})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [url_of("a")], "one attempt, no retry"
    assert out.bodies[0].from_rss is True
    assert out.bodies[0].text == cl.clusters[0].items[0].description


def test_an_oversized_page_uses_rss(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    huge = page(words(80) + " " + "y" * (fulltext.MAX_PAGE_BYTES + 10))
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): ok(huge)})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert out.bodies[0].from_rss is True


# --- paywall --------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 402, 403])
def test_a_paywall_status_uses_rss(tmp_path: Path, status: int) -> None:
    sel, cl = make(["a"])
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): fetch.Response(status, page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert out.bodies[0].from_rss is True


def test_a_page_marked_not_free_uses_rss(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    ld = '<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>'
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): ok(page(words(80), ld))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert out.bodies[0].from_rss is True
    assert fulltext.paywalled(page(words(80), ld).decode()) is True
    assert fulltext.paywalled(page(words(80)).decode()) is False


def test_a_teaser_no_longer_than_the_rss_text_uses_rss(tmp_path: Path) -> None:
    sel, cl = make(["a"], rss_words=50)
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): ok(page(words(50, 9)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert out.bodies[0].from_rss is True
    assert out.bodies[0].text == cl.clusters[0].items[0].description


# --- the 20-page cap ---------------------------------------------------------------------------------


def test_at_most_20_pages_a_run(tmp_path: Path) -> None:
    assert fulltext.MAX_PAGES == 20
    keys = [f"s{i}" for i in range(20)]
    sel, cl = make(keys)
    get = FakeGet({robots_of(): ALLOW_ALL, **{url_of(k): ok(page(words(80))) for k in keys}})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert len(get.page_calls()) == 20
    assert len(out.bodies) == 20


def test_stories_past_the_page_cap_use_rss_with_no_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fulltext, "MAX_PAGES", 3)
    keys = [f"s{i}" for i in range(5)]
    sel, cl = make(keys)
    get = FakeGet({robots_of(): ALLOW_ALL, **{url_of(k): ok(page(words(80))) for k in keys}})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [url_of(k) for k in keys[:3]], "the first 3 in selected order"
    assert [b.from_rss for b in out.bodies] == [False, False, False, True, True]


def test_a_disallowed_page_does_not_use_up_the_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fulltext, "MAX_PAGES", 2)
    blocked = "blocked.example.test"
    sel_a, cl_a = make(["x"], host=blocked)
    sel_b, cl_b = make(["a", "b"])
    sel = SelectOutput(stories=sel_a.stories + sel_b.stories)
    cl = ClusterOutput(clusters=cl_a.clusters + cl_b.clusters)
    get = FakeGet({robots_of(blocked): ok("User-agent: *\nDisallow: /\n"), robots_of(): ALLOW_ALL,
                   url_of("a"): ok(page(words(80))), url_of("b"): ok(page(words(80)))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [url_of("a"), url_of("b")]
    assert [b.from_rss for b in out.bodies] == [True, False, False]


# --- offline -------------------------------------------------------------------------------------


def test_offline_never_calls_the_getter_and_reads_pages_dir(tmp_path: Path) -> None:
    sel, cl = make(["a", "b"])
    pages = tmp_path / "pages"
    pages.mkdir()
    text = words(70, 2)
    (pages / f"{sel.stories[0].story_id}.html").write_bytes(page(text))

    def no_network(url: str, headers: dict[str, str], timeout: float) -> fetch.Response:
        raise AssertionError(f"offline run requested {url}")

    out = fulltext.run(ctx(tmp_path, offline=True, pages=pages), sel, cl, no_network)

    assert out.bodies[0].from_rss is False and out.bodies[0].text == text
    assert out.bodies[1].from_rss is True, "no page file is a failed fetch"


def test_offline_without_pages_dir_uses_rss(tmp_path: Path) -> None:
    sel, cl = make(["a"])
    out = fulltext.run(ctx(tmp_path, offline=True), sel, cl)
    assert out.bodies[0].from_rss is True


# --- several sources ------------------------------------------------------------------------------


def test_one_page_per_story_other_sources_use_their_rss_text(tmp_path: Path) -> None:
    second = words(25, 5)
    sel, cl = make(["a"], extra_sources={"a": [("Wire Two", second)]})
    text = words(80, 1)
    get = FakeGet({robots_of(): ALLOW_ALL, url_of("a"): ok(page(text))})

    out = fulltext.run(ctx(tmp_path), sel, cl, get)

    assert get.page_calls() == [url_of("a")], "only the first source's page is fetched"
    body = out.bodies[0]
    assert [s.name for s in body.sources] == ["Wire One", "Wire Two"]
    assert [s.from_rss for s in body.sources] == [False, True]
    assert body.sources[1].text == second
    assert body.text == f"{text}\n\n{second}"
    assert body.from_rss is False


def test_bodies_follow_selected_order(tmp_path: Path) -> None:
    keys = ["c", "a", "b"]
    sel, cl = make(keys)
    out = fulltext.run(ctx(tmp_path, offline=True), sel, cl)
    assert [b.story_id for b in out.bodies] == [s.story_id for s in sel.stories]


# --- extraction ---------------------------------------------------------------------------------


def test_extract_text_keeps_paragraphs_drops_scripts_and_decodes_entities() -> None:
    html = (
        "<html><head><style>p {color: red}</style><script>var x = 'lantern';</script></head>"
        "<body><nav><p>Menu home</p></nav><p>Amber &amp; birch</p>"
        "<p>cobalt <b>dune</b></p><footer><p>Footer text</p></footer></body></html>"
    )
    assert fulltext.extract_text(html) == "Amber & birch\n\ncobalt dune"


def test_extract_text_prefers_the_article_element() -> None:
    html = "<body><p>Outside teaser</p><article><p>Inside one</p><p>Inside two</p></article></body>"
    assert fulltext.extract_text(html) == "Inside one\n\nInside two"


# --- thin check -------------------------------------------------------------------------------------


def bodies_for(sel: SelectOutput, counts: list[int]) -> FullTextOutput:
    out = []
    for s, n in zip(sel.stories, counts, strict=True):
        text = words(n)
        out.append(Body(story_id=s.story_id, text=text, from_rss=True,
                        sources=[SourceText(name="Wire One", url=s.sources[0].url, text=text, from_rss=True)]))
    return FullTextOutput(bodies=out)


def log_rows(c: RunContext) -> list[dict[str, object]]:
    path = c.out_dir / "log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_thin_check_skips_under_40_words_and_logs_each(tmp_path: Path) -> None:
    sel, _ = make(["a", "b", "c", "d"])
    c = ctx(tmp_path)

    out = fulltext.thin(c, sel, bodies_for(sel, [39, 40, 30, 120]))

    ids = [s.story_id for s in sel.stories]
    assert out.kept == [ids[1], ids[3]]
    assert out.thin == [ids[0], ids[2]]
    rows = [r for r in log_rows(c) if r["stage"] == "thin_check"]
    assert [r["id"] for r in rows] == [ids[0], ids[2]]
    for r in rows:
        assert r["kept"] is False
        assert r["decision"] == "thin_source"
        assert r["topic"] == "India" and r["score"] == 8
        assert set(r) == {"stage", "id", "topic", "score", "kept", "decision", "reason"}
    assert "39" in str(rows[0]["reason"]) and "30" in str(rows[1]["reason"])


def test_thin_check_counts_every_source_combined(tmp_path: Path) -> None:
    sel, _ = make(["a"])
    s = sel.stories[0]
    parts = [SourceText(name="Wire One", url=s.sources[0].url, text=words(20), from_rss=True),
             SourceText(name="Wire Two", url="https://other.example.test/a", text=words(20, 4), from_rss=True)]
    body = Body(story_id=s.story_id, text="\n\n".join(p.text for p in parts), from_rss=True, sources=parts)

    out = fulltext.thin(ctx(tmp_path), sel, FullTextOutput(bodies=[body]))

    assert out.kept == [s.story_id] and out.thin == []


def test_thin_check_a_story_with_no_body_is_thin(tmp_path: Path) -> None:
    sel, _ = make(["a"])
    out = fulltext.thin(ctx(tmp_path), sel, FullTextOutput(bodies=[]))
    assert out.thin == [sel.stories[0].story_id] and out.kept == []


# --- article text stays out of git --------------------------------------------------------------------

MARKER = "quillfeather"  # a made-up word that appears only in the synthetic page text


def test_article_text_is_written_only_to_the_artifact_folder(tmp_path: Path) -> None:
    page_text = " ".join([MARKER] * 5 + words(60).split())
    with_page = Story("with-page", topic="India", score=9, rss_words=30, page_text=page_text)
    others = [Story(f"other{i}", topic="World", score=8, rss_words=60) for i in range(5)]
    sc = Scenario(tmp_path, [with_page, *others]).write()

    r = sc.run("--kill-after", "thin_check")

    assert r.returncode == 9, r.describe()
    assert MARKER not in r.stdout and MARKER not in r.stderr, "never in a log message"
    # Everything bound for git: the run folder (data branch) and the editions folder.
    for root in (sc.out, sc.editions):
        for path in root.rglob("*"):
            if path.is_file():
                assert MARKER not in path.read_text(encoding="utf-8", errors="replace"), path
    artifact = tmp_path / "cwd" / "artifacts" / "2026-12-11" / "v1" / "full_text.json"
    assert artifact.exists(), "the run's artifact folder holds the full text"
    saved = FullTextOutput.model_validate_json(artifact.read_text(encoding="utf-8"))
    assert any(MARKER in b.text for b in saved.bodies)


def test_the_artifact_folder_is_git_ignored() -> None:
    lines = [line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert "/artifacts/" in lines or "artifacts/" in lines


def test_a_restart_reuses_the_saved_full_text(tmp_path: Path) -> None:
    page_text = words(70, 6)
    with_page = Story("with-page", topic="India", score=9, rss_words=30, page_text=page_text)
    others = [Story(f"other{i}", topic="World", score=8, rss_words=60) for i in range(5)]
    sc = Scenario(tmp_path, [with_page, *others]).write()
    assert sc.run("--kill-after", "full_text").returncode == 9
    (sc.pages / f"{with_page.id}.html").unlink()  # a refetch would now fall back to RSS

    r = sc.run("--kill-after", "thin_check")

    assert r.returncode == 9, r.describe()
    artifact = tmp_path / "cwd" / "artifacts" / "2026-12-11" / "v1" / "full_text.json"
    saved = FullTextOutput.model_validate_json(artifact.read_text(encoding="utf-8"))
    body = next(b for b in saved.bodies if b.story_id == with_page.id)
    assert body.from_rss is False and body.text == page_text
    assert not [row for row in sc.log("thin_check") if row["id"] == with_page.id]
