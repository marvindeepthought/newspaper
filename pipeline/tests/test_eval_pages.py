"""E1a red tests: blurbs fetched at run time and cached only in the run's artifact folder
(pipeline/eval/pages.py).

Criterion C2 (issue E1a): a label whose story URL no longer resolves is excluded and reported;
fetched text is cached only in the run's artifact. Every page here comes from a fake getter or a
synthetic offline file; nothing touches the network.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from pipeline import fetch, fulltext
from pipeline.eval import pages
from pipeline.eval.pages import CACHE_FILE, MAX_PAGES, Blurb, PageResponse, extract_blurb, fetch_blurbs, missing
from pipeline.score import DESCRIPTION_CHARS
from pipeline.tests import eval_synthetic as syn

ALLOWED = frozenset({syn.HOST})
ROBOTS_URL = f"https://{syn.HOST}/robots.txt"


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("the live page getter was built; tests pass a fake one")

    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)


class FakeWeb:
    """A fake `PageGetter`: robots.txt 404 (allow all) unless set; pages from `answers` by URL,
    else 200 with the row's synthetic page. Records every request."""

    def __init__(self, rows, answers=None, robots: PageResponse | Exception | None = None):
        self.names = {r.url: r.title.split()[2] for r in rows}  # "Invented headline <name> ..."
        self.answers = answers or {}
        self.robots = robots
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> PageResponse:
        self.calls.append((url, dict(headers), timeout))
        if url.endswith("/robots.txt"):
            if isinstance(self.robots, Exception):
                raise self.robots
            return self.robots or PageResponse(404, url, b"")
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, PageResponse):
            return answer
        return PageResponse(200, url, syn.page_html(self.names[url]).encode("utf-8"))

    def page_calls(self) -> list[str]:
        return [u for u, _h, _t in self.calls if not u.endswith("/robots.txt")]


def never(*_a: object) -> PageResponse:
    raise AssertionError("a request was made")


def cache_lines(artifacts: Path) -> list[dict]:
    return [json.loads(x) for x in (artifacts / CACHE_FILE).read_text(encoding="utf-8").splitlines() if x.strip()]


# --- extract_blurb ------------------------------------------------------------------------------------


def test_c2_blurb_prefers_og_description():
    html = ('<html><head><meta name="description" content="plain one">'
            '<meta name="twitter:description" content="tweet one">'
            '<meta property="og:description" content="open graph one"></head><body><p>body</p></body></html>')
    assert extract_blurb(html) == "open graph one"


def test_c2_blurb_falls_back_to_description_then_twitter():
    assert extract_blurb('<meta property="og:description" content="  "><meta name="description" content="plain">'
                         '<meta name="twitter:description" content="tweet">') == "plain"
    assert extract_blurb('<meta name="twitter:description" content="tweet"><p>body text</p>') == "tweet"


def test_c2_blurb_attributes_match_case_insensitively():
    assert extract_blurb('<META PROPERTY="OG:Description" CONTENT="shouty">') == "shouty"
    assert extract_blurb('<Meta Name="DESCRIPTION" Content="mixed">') == "mixed"


def test_c2_blurb_unescapes_entities_and_collapses_whitespace():
    assert extract_blurb('<meta property="og:description" content="Fish &amp; chips\n\t  at   noon">') == (
        "Fish & chips at noon")


def test_c2_blurb_truncated_to_description_chars():
    long = "x" * (DESCRIPTION_CHARS + 50)
    assert extract_blurb(f'<meta property="og:description" content="{long}">') == "x" * DESCRIPTION_CHARS


def test_c2_blurb_falls_back_to_extracted_text():
    para = " ".join(f"word{i}" for i in range(80))
    html = f"<html><body><article><p>{para}</p></article></body></html>"
    assert extract_blurb(html) == fulltext.extract_text(html)[:DESCRIPTION_CHARS]
    assert len(extract_blurb(html)) == DESCRIPTION_CHARS


def test_c2_blurb_empty_when_page_has_no_text():
    assert extract_blurb("<html><head><title>t</title></head><body><script>x()</script></body></html>") == ""


# --- online fetching: a URL that no longer resolves is missing ---------------------------------------


