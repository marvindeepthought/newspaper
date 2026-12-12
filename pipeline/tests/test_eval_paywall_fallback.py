"""E1b and E3 fix red tests: a paywalled page falls back to its blurb; E3 calibrates on all four hosts.

Written from the 🆕 lines marked "pending his card, 11 Dec" in pipeline/README.md ("Summary
faithfulness eval (E1b)", "Inputs"; "Result file"; and "Judge calibration (E3)", "Which 20
summaries", the bundle's `manifest.json`, "Decisions" 4, "Known gaps"), and the public interfaces
of pipeline/eval/faithfulness.py and calibration.py. Never from an implementation.

The problem (verified on 33 real pages, 11 Dec): The Hindu marks every article
`"isAccessibleForFree": false`, so both evals counted every Hindu page as `paywalled` missing.
The fix mirrors the daily run's rule (Locked 3 Dec: full text for kept stories, RSS text if
paywalled): the labels hold no RSS text, so a paywalled page's own meta description, the blurb,
is the story's one source, marked `from_rss` true, for the summary, the code check and the judge.

Criteria (the open card's recommended option; it may change):
  A  E3: `calibration.HOSTS` = every dev-half article host in config/sources.yaml (The Hindu,
     Mint, `www.bbc.co.uk`, `arstechnica.com`). Tests `test_a_*` (and the changed
     `test_reading_hosts_are_every_dev_half_article_host` in test_eval_calibration.py).
  B  Both evals: a paywalled page with a usable blurb is summarised and judged from that blurb
     (`from_rss` true); with no blurb it stays missing, `paywalled`; results count `from_blurb`
     stories apart; no blurb or page text in any output. Tests `test_b_*`.
Owner readings still open (isolated in `test_reading_*`):
  R1 a blurb under `fulltext.THIN_WORDS` (40) words is `thin_source`, as production's thin check
     on RSS text (so a short blurb rescues nothing).
  R2 the blurb is the whole meta description, not cut to `pages.DESCRIPTION_CHARS`.

Every input is synthetic: invented labels on `.test` hosts, invented page text and blurbs, and
hand-written replies in each test's tmp folder. No paid API and no network: sockets are disabled
for the session (pyproject.toml), and `_offline` makes building a live transport or getter fail.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import pytest

from pipeline import fetch, fulltext, meter, score
from pipeline.eval import calibration, faithfulness
from pipeline.eval import pages as pages_mod
from pipeline.eval.split import LabelRow
from pipeline.models import SourceText
from pipeline.tests import eval_synthetic as syn
from pipeline.tests import test_eval_calibration as cal
from pipeline.tests import test_eval_faithfulness as fa

GIT_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"

BLURB_MARK = "marigoldblurbsource"  # only in the meta descriptions of paywalled pages
TEASER_MARK = "tollgateteasermark"  # only in the body (the paywall teaser) of paywalled pages

IMPORTED_HOSTS: tuple[str, ...] = tuple(calibration.HOSTS)  # as imported, before any test patches it
REAL_HOSTS = {"www.thehindu.com", "www.livemint.com", "www.bbc.co.uk", "arstechnica.com"}

# Four synthetic hosts stand in for the four real ones (README: tests monkeypatch calibration.HOSTS).
FOUR_HOSTS: tuple[str, ...] = (syn.HOST, cal.SECOND_HOST, "third.synthetic.test", "fourth.synthetic.test")
HINDU_LIKE = "third.synthetic.test"  # every page on it is marked not free, with a blurb
PREFIXES = {syn.HOST: "p", cal.SECOND_HOST: "q", "third.synthetic.test": "r", "fourth.synthetic.test": "t"}


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live model transport and no live page getter can be built in these tests."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; these tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.setattr(pages_mod, "_live_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_SHA", GIT_SHA)


# --- synthetic paywalled pages ---------------------------------------------------------------------


def blurb_text(tag: str) -> str:
    """A Hindu-like meta description: lower case, holds the summaries' only number (42), 56 words
    and well over 200 characters (so a cut to DESCRIPTION_CHARS would show)."""
    return (f"{BLURB_MARK} {tag} the quillmoor lantern council said that 42 lanterns would be lit along the river "
            "walk this winter and that it did not approve a new tax for the fair, though officials said the plan "
            "may still change if the weather turns, residents near the old mill asked for quieter evenings, and "
            "traders welcomed the decision while neighbours worried about crowds in the narrow lanes.")


SHORT_BLURB = f"{BLURB_MARK} a short note on the lantern fair by the river"  # 11 words, under THIN_WORDS

TEASER = (f"{TEASER_MARK} subscribe to keep reading this story about the lantern fair, the council and the "
          "river walk, with our full coverage of every evening of the season, our reporters on the ground and "
          "the views of residents, traders and visitors who came to see the lanterns along the old water front.")

assert fulltext.word_count(blurb_text("x")) >= fulltext.THIN_WORDS
assert len(blurb_text("x")) > score.DESCRIPTION_CHARS  # the score stage's cut (README: never applied here)
assert fulltext.word_count(SHORT_BLURB) < fulltext.THIN_WORDS
assert fulltext.word_count(TEASER) >= fulltext.THIN_WORDS  # a teaser that would pass as page text if used


def paywalled_page(tag: str, meta: str = "og", blurb: str | None = None) -> str:
    """A page marked not free (schema.org), its body only a teaser. `meta`: `og`, `name`, `twitter`,
    `empty` (the tag with empty content) or `none`."""
    text = blurb_text(tag) if blurb is None else blurb
    head = {
        "og": f'<meta property="og:description" content="{text}">',
        "name": f'<meta name="description" content="{text}">',
        "twitter": f'<meta name="twitter:description" content="{text}">',
        "empty": '<meta property="og:description" content="">',
        "none": "",
    }[meta]
    ld = '<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>'
    return (f"<html><head><title>x</title>{ld}{head}</head>"
            f"<body><article><p>{TEASER}</p></article></body></html>")


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def from_rss(pt: object) -> object:
    return getattr(pt, "from_rss", "<no from_rss attribute>")


def dumped_text(dump: Path, name: str) -> str:
    found = sorted(dump.rglob(f"{name}.json"))
    assert len(found) == 1, f"expected one dumped request {name}.json, found {[p.name for p in found]}"
    return found[0].read_text(encoding="utf-8")


# =====================================================================================================
# B, unit: faithfulness.page_text and story_for
# =====================================================================================================


def test_b_page_text_paywalled_page_with_a_blurb_is_ok_from_the_blurb():
    got = faithfulness.page_text("lbl", paywalled_page("unit"))
    assert (got.status, got.reason) == ("ok", None)
    assert got.text == blurb_text("unit")
    assert from_rss(got) is True


def test_b_page_text_blurb_never_uses_the_paywall_teaser():
    got = faithfulness.page_text("lbl", paywalled_page("unit"))
    assert got.status == "ok"
    assert got.text is not None and TEASER_MARK not in got.text, "the paywall teaser was used as the source"


@pytest.mark.parametrize("meta", ["name", "twitter"])
def test_b_page_text_reads_the_other_meta_descriptions_as_pages_does(meta: str):
    got = faithfulness.page_text("lbl", paywalled_page("unit", meta=meta))
    assert (got.status, got.text, from_rss(got)) == ("ok", blurb_text("unit"), True)


def test_b_page_text_paywalled_without_a_blurb_stays_missing_paywalled():
    got = faithfulness.page_text("lbl", paywalled_page("unit", meta="none"))
    assert (got.status, got.reason, got.text) == ("missing", "paywalled", None)
    assert from_rss(got) is False


def test_b_page_text_paywalled_with_an_empty_meta_is_paywalled_not_the_teaser():
    # extract_blurb would fall back to the start of the page text (the teaser): never here
    got = faithfulness.page_text("lbl", paywalled_page("unit", meta="empty"))
    assert (got.status, got.reason, got.text) == ("missing", "paywalled", None)
    assert from_rss(got) is False


def test_b_page_text_free_page_with_a_meta_description_still_uses_the_page_text():
    html = syn.page_html("unit")  # free page: an og:description and a body paragraph
    html = html.replace("</p>", " " + " ".join(["walk"] * 45) + "</p>")  # over THIN_WORDS
    got = faithfulness.page_text("lbl", html)
    assert (got.status, got.text) == ("ok", fulltext.extract_text(html))
    assert from_rss(got) is False


def test_reading_paywalled_blurb_under_thin_words_is_thin_source():
    got = faithfulness.page_text("lbl", paywalled_page("unit", blurb=SHORT_BLURB))
    assert (got.status, got.reason, got.text) == ("missing", "thin_source", None)


def test_reading_blurb_is_the_whole_meta_description_not_cut_to_description_chars():
    got = faithfulness.page_text("lbl", paywalled_page("unit"))
    assert got.text == blurb_text("unit")
    assert got.text is not None and len(got.text) > score.DESCRIPTION_CHARS


def test_b_story_for_a_blurb_marks_the_body_and_its_source_from_rss():
    row = syn.make_row("unitrow", "in")
    text = blurb_text("unitrow")
    story_for = cast(Any, faithfulness.story_for)
    _selected, body = story_for(row, text, from_rss=True)
    assert body.from_rss is True
    assert body.text == text
    assert body.sources == [SourceText(name=row.source, url=row.url, text=text, from_rss=True)]


def test_b_story_for_default_is_still_page_text():
    row = syn.make_row("unitrow", "in")
    _selected, body = faithfulness.story_for(row, "page text")
    assert body.from_rss is False and body.sources[0].from_rss is False


# =====================================================================================================
# B, the summaries eval (E1b) through the CLI
# =====================================================================================================


def summaries_scenario(root: Path, n: int, *, blurb: Sequence[str] = (), no_blurb: Sequence[str] = ()) -> fa.Scenario:
    """`n` held-out labels; the names in `blurb` get a paywalled page with a blurb, those in
    `no_blurb` a paywalled page with none. Clean recorded replies for every label."""
    sc = fa.build(root, n)
    for name in blurb:
        (sc.pages / f"{sc.row(name).id}.html").write_text(paywalled_page(name), encoding="utf-8")
    for name in no_blurb:
        (sc.pages / f"{sc.row(name).id}.html").write_text(paywalled_page(name, meta="none"), encoding="utf-8")
    sc.write_clean(list(sc.by_name))
    return sc


def ordered(sc: fa.Scenario, which: Sequence[str]) -> list[str]:
    return [sc.sid(n) for n in sorted(which, key=lambda n: sc.row(n).id)]


def test_b_summaries_paywalled_page_with_a_blurb_is_summarised_and_judged(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 3, blurb=["haa"])
    code, out = fa.run_cli(sc, capsys)
    _path, result = syn.read_result(sc.results)
    assert result["missing"] == [], result["missing"]
    assert result["counts"] == {"labels": 3, "missing": 0, "summarised": 3, "judged": 3, "unjudged": 0}
    judged = {json.loads(x)["story_id"] for x in (sc.out / "judge.jsonl").read_text(encoding="utf-8").splitlines()
              if x.strip()}
    assert sc.sid("haa") in judged
    assert code == faithfulness.EXIT_BAR_FAILED, out  # 3 judged, under 36


def test_b_summaries_requests_carry_the_blurb_as_the_source(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 3, blurb=["haa"])
    dump = tmp_path / "dumps"
    fa.run_cli(sc, capsys, "--dump-requests", str(dump))
    for stage in ("summarise", "judge"):
        text = dumped_text(dump, f"{stage}-{sc.sid('haa')}")
        assert BLURB_MARK in text, f"the {stage} request does not carry the blurb"
        assert TEASER_MARK not in text, f"the {stage} request carries the paywall teaser"
        assert fa.SOURCE_MARK not in text
    # the free pages are unchanged: their page text, never a blurb
    for stage in ("summarise", "judge"):
        text = dumped_text(dump, f"{stage}-{sc.sid('hab')}")
        assert fa.SOURCE_MARK in text and BLURB_MARK not in text


def test_b_summaries_texts_cache_marks_the_blurb_from_rss(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 3, blurb=["haa"], no_blurb=["hab"])
    fa.run_cli(sc, capsys)
    lines = [json.loads(x) for x in (sc.artifacts / faithfulness.TEXTS_FILE).read_text(encoding="utf-8").splitlines()
             if x.strip()]
    by_id = {line["id"]: line for line in lines}
    assert by_id[sc.row("haa").id] == {"id": sc.row("haa").id, "status": "ok", "reason": None,
                                       "text": blurb_text("haa"), "from_rss": True}
    assert by_id[sc.row("hab").id] == {"id": sc.row("hab").id, "status": "missing", "reason": "paywalled",
                                       "text": None, "from_rss": False}
    assert by_id[sc.row("hac").id]["from_rss"] is False


def test_b_summaries_counts_from_blurb_stories_apart(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 5, blurb=["haa", "hac"], no_blurb=["hae"])
    fa.run_cli(sc, capsys)
    _path, result = syn.read_result(sc.results)
    assert result.get("from_blurb") == {"summarised": 2, "judged": 2, "story_ids": ordered(sc, ["haa", "hac"])}
    assert result["counts"] == {"labels": 5, "missing": 1, "summarised": 4, "judged": 4, "unjudged": 0}


def test_b_summaries_from_blurb_is_zero_with_no_blurb_story(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 2)
    fa.run_cli(sc, capsys)
    _path, result = syn.read_result(sc.results)
    assert result.get("from_blurb") == {"summarised": 0, "judged": 0, "story_ids": []}


def test_b_summaries_paywalled_without_a_blurb_stays_missing_and_is_never_requested(tmp_path: Path, capsys):
    sc = summaries_scenario(tmp_path, 3, blurb=["haa"], no_blurb=["hab"])
    dump = tmp_path / "dumps"
    fa.run_cli(sc, capsys, "--dump-requests", str(dump))
    _path, result = syn.read_result(sc.results)
    assert result["missing"] == [{"id": sc.row("hab").id, "reason": "paywalled"}]
    names = {p.stem for p in dump.rglob("*.json")}
    assert not any(sc.sid("hab") in n for n in names), "a paywalled page with no blurb was summarised or judged"
    assert f"summarise-{sc.sid('haa')}" in names


def test_reading_36_judged_counts_blurb_stories_and_passes(tmp_path: Path, capsys):
    # the bar is at least 36 judged (Kirushanth's card, 11 Dec, "Match production, judge at least 36"; was 60)
    # 61 held out, 21 of them Hindu-like (paywalled, with a blurb): all 61 judged
    sc = summaries_scenario(tmp_path, 61, blurb=fa.names("h", 61)[::3])
    code, out = fa.run_cli(sc, capsys)
    path, result = syn.read_result(sc.results)
    assert result["counts"] == {"labels": 61, "missing": 0, "summarised": 61, "judged": 61, "unjudged": 0}
    assert cast("dict[str, Any]", result.get("from_blurb") or {}).get("judged") == 21
    b = fa.bar(result, "judged_summaries")
    assert (b["bar"], b["value"], b["status"]) == (36, 61, "pass")
    assert code == faithfulness.EXIT_PASS, out
    assert out == f"pass {path}\n"


def test_b_36_judged_fails_when_paywalled_pages_have_no_blurb(tmp_path: Path, capsys):
    # 26 of 61 paywalled with no blurb: 35 judged, one under the bar of 36 (his card, 11 Dec)
    every = fa.names("h", 61)
    sc = summaries_scenario(tmp_path, 61, blurb=every[26:45], no_blurb=every[:26])
    code, out = fa.run_cli(sc, capsys)
    _path, result = syn.read_result(sc.results)
    assert result["counts"]["judged"] == 35
    assert cast("dict[str, Any]", result.get("from_blurb") or {}).get("judged") == 19
    b = fa.bar(result, "judged_summaries")
    assert (b["bar"], b["value"], b["status"]) == (36, 35, "fail")
    assert code == faithfulness.EXIT_BAR_FAILED, out


def test_b_36_judged_passes_with_25_paywalled_pages_without_a_blurb(tmp_path: Path, capsys):
    # 25 of 61 missing (as the Hindu's thin pages are in production): 36 judged, exactly the bar
    every = fa.names("h", 61)
    sc = summaries_scenario(tmp_path, 61, blurb=every[25:44], no_blurb=every[:25])
    code, out = fa.run_cli(sc, capsys)
    path, result = syn.read_result(sc.results)
    assert result["counts"]["judged"] == 36
    b = fa.bar(result, "judged_summaries")
    assert (b["bar"], b["value"], b["status"]) == (36, 36, "pass")
    assert code == faithfulness.EXIT_PASS, out
    assert out == f"pass {path}\n"


def test_b_summaries_blurb_never_reaches_out_results_stdout_or_logs(tmp_path: Path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    sc = summaries_scenario(tmp_path, 3, blurb=["haa"])
    dump = tmp_path / "dumps"
    _code, stdout = fa.run_cli(sc, capsys, "--dump-requests", str(dump))
    holders = syn.files_containing(sc.root, BLURB_MARK, skip=[sc.pages, dump])
    assert holders == [sc.artifacts / faithfulness.TEXTS_FILE], f"blurb text outside the cache: {holders}"
    assert syn.files_containing(sc.root, TEASER_MARK, skip=[sc.pages]) == []
    assert BLURB_MARK not in stdout and BLURB_MARK not in caplog.text
    _path, result = syn.read_result(sc.results)
    text = json.dumps(result)
    assert BLURB_MARK not in text and TEASER_MARK not in text


# =====================================================================================================
# A and B, the calibration (E3)
# =====================================================================================================


@pytest.fixture
def four_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calibration, "HOSTS", FOUR_HOSTS)


def write_four_sources(path: Path) -> None:
    lines = ["feeds:"]
    for k, host in enumerate(FOUR_HOSTS):
        lines.append(f'  - {{name: Wire {k}, topic: india, url: "https://{host}/feed.rss"}}')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def host_of(row: LabelRow) -> str:
    return urlsplit(row.url).hostname or ""


def build_four(root: Path, per_host: int = 6, *, no_blurb: Sequence[str] = ()) -> cal.Cal:
    """`per_host` dev labels on each of the four synthetic hosts (prefixes p, q, r, t), plus 4
    held-out labels on syn.HOST. Every page on HINDU_LIKE is paywalled with a blurb (names in
    `no_blurb`: paywalled with none); the others are free full pages. Clean replies for all."""
    (root / "inputs").mkdir(parents=True)
    by_name: dict[str, LabelRow] = {}
    for host in FOUR_HOSTS:
        for name in cal.names(PREFIXES[host], per_host):
            by_name[name] = syn.make_row(name, "in", host=host)
    for name in cal.names("h", 4):
        by_name[name] = syn.make_row(name, "in")
    sc = cal.Cal(root=root, by_name=by_name,
                 heldout=[r for n, r in by_name.items() if n.startswith("h")],
                 dev=[r for n, r in by_name.items() if not n.startswith("h")], second=[])
    write_four_sources(sc.sources)
    syn.write_labels(sc.labels, list(by_name.values()))
    syn.write_manifest(sc.manifest, sc.heldout)
    sc.bars.write_text(syn.BARS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    sc.pages.mkdir()
    sc.replies.mkdir()
    for name, row in by_name.items():
        if host_of(row) == HINDU_LIKE:
            meta = "none" if name in no_blurb else "og"
            (sc.pages / f"{row.id}.html").write_text(paywalled_page(name, meta=meta), encoding="utf-8")
        else:
            sc.write_page(name)
        sc.write_summarise(name)
        sc.write_judge(name)
    return sc


def blurb_names(sc: cal.Cal) -> list[str]:
    return [n for n, r in sc.by_name.items() if host_of(r) == HINDU_LIKE]


def bundle_all_hosts(sc: cal.Cal, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, dict[str, Any]]:
    code, out = cal.run(sc.bundle_argv(hosts=None), capsys)  # no --hosts: every host in calibration.HOSTS
    assert (sc.bundle / "manifest.json").exists(), out
    return code, out, cal.bundle_manifest(sc)


def test_reading_a_hosts_as_imported_are_every_dev_half_article_host():
    assert set(IMPORTED_HOSTS) == REAL_HOSTS
    assert len(IMPORTED_HOSTS) == 4


def test_a_pick_rows_under_the_real_hosts_takes_all_four_and_nothing_else():
    hosts = ("www.thehindu.com", "www.livemint.com", "www.bbc.co.uk", "arstechnica.com", "other.synthetic.test")
    rows = [syn.make_row(f"hostrow{cal.names('', i + 1)[-1]}", "in", host=h) for i, h in enumerate(hosts)]
    got = calibration.pick_rows(rows, frozenset(), IMPORTED_HOSTS)
    assert sorted(r.id for r in got) == sorted(r.id for r in rows[:4])


def test_a_bundle_picks_rows_across_all_four_hosts_per_hosts(tmp_path: Path, capsys, four_hosts):
    sc = build_four(tmp_path)
    code, out, m = bundle_all_hosts(sc, capsys)
    assert code == cal.EXIT_PASS, out
    assert m["complete"] is True
    assert set(m["hosts"]) == set(FOUR_HOSTS)
    item_hosts = {host_of(sc.row(sc.name_of(it["label_id"]))) for it in m["items"]}
    assert item_hosts == set(FOUR_HOSTS), f"bundle items span only {sorted(item_hosts)}"
    assert len(m["items"]) == calibration.BUNDLE_COUNT


def test_a_bundle_items_follow_label_id_order_across_hosts(tmp_path: Path, capsys, four_hosts):
    sc = build_four(tmp_path)
    _code, out, m = bundle_all_hosts(sc, capsys)
    expected = [r.id for r in sorted(sc.dev, key=lambda r: r.id)][:calibration.BUNDLE_COUNT]
    assert [it["label_id"] for it in m["items"]] == expected, out


def test_b_bundle_blurb_item_hashes_the_blurb_and_is_listed_from_blurb(tmp_path: Path, capsys, four_hosts):
    sc = build_four(tmp_path)
    _code, out, m = bundle_all_hosts(sc, capsys)
    by_label = {it["label_id"]: it for it in m["items"]}
    in_bundle = [n for n in blurb_names(sc) if sc.row(n).id in by_label]
    assert in_bundle, f"no blurb item in the bundle: {out}"
    for name in in_bundle:
        it = by_label[sc.row(name).id]
        assert it["text_sha256"] == sha_bytes(blurb_text(name).encode("utf-8")), name
        assert it["text_words"] == len(blurb_text(name).split()), name
    assert m.get("from_blurb") == [it["story_id"] for it in m["items"] if sc.name_of(it["label_id"]) in in_bundle]
    assert not any(x["reason"] == "paywalled" for x in m["missing"])


def test_b_bundle_paywalled_without_a_blurb_is_missing_paywalled(tmp_path: Path, capsys, four_hosts):
    skip = cal.names(PREFIXES[HINDU_LIKE], 1)[0]
    sc = build_four(tmp_path, no_blurb=[skip])
    _code, out, m = bundle_all_hosts(sc, capsys)
    assert {"id": sc.row(skip).id, "reason": "paywalled"} in m["missing"], out
    assert sc.row(skip).id not in {it["label_id"] for it in m["items"]}
    assert sc.sid(skip) not in (m.get("from_blurb") or [])
    assert not any(sc.sid(skip) in n for n in sc.dumped()), "a paywalled page with no blurb was requested"
    assert m.get("from_blurb"), "the other blurb pages should still be items"


def test_b_desk_blurb_item_shows_the_blurb_as_source_text_and_its_hash_matches(tmp_path: Path, capsys,
                                                                               four_hosts):
    sc = build_four(tmp_path)
    code, out, m = bundle_all_hosts(sc, capsys)
    assert code == cal.EXIT_PASS, out
    code, out = cal.run(sc.desk_argv(), capsys)
    assert code == cal.EXIT_PASS, out
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    hashes = {it["story_id"]: it["text_sha256"] for it in m["items"]}
    blurb_sids = {sc.sid(n): n for n in blurb_names(sc)}
    shown = [it for it in seed["items"] if it["story_id"] in blurb_sids]
    assert shown, "no blurb item reached the seed"
    for it in shown:
        name = blurb_sids[it["story_id"]]
        assert it["source_text"] == blurb_text(name)
        assert TEASER_MARK not in it["source_text"]
        assert sha_bytes(it["source_text"].encode("utf-8")) == hashes[it["story_id"]]


def test_b_bundle_and_out_hold_no_blurb_or_page_text(tmp_path: Path, capsys, four_hosts):
    sc = build_four(tmp_path)
    _code, out, m = bundle_all_hosts(sc, capsys)
    assert m.get("from_blurb"), f"no blurb item, so nothing is checked: {out}"
    for mark in (BLURB_MARK, TEASER_MARK, cal.SOURCE_MARK, cal.MIDDLE_MARK):
        assert syn.files_containing(sc.bundle, mark) == [], mark
        assert syn.files_containing(sc.out, mark) == [], mark
        assert mark not in out
    for name in blurb_names(sc):
        for window in cal.windows(blurb_text(name)):
            phrase = " ".join(window).encode("utf-8")
            for path in sc.bundle.iterdir():
                assert phrase not in path.read_bytes(), (path.name, name)


def test_b_import_committed_files_hold_no_blurb_or_page_text(tmp_path: Path, capsys, four_hosts):
    sc = build_four(tmp_path)
    code, out, m = bundle_all_hosts(sc, capsys)
    assert code == cal.EXIT_PASS and m.get("from_blurb"), out
    code, out = cal.run(sc.desk_argv(), capsys)
    assert code == cal.EXIT_PASS, out
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    cal.write_answers(sc, cal.all_pass_answers(seed))
    code, out = cal.run(sc.import_argv(), capsys)
    assert code == cal.EXIT_PASS, out
    for path in (sc.grades_out, sc.verdicts_out):
        data = path.read_bytes()
        for mark in (BLURB_MARK, TEASER_MARK, cal.SOURCE_MARK, cal.MIDDLE_MARK):
            assert mark.encode("utf-8") not in data, (path.name, mark)
    graded = {json.loads(x)["story_id"] for x in sc.grades_out.read_text(encoding="utf-8").splitlines() if x.strip()}
    assert graded & {sc.sid(n) for n in blurb_names(sc)}, "no blurb item was graded"

