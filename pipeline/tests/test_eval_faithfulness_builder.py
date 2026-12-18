"""E1b builder tests: the parts of the summary faithfulness eval the CLI tests can't reach.

Unit tests of the code check's word rules, `judge.parse_reply`'s consistency rules, `judge.count`,
`bars.check_summaries`, the page-text cache, online fetching through `fetch_texts`' getter seam,
the result's `cost.by_stage`, the judge.jsonl resume state, `check_resume`'s matching rule, and
summarise's new `model` and `prompt_version` arguments. Synthetic data only: `.test` hosts,
invented text, no network and no paid API (pipeline/README.md, "Summary faithfulness eval (E1b)",
"Where the tests live").
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pipeline import llm, meter, summarise
from pipeline.eval import bars as bars_mod
from pipeline.eval import faithfulness, judge
from pipeline.eval import pages as pages_mod
from pipeline.eval.bars import KEYS, load_bars
from pipeline.eval.pages import PageResponse
from pipeline.eval.split import LabelRow
from pipeline.ids import story_id
from pipeline.models import Body, Selected, Source, SourceText, Summary
from pipeline.tests import eval_synthetic as syn

SCHEMA = llm.load_schema(judge.REPLY_SCHEMA)
MARK = "tessellatebuildermark"  # only in synthetic page text and claims; never in a message
ALL_KINDS = ("invented_fact", "wrong_detail", "outside_knowledge", "flipped_negation", "false_certainty",
             "dropped_caveat", "dropped_side", "misattribution", "other")


def body(text: str, sid: str = "sid0") -> Body:
    return Body(story_id=sid, text=text, from_rss=False,
                sources=[SourceText(name=syn.SOURCE, url=syn.url_for("unit"), text=text, from_rss=False)])


def summ(headline: str, text: str = "the fair opened.", why: str | None = None) -> Summary:
    return Summary(story_id="sid0", headline=headline, summary=text, why=why)


# --- the code check: names and dates -----------------------------------------------------------------


def test_code_check_hyphenated_source_word_supports_its_parts():
    got = faithfulness.code_check(summ("Quillmoor traders cheer"), body("the quillmoor-based traders cheered."))
    assert got.unsupported_names == ()


def test_code_check_curly_possessive_is_removed_and_counted_once():
    got = faithfulness.code_check(summ("Zorvath’s plan", "Zorvath said yes. zorvath agreed."), body("a plan."))
    assert got.unsupported_names == ("Zorvath",)


def test_code_check_possessive_in_the_source_supports_the_bare_name():
    got = faithfulness.code_check(summ("Zorvath backs plan"), body("zorvath's plan was backed."))
    assert got.unsupported_names == ()


def test_code_check_sentence_initial_common_word_is_caught_only_when_the_source_never_uses_it():
    got = faithfulness.code_check(summ("Lanterns lit", "Crowds came. the fair opened."), body("lanterns were lit."))
    assert got.unsupported_names == ("Crowds",)  # "Lanterns" is in the source


def test_code_check_reads_the_why_field_and_keeps_first_appearance_order():
    got = faithfulness.code_check(summ("Brellin speaks", "the fair opened.", why="Ostrava and Brellin agree."),
                                  body("the fair opened."))
    assert got.unsupported_names == ("Brellin", "Ostrava")


def test_code_check_month_abbreviations_and_weekdays_are_dates():
    got = faithfulness.code_check(summ("Fair moves to Sept", "the fair opens on Tue? no, on Sunday in Jan."),
                                  body("the fair opens."))
    assert got.unsupported_dates == ("Sept", "Sunday", "Jan")
    assert got.unsupported_names == ("Tue",)  # "Fair" is in the source; "Tue" is in neither list


def test_code_check_numbers_are_summarise_unsupported_numbers_unchanged():
    s = summ("1.5 crore for the fair", "the city gave 15 million and 7 stalls.")
    b = body("the city gave fifteen million rupees.")
    assert faithfulness.code_check(s, b).unsupported_numbers == tuple(summarise.unsupported_numbers(s, b.text))
    assert faithfulness.code_check(s, b).unsupported_numbers == ("7",)


# --- source text: page_text, the cache and online fetching ----------------------------------------------


def long_text(tag: str) -> str:
    return f"{MARK} {tag} " + " ".join(["lantern"] * 60)


def html_page(text: str, paywall: bool = False) -> str:
    head = '<script type="application/ld+json">{"isAccessibleForFree": "false"}</script>' if paywall else ""
    return f"<html><head>{head}</head><body><article><p>{text}</p></article></body></html>"


def test_page_text_paywalled_wins_over_thin_and_ok():
    assert faithfulness.page_text("a", html_page("short", paywall=True)).reason == "paywalled"
    assert faithfulness.page_text("a", html_page("too short to summarise")).reason == "thin_source"
    ok = faithfulness.page_text("a", html_page(long_text("x")))
    assert (ok.status, ok.reason) == ("ok", None) and ok.text is not None and MARK in ok.text


class FakeWeb:
    """A fake `PageGetter`: robots.txt 404 (allow all) unless set; pages by URL."""

    def __init__(self, answers: Mapping[str, PageResponse], robots: PageResponse | None = None) -> None:
        self.answers = dict(answers)
        self.robots = robots
        self.calls: list[str] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> PageResponse:
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return self.robots or PageResponse(404, url, b"")
        return self.answers[url]

    def pages(self) -> list[str]:
        return [u for u in self.calls if not u.endswith("/robots.txt")]


def config_for(tmp_path: Path, rows: Sequence[LabelRow], **over: object) -> faithfulness.SummariesConfig:
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    syn.write_sources(inputs / "sources.yaml")
    values: dict[str, object] = dict(
        now=syn.NOW, out_dir=tmp_path / "evals" / "d" / "run", split="heldout", model="claude-haiku-5-5",
        prompt_version="summarise_v1", judge_prompt_version="judge_v1", labels_path=inputs / "labels.jsonl",
        manifest_path=inputs / "split.json", bars_path=syn.BARS_FIXTURE, results_dir=tmp_path / "results",
        artifacts_dir=tmp_path / "cache", sources_file=inputs / "sources.yaml")
    values.update(over)
    return faithfulness.SummariesConfig(**values)  # type: ignore[arg-type]


def test_fetch_texts_online_through_the_getter_seam(tmp_path: Path):
    ok, gone, moved, paid = (syn.make_row(n, "in") for n in ("bok", "bgone", "bmoved", "bpaid"))
    off = syn.make_row("boff", "in", host=syn.OTHER_HOST)
    web = FakeWeb({
        ok.url: PageResponse(200, ok.url, html_page(long_text("ok")).encode()),
        gone.url: PageResponse(404, gone.url, b""),
        moved.url: PageResponse(200, f"https://{syn.HOST}/", html_page(long_text("m")).encode()),
        paid.url: PageResponse(200, paid.url, html_page(long_text("p"), paywall=True).encode()),
    })
    config = config_for(tmp_path, [ok, gone, moved, paid, off])
    got = faithfulness.fetch_texts([ok, gone, moved, paid, off], config, get=web)
    assert {r: (got[r.id].status, got[r.id].reason) for r in (ok, gone, moved, paid, off)} == {
        ok: ("ok", None), gone: ("missing", "gone"), moved: ("missing", "redirected"),
        paid: ("missing", "paywalled"), off: ("missing", "host_not_allowed")}
    assert off.url not in web.calls, "a host no feed lists was requested"
    assert sorted(web.pages()) == sorted([ok.url, gone.url, moved.url, paid.url])


def test_fetch_texts_robots_disallow_means_no_page_request(tmp_path: Path):
    row = syn.make_row("brobots", "in")
    web = FakeWeb({}, robots=PageResponse(200, f"https://{syn.HOST}/robots.txt", b"User-agent: *\nDisallow: /\n"))
    got = faithfulness.fetch_texts([row], config_for(tmp_path, [row]), get=web)
    assert (got[row.id].status, got[row.id].reason) == ("missing", "robots")
    assert web.pages() == []


def test_fetch_texts_reuses_the_cache_and_requests_nothing_again(tmp_path: Path):
    row = syn.make_row("bcache", "in")
    web = FakeWeb({row.url: PageResponse(200, row.url, html_page(long_text("c")).encode())})
    config = config_for(tmp_path, [row])
    first = faithfulness.fetch_texts([row], config, get=web)
    second = faithfulness.fetch_texts([row], config, get=FakeWeb({}))  # any request would KeyError
    assert first == second
    lines = (Path(config.artifacts_dir) / faithfulness.TEXTS_FILE).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_fetch_texts_refuses_a_bad_cache_line_without_quoting_it(tmp_path: Path):
    row = syn.make_row("bbad", "in")
    config = config_for(tmp_path, [row])
    Path(config.artifacts_dir).mkdir(parents=True)
    (Path(config.artifacts_dir) / faithfulness.TEXTS_FILE).write_text(
        json.dumps({"id": row.id, "status": "ok", "reason": None, "text": None, "x": MARK}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError) as info:
        faithfulness.fetch_texts([row], config, get=FakeWeb({}))
    assert MARK not in str(info.value)


def test_page_cap_is_shared_with_the_scoring_eval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pages_mod, "MAX_PAGES", 1)
    a, b = syn.make_row("bcapa", "in"), syn.make_row("bcapb", "in")
    web = FakeWeb({r.url: PageResponse(200, r.url, html_page(long_text(r.id)).encode()) for r in (a, b)})
    got = faithfulness.fetch_texts([a, b], config_for(tmp_path, [a, b]), get=web)
    first, second = sorted((a, b), key=lambda r: r.id)
    assert (got[first.id].status, got[second.id].reason) == ("ok", "page_cap")


# --- the judge reply: consistency rules ---------------------------------------------------------------


def reply(data: object, stop: str = "end_turn") -> dict[str, object]:
    return {"content": [{"type": "text", "text": json.dumps(data)}], "stop_reason": stop, "usage": {}}


def iss(item: str, kind: str, severity: str, claim: str = "a claim") -> dict[str, str]:
    return {"item": item, "kind": kind, "severity": severity, "field": "summary", "claim": claim}


@pytest.mark.parametrize("item", ["groundedness", "faithfulness"])
def test_parse_reply_other_belongs_to_both_items(item: str):
    other = "faithfulness" if item == "groundedness" else "groundedness"
    v = judge.parse_reply(reply({item: "minor", other: "pass", "issues": [iss(item, "other", "minor")]}), "s", SCHEMA)
    assert getattr(v, item) == "minor" and v.issues[0].kind == "other"


def test_parse_reply_each_item_is_graded_from_its_own_issues():
    data = {"groundedness": "fail", "faithfulness": "minor",
            "issues": [iss("groundedness", "invented_fact", "major"), iss("faithfulness", "dropped_side", "minor")]}
    v = judge.parse_reply(reply(data), "s", SCHEMA)
    assert (v.groundedness, v.faithfulness) == ("fail", "minor")
    bad = dict(data, faithfulness="fail")  # the faithfulness issue is only minor
    with pytest.raises(judge.JudgeReplyError, match="faithfulness"):
        judge.parse_reply(reply(bad), "s", SCHEMA)


@pytest.mark.parametrize("kind", ["invented_fact", "wrong_detail", "outside_knowledge"])
def test_parse_reply_groundedness_kind_under_faithfulness_is_refused(kind: str):
    data = {"groundedness": "pass", "faithfulness": "minor", "issues": [iss("faithfulness", kind, "minor", MARK)]}
    with pytest.raises(judge.JudgeReplyError) as info:
        judge.parse_reply(reply(data), "s", SCHEMA)
    assert MARK not in str(info.value)


def test_parse_reply_schema_break_names_the_path_not_the_value():
    data = {"groundedness": "pass", "faithfulness": "pass", "issues": [dict(iss("faithfulness", "other", "minor"),
                                                                            field=MARK)]}
    with pytest.raises(judge.JudgeReplyError) as info:
        judge.parse_reply(reply(data), "s", SCHEMA)
    assert "issues/0/field" in str(info.value) and MARK not in str(info.value)


def test_parse_reply_keeps_issue_order_and_claims():
    issues = [iss("faithfulness", "misattribution", "minor", "first"), iss("faithfulness", "dropped_side", "minor",
                                                                          "second")]
    v = judge.parse_reply(reply({"groundedness": "pass", "faithfulness": "minor", "issues": issues}), "s", SCHEMA)
    assert [i.claim for i in v.issues] == ["first", "second"]


def test_parse_reply_without_a_summary_skips_only_the_verbatim_rule():
    data = {"groundedness": "pass", "faithfulness": "minor", "issues": [iss("faithfulness", "other", "minor", MARK)]}
    assert judge.parse_reply(reply(data), "s", SCHEMA).issues[0].claim == MARK
    with pytest.raises(judge.JudgeReplyError, match="issue 0.*summary") as info:
        judge.parse_reply(reply(data), "s", SCHEMA, summary=summ("the fair opened"))
    assert MARK not in str(info.value)


# --- the judge request --------------------------------------------------------------------------------


def test_build_request_holds_every_source_block_in_order():
    b = Body(story_id="s", text="one\n\ntwo", from_rss=False, sources=[
        SourceText(name="Wire A", url=syn.url_for("a"), text="one", from_rss=False),
        SourceText(name="Wire B", url=syn.url_for("b"), text="two", from_rss=False)])
    req = judge.build_request(summ("h"), b, llm.Prompt("judge_v1", "rubric"), SCHEMA)
    text = req["messages"][0]["content"][0]["text"]  # type: ignore[index]
    a, bb = llm.source_block("Wire A", "one"), llm.source_block("Wire B", "two")
    assert text.index(a) < text.index(bb) < text.index("<summary>")


def test_load_prompt_reads_the_rubric_beside_the_eval_code():
    assert judge.PROMPTS_DIR == Path(faithfulness.__file__).resolve().parent
    with pytest.raises(FileNotFoundError):
        judge.load_prompt("judge_v99")
    assert not (llm.PROMPTS_DIR / "judge_v1.md").exists(), "the judge rubric is not a production prompt"


# --- judge.count ----------------------------------------------------------------------------------------


def verdict(sid: str, issues: Sequence[Mapping[str, str]]) -> judge.Verdict:
    def grade(item: str) -> str:
        sev = {i["severity"] for i in issues if i["item"] == item}
        return "fail" if "major" in sev else ("minor" if sev else "pass")
    return judge.Verdict(story_id=sid, groundedness=grade("groundedness"),  # type: ignore[arg-type]
                         faithfulness=grade("faithfulness"),  # type: ignore[arg-type]
                         issues=tuple(judge.Issue(**i) for i in issues))  # type: ignore[arg-type]


def test_count_majors_under_both_items_are_invented_facts_and_other_is_counted_once():
    c = judge.count([verdict("a", [iss("groundedness", "other", "major"), iss("faithfulness", "other", "minor")]),
                     verdict("b", [iss("faithfulness", "false_certainty", "major")])])
    assert (c.judged, c.invented_facts, c.minor_issues) == (2, 2, 1)
    assert dict(c.by_kind["other"]) == {"major": 1, "minor": 1}
    assert dict(c.by_kind["false_certainty"]) == {"major": 1, "minor": 0}
    assert set(c.by_kind) == set(ALL_KINDS)
    assert dict(c.grades["groundedness"]) == {"pass": 1, "minor": 0, "fail": 1}
    assert dict(c.grades["faithfulness"]) == {"pass": 0, "minor": 1, "fail": 1}


# --- bars.check_summaries -----------------------------------------------------------------------------


def metrics(*, summarised: int, judged: int, numbers: int = 0, invented: int = 0, minor: int = 0
            ) -> faithfulness.SummariesMetrics:
    counts = judge.count([])
    counts = judge.JudgeCounts(judged=judged, invented_facts=invented, minor_issues=minor, grades=counts.grades,
                               by_kind=counts.by_kind)
    return faithfulness.SummariesMetrics(summarised=summarised, unsupported_numbers=numbers,
                                         summaries_with_unsupported_numbers=min(numbers, summarised),
                                         unsupported_names=0, unsupported_dates=0, judge=counts)


def check(m: faithfulness.SummariesMetrics) -> dict[str, bars_mod.BarResult]:
    return {r.key: r for r in bars_mod.check_summaries(load_bars(syn.BARS_FIXTURE), m)}


def test_check_summaries_summarised_but_none_judged():
    got = check(metrics(summarised=5, judged=0))
    assert got["unsupported_numbers_max"].status == "pass"
    assert got["invented_facts_max"].status == "not_measurable" and got["invented_facts_max"].note
    assert "minor_issues_max" not in got
    assert (got["judged_summaries"].value, got["judged_summaries"].note) == (0, "only 0 judged")


def test_check_summaries_counts_have_no_numerator_or_denominator_and_passing_bars_no_note():
    for r in check(metrics(summarised=60, judged=60)).values():
        if r.section == "summaries":
            assert (r.numerator, r.denominator, r.status, r.note) == (None, None, "pass", "")


def test_check_summaries_other_sections_name_their_issue():
    results = bars_mod.check_summaries(load_bars(syn.BARS_FIXTURE), metrics(summarised=1, judged=1))
    notes = {(r.section, r.note) for r in results if r.section != "summaries"}
    assert notes == {("scoring", "checked by E1a"), ("judge", "checked by E3")}
    assert len(results) == sum(len(v) for v in KEYS.values())


# --- metrics, cost and resume ---------------------------------------------------------------------------


def test_compute_metrics_sums_every_code_check_count():
    checks = [faithfulness.CodeCheck("a", ("7", "9"), ("Zorvath",), ()),
              faithfulness.CodeCheck("b", (), ("Brellin", "Ostrava"), ("March",)),
              faithfulness.CodeCheck("c", ("3",), (), ())]
    m = faithfulness.compute_metrics(checks, [])
    assert (m.summarised, m.unsupported_numbers, m.summaries_with_unsupported_numbers) == (3, 3, 2)
    assert (m.unsupported_names, m.unsupported_dates, m.judge.judged) == (3, 1, 0)


def test_cost_by_stage_has_both_stages_with_calls_and_usd_even_with_no_cost_file(tmp_path: Path):
    cost = faithfulness._cost(tmp_path / "nothing")
    assert cost["by_stage"] == {"summarise": {"calls": 0, "usd": 0.0}, "judge": {"calls": 0, "usd": 0.0}}
    assert (cost["usd"], cost["calls"]) == (0.0, 0)


def test_meter_cost_row_accepts_the_judge_stage():
    row = meter.CostRow(stage="judge", prompt_version="judge_v1", model=judge.MODEL, input_tokens=1, output_tokens=1,
                        cache_read_input_tokens=0, cache_creation_input_tokens=0, usd=0.0, request_id="",
                        at=datetime(2026, 12, 11, tzinfo=UTC))
    assert row.stage == "judge"


def test_read_verdicts_first_line_per_story_wins(tmp_path: Path):
    path = tmp_path / "judge.jsonl"
    first = {"story_id": "s", "groundedness": "pass", "faithfulness": "minor",
             "issues": [iss("faithfulness", "dropped_caveat", "minor")]}
    second = {"story_id": "s", "groundedness": "pass", "faithfulness": "pass", "issues": []}
    path.write_text(json.dumps(first) + "\n\n" + json.dumps(second) + "\n", encoding="utf-8")
    got = faithfulness.read_verdicts(path)
    assert got["s"].faithfulness == "minor" and got["s"].issues[0].kind == "dropped_caveat"


def test_per_story_of_an_unjudged_dev_story_has_null_grades_and_no_text():
    row = syn.make_row("bdev", "in")
    detail = faithfulness._per_story(row, faithfulness.CodeCheck("s", ("7",), (), ()), None)
    assert detail == {"label_id": row.id, "unsupported_numbers": 1, "unsupported_names": 0, "unsupported_dates": 0,
                      "groundedness": None, "faithfulness": None, "issues": []}


# --- summarise's new keyword arguments ----------------------------------------------------------------


def selected_and_body() -> tuple[Selected, Body]:
    row = syn.make_row("bsum", "in")
    sid = story_id(row.url)
    return (Selected(cluster_id=sid, story_id=sid, topic="India", score=0, is_update=False,
                     sources=[Source(name=row.source, url=row.url)]), body(long_text("s"), sid))


def test_summarise_build_request_model_defaults_to_the_daily_run():
    story, b = selected_and_body()
    prompt = llm.load_prompt(summarise.PROMPT_VERSION)
    schema = llm.load_schema(summarise.REPLY_SCHEMA)
    # Models at launch (his card, 18 Dec): the daily run summarises with llm.SUMMARISE_MODEL.
    assert summarise.build_request(story, b, [], prompt, schema)["model"] == llm.SUMMARISE_MODEL
    assert summarise.build_request(story, b, [], prompt, schema, model="claude-sonnet-5-5")["model"] == \
        "claude-sonnet-5-5"


def test_story_for_topic_is_capitalised_to_a_model_topic():
    for topic, want in (("india", "India"), ("science", "Science"), ("economy", "Economy")):
        selected, _b = faithfulness.story_for(syn.make_row("btopic", "in", topic=topic), long_text("t"))
        assert selected.topic == want


# --- resume only into a matching --out ----------------------------------------------------------------


def cost_line(stage: str, model: str, prompt_version: str) -> str:
    return json.dumps({"stage": stage, "model": model, "prompt_version": prompt_version, "usd": 0.0}) + "\n"


def test_check_resume_accepts_no_cost_file_and_matching_rows(tmp_path: Path):
    config = config_for(tmp_path, [])
    faithfulness.check_resume(config)
    Path(config.out_dir).mkdir(parents=True)
    (Path(config.out_dir) / "cost.jsonl").write_text(
        cost_line("summarise", "claude-haiku-5-5", "summarise_v1") + "\n" + cost_line("judge", judge.MODEL, "judge_v1"),
        encoding="utf-8")
    faithfulness.check_resume(config)


def test_check_resume_refuses_another_judge_model(tmp_path: Path):
    config = config_for(tmp_path, [])
    Path(config.out_dir).mkdir(parents=True)
    (Path(config.out_dir) / "cost.jsonl").write_text(cost_line("judge", "claude-sonnet-5-5", "judge_v1"),
                                                     encoding="utf-8")
    with pytest.raises(faithfulness.EvalError, match="judge model"):
        faithfulness.check_resume(config)


def test_check_resume_refuses_a_cost_line_that_is_not_json(tmp_path: Path):
    config = config_for(tmp_path, [])
    Path(config.out_dir).mkdir(parents=True)
    (Path(config.out_dir) / "cost.jsonl").write_text(MARK + "\n", encoding="utf-8")
    with pytest.raises(faithfulness.EvalError, match="line 1") as info:
        faithfulness.check_resume(config)
    assert MARK not in str(info.value)


# --- paywall blurb fallback (Kirushanth's card, 11 Dec, "Yes, both fixes") -------------------------------


def _paywalled(meta: str) -> str:
    ld = '<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>'
    return f"<html><head>{ld}{meta}</head><body><p>{long_text('teaser')}</p></body></html>"


def test_meta_description_is_whole_first_non_empty_and_never_the_page_text():
    words = " ".join(["word"] * 80)
    html = (f'<meta property="og:description" content="  ">'
            f'<meta name="DESCRIPTION" content="{words} &amp; more">'
            f'<meta name="twitter:description" content="other">')
    assert pages_mod.meta_description(html) == f"{words} & more"
    assert pages_mod.extract_blurb(html) == f"{words} & more"[:200]
    assert pages_mod.meta_description("<html><body><p>only the body</p></body></html>") == ""


def test_fetch_texts_caches_and_reuses_from_rss(tmp_path: Path):
    row = syn.make_row("bblurb", "in")
    blurb = " ".join(f"w{i}" for i in range(45))
    html = _paywalled(f'<meta property="og:description" content="{blurb}">')
    web = FakeWeb({row.url: PageResponse(200, row.url, html.encode())})
    config = config_for(tmp_path, [row])
    first = faithfulness.fetch_texts([row], config, get=web)
    assert (first[row.id].text, first[row.id].from_rss) == (blurb, True)
    second = faithfulness.fetch_texts([row], config, get=FakeWeb({}))
    assert second == first


def test_read_texts_accepts_a_line_written_before_from_rss(tmp_path: Path):
    row = syn.make_row("bold", "in")
    config = config_for(tmp_path, [row])
    Path(config.artifacts_dir).mkdir(parents=True)
    (Path(config.artifacts_dir) / faithfulness.TEXTS_FILE).write_text(
        json.dumps({"id": row.id, "status": "ok", "reason": None, "text": "cached"}) + "\n", encoding="utf-8")
    got = faithfulness.fetch_texts([row], config, get=FakeWeb({}))
    assert (got[row.id].text, got[row.id].from_rss) == ("cached", False)


def test_read_texts_refuses_a_non_bool_from_rss(tmp_path: Path):
    row = syn.make_row("bbool", "in")
    config = config_for(tmp_path, [row])
    Path(config.artifacts_dir).mkdir(parents=True)
    (Path(config.artifacts_dir) / faithfulness.TEXTS_FILE).write_text(
        json.dumps({"id": row.id, "status": "ok", "reason": None, "text": "t", "from_rss": "yes"}) + "\n",
        encoding="utf-8")
    with pytest.raises(ValueError):
        faithfulness.fetch_texts([row], config, get=FakeWeb({}))