@pytest.mark.parametrize(("status", "reason"), [
    (404, "gone"), (410, "gone"),
    (401, "forbidden"), (402, "forbidden"), (403, "forbidden"),
    (500, "http_500"), (503, "http_503"), (429, "http_429"), (451, "http_451"),
])
def test_c2_unresolved_url_is_missing_with_reason_after_one_get(tmp_path: Path, status: int, reason: str):
    row, ok = syn.make_row("G1", "in"), syn.make_row("G2", "in")
    web = FakeWeb([row, ok], {row.url: PageResponse(status, row.url, b"nope")})
    got = fetch_blurbs([row, ok], ALLOWED, tmp_path / "art", get=web)
    assert got[row.id] == Blurb(label_id=row.id, ok=False, text=None, reason=reason)
    assert got[ok.id].ok is True and got[ok.id].text == syn.blurb_for("G2")
    assert web.page_calls().count(row.url) == 1  # one GET, no retry


def test_c2_transport_error_is_network(tmp_path: Path):
    row = syn.make_row("N1", "in")
    web = FakeWeb([row], {row.url: ConnectionError("synthetic reset")})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "network")
    assert web.page_calls().count(row.url) == 1


def test_c2_redirect_to_another_host_is_redirected(tmp_path: Path):
    row = syn.make_row("R1", "in")
    final = f"https://{syn.OTHER_HOST}/somewhere"
    web = FakeWeb([row], {row.url: PageResponse(200, final, syn.page_html("R1").encode())})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "redirected")


def test_c2_redirect_to_the_home_page_is_redirected(tmp_path: Path):
    row = syn.make_row("R2", "in")
    web = FakeWeb([row], {row.url: PageResponse(200, f"https://{syn.HOST}/", syn.page_html("R2").encode())})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "redirected")


def test_c2_redirect_within_the_host_to_a_story_is_fine(tmp_path: Path):
    row = syn.make_row("R3", "in")
    final = f"https://{syn.HOST}/stories/moved-r3"
    web = FakeWeb([row], {row.url: PageResponse(200, final, syn.page_html("R3").encode())})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert got[row.id].ok is True and got[row.id].text == syn.blurb_for("R3")


def test_c2_page_over_the_size_cap_is_too_large(tmp_path: Path):
    row = syn.make_row("L1", "in")
    cap = getattr(pages, "MAX_PAGE_BYTES", fulltext.MAX_PAGE_BYTES)
    body = syn.page_html("L1").encode()
    body += b" " * (cap + 1 - len(body))
    web = FakeWeb([row], {row.url: PageResponse(200, row.url, body)})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "too_large")


def test_c2_page_with_no_text_is_no_text(tmp_path: Path):
    row = syn.make_row("E1", "in")
    web = FakeWeb([row], {row.url: PageResponse(200, row.url, b"<html><body></body></html>")})
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "no_text")


def test_c2_host_not_in_the_feed_list_is_never_requested(tmp_path: Path):
    row = syn.make_row("H1", "in", host=syn.OTHER_HOST)
    web = FakeWeb([row])
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "host_not_allowed")
    assert web.calls == []


def test_c2_robots_disallow_means_no_page_request(tmp_path: Path):
    row = syn.make_row("B1", "in")
    web = FakeWeb([row], robots=PageResponse(200, ROBOTS_URL, b"User-agent: *\nDisallow: /\n"))
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", get=web)
    assert (got[row.id].ok, got[row.id].reason) == (False, "robots")
    assert web.page_calls() == []


def test_c2_robots_fetched_once_per_host_and_pages_use_page_headers(tmp_path: Path):
    rows = [syn.make_row(f"P{i}", "in") for i in range(1, 4)]
    web = FakeWeb(rows)
    got = fetch_blurbs(rows, ALLOWED, tmp_path / "art", get=web)
    assert all(b.ok for b in got.values())
    assert [u for u, _h, _t in web.calls if u.endswith("/robots.txt")] == [ROBOTS_URL]
    for url, headers, timeout in web.calls:
        if not url.endswith("/robots.txt"):
            assert headers == fulltext.PAGE_HEADERS
            assert timeout == fulltext.PAGE_TIMEOUT_S == 10.0


def test_c2_pages_past_the_request_cap_are_page_cap(tmp_path: Path):
    rows = [syn.make_row(f"C{i}", "in") for i in range(MAX_PAGES + 1)]
    web = FakeWeb(rows)
    got = fetch_blurbs(rows, ALLOWED, tmp_path / "art", get=web)
    assert len(web.page_calls()) == MAX_PAGES
    last = max(r.id for r in rows)  # labels are fetched in id order
    assert (got[last].ok, got[last].reason) == (False, "page_cap")
    assert sum(1 for b in got.values() if b.ok) == MAX_PAGES


def test_c2_missing_lists_id_and_reason_sorted_by_id():
    blurbs = [
        Blurb(label_id="bbbbbbbbbbbb", ok=False, text=None, reason="gone"),
        Blurb(label_id="cccccccccccc", ok=True, text="t", reason=None),
        Blurb(label_id="aaaaaaaaaaaa", ok=False, text=None, reason="robots"),
    ]
    assert missing(blurbs) == [("aaaaaaaaaaaa", "robots"), ("bbbbbbbbbbbb", "gone")]


# --- offline pages ------------------------------------------------------------------------------


def test_c2_offline_no_page_file_is_missing_and_nothing_requested(tmp_path: Path):
    have, lack = syn.make_row("F1", "in"), syn.make_row("F2", "out")
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    (pages_dir / f"{have.id}.html").write_text(syn.page_html("F1"), encoding="utf-8")
    got = fetch_blurbs([have, lack], ALLOWED, tmp_path / "art", pages_dir=pages_dir, get=never)
    assert got[have.id] == Blurb(label_id=have.id, ok=True, text=syn.blurb_for("F1"), reason=None)
    assert (got[lack.id].ok, got[lack.id].reason) == (False, "no_page_file")


def test_c2_offline_host_check_still_applies(tmp_path: Path):
    row = syn.make_row("F3", "in", host=syn.OTHER_HOST)
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    (pages_dir / f"{row.id}.html").write_text(syn.page_html("F3"), encoding="utf-8")
    got = fetch_blurbs([row], ALLOWED, tmp_path / "art", pages_dir=pages_dir, get=never)
    assert (got[row.id].ok, got[row.id].reason) == (False, "host_not_allowed")


# --- the cache: only in the run's artifact folder ----------------------------------------------------


def test_c2_each_outcome_is_cached_in_the_artifacts_pages_jsonl(tmp_path: Path):
    ok, gone = syn.make_row("K1", "in"), syn.make_row("K2", "in")
    web = FakeWeb([ok, gone], {gone.url: PageResponse(404, gone.url, b"")})
    art = tmp_path / "art"
    fetch_blurbs([ok, gone], ALLOWED, art, get=web)
    lines = {line["id"]: line for line in cache_lines(art)}
    assert set(lines) == {ok.id, gone.id}
    assert all(set(line) == {"id", "status", "reason", "blurb"} for line in lines.values())
    assert lines[ok.id]["blurb"] == syn.blurb_for("K1")
    assert lines[gone.id]["blurb"] is None and lines[gone.id]["reason"] == "gone"


def test_c2_cache_is_reused_and_nothing_is_requested_again(tmp_path: Path):
    rows = [syn.make_row("K3", "in"), syn.make_row("K4", "out")]
    web = FakeWeb(rows, {rows[1].url: PageResponse(410, rows[1].url, b"")})
    art = tmp_path / "art"
    first = fetch_blurbs(rows, ALLOWED, art, get=web)
    again = fetch_blurbs(rows, ALLOWED, art, get=never)
    assert again == first
    assert len(cache_lines(art)) == 2  # nothing appended for labels already there


def test_c2_cache_wins_over_offline_pages(tmp_path: Path):
    row = syn.make_row("K5", "in")
    art = tmp_path / "art"
    fetch_blurbs([row], ALLOWED, art, get=FakeWeb([row], {row.url: PageResponse(404, row.url, b"")}))
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    (pages_dir / f"{row.id}.html").write_text(syn.page_html("K5"), encoding="utf-8")
    got = fetch_blurbs([row], ALLOWED, art, pages_dir=pages_dir, get=never)
    assert (got[row.id].ok, got[row.id].reason) == (False, "gone")


def test_c2_raw_html_and_blurbs_are_written_only_to_the_cache(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    rows = [syn.make_row("W1", "in"), syn.make_row("W2", "must")]
    art = tmp_path / "art"
    fetch_blurbs(rows, ALLOWED, art, get=FakeWeb(rows))
    assert syn.files_containing(tmp_path, syn.RAW_MARK) == []
    assert syn.files_containing(tmp_path, syn.BLURB_MARK) == [art / CACHE_FILE]
    assert syn.BLURB_MARK not in caplog.text
    assert syn.RAW_MARK not in caplog.text
