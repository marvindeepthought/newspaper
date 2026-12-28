"""O10-1 to O10-4, the pure half: signatures, findings, the draft issue and the section (Role: test-author).

Contract: ops/README.md, "Bug stream (issue O10)". Every message here is made up.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ops import bugs
from ops.bugs import Bug, Case, Findings, Merged, New, Regression
from ops.digest import safe
from ops.health import IST

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2027, 1, 4)  # a Monday; the week is 28 Dec to 3 Jan
SECOND = timedelta(seconds=1)
CONFIG: dict[str, Any] = {"bugs": {"lookback_days": 21, "max_drafts": 3, "doubled_min": 3, "decide_days": 21,
                                   "ignore": ["exited 6"]}}
LEAK = "the minister wept at dawn"  # made up; stands for a sentence from an article


def ago(days: int, hour: int = 12, minute: int = 0) -> datetime:
    """That many IST days before today, at an IST time."""
    return datetime(2027, 1, 4, hour, minute, tzinfo=IST) - timedelta(days=days)


def case(sig: str, at: datetime, run: int = 1) -> Case:
    return Case(sig, at, f"https://github.com/o/r/actions/runs/{run}")


def cases(sig: str, *days: int) -> list[Case]:
    return [case(sig, ago(d), 1000 + d) for d in days]


def merge(number: int, at: datetime, title: str = "a change") -> Merged:
    return Merged(number, title, f"https://github.com/o/r/pull/{number}", at)


def bug(number: int, sig: str | None = None, *, title: str | None = None, open: bool = True,
        created: datetime | None = None, closed: datetime | None = None) -> Bug:
    return Bug(number=number, id=f"B{number}", title=title or f"B{number} {sig or 'by hand'}",
               url=f"https://github.com/o/r/issues/{number}", open=open, created=created or ago(5), closed=closed,
               key=bugs.key(sig) if sig is not None else None)


def find(cases: Sequence[Case], known: Sequence[Bug] = (), merges: Sequence[Merged] = (), **config: Any) -> Findings:
    return bugs.find(cases, known, merges, TODAY, {"bugs": {**CONFIG["bugs"], **config}})


# ================================================================ O10-1: signature


@pytest.mark.parametrize(
    ("message", "want"),
    [("no space left", "s: no space left"),
     ("  no \n\t space   left ", "s: no space left"),
     ("got 12 of 40 stories", "s: got <n> of <n> stories"),
     ("GET https://example.test/a/b?c=1#d timed out", "s: GET <url> timed out"),
     ("no row 0b0e7a52-1c7f-4a57-9f3c-2d1f0a9b8c7d here", "s: no row <id> here"),
     ("no story 3f9a2b7c here", "s: no story <id> here"),  # 8 characters
     ("no story 3f9a2b7c1d2e4f506172 here", "s: no story <id> here"),
     ("no deadbeef here", "s: no deadbeef here"),  # no digit
     ("no 12345678 here", "s: no <n> here"),  # no letter
     ('bad word "alpha" here', "s: bad word <text> here"),
     ("bad word `alpha` here", "s: bad word <text> here"),
     ("bad word \u201calpha\u201d here", "s: bad word <text> here"),
     ("bad word \u2018alpha beta\u2019 here", "s: bad word <text> here"),
     ("bad word 'alpha beta' here", "s: bad word <text> here"),
     ("KeyError: 'published_at' missing", "s: KeyError: 'published_at' missing"),
     ("no attribute 'a.$b_C' here", "s: no attribute 'a.$b_C' here"),
     (f"KeyError: '{'a' * 40}'", f"s: KeyError: '{'a' * 40}'"),
     (f"KeyError: '{'a' * 41}'", "s: KeyError: <text>"),
     ("Process completed with exit code 137.", "s: Process completed with exit code 137."),
     ("the run exited 3 (see the summary)", "s: the run exited 3 (see the summary)"),
     ("exit code 12 after 34 s", "s: exit code 12 after <n> s")],
)
def test_o10_1_signature_cleans_the_message(message: str, want: str) -> None:
    assert bugs.signature("s", message) == want


@pytest.mark.parametrize(
    ("one", "other"),
    [("headline: 17 words, allowed 14 words", "headline: 9 words, allowed 140 words"),
     ("no story 3f9a2b7c1d2e", "no story a81b22cc90ff"),
     ("no row 0b0e7a52-1c7f-4a57-9f3c-2d1f0a9b8c7d", "no row 11111111-2222-4333-8444-555555555555"),
     ('copied "one sentence here"', 'copied "quite another, with 3 numbers and a \'quote\'"'),
     ("copied 'one sentence here'", "copied 'and another'"),
     ("GET https://a.example.test/x failed", "GET http://b.example.test/y/z?q=2 failed")],
    ids=["number", "id", "uuid", "double-quoted", "single-quoted", "address"],
)
def test_o10_1_errors_that_differ_only_in_details_are_one(one: str, other: str) -> None:
    assert bugs.signature("s", one) == bugs.signature("s", other)


@pytest.mark.parametrize(
    ("one", "other"),
    [("Process completed with exit code 1.", "Process completed with exit code 2."),
     ("the run exited 3 (see the summary)", "the run exited 5 (see the summary)"),
     ("KeyError: 'title'", "KeyError: 'date'"),
     ("ValueError: no", "TypeError: no")],
)
def test_o10_1_error_types_stay_apart(one: str, other: str) -> None:
    assert bugs.signature("s", one) != bugs.signature("s", other)
    assert bugs.signature("a", one) != bugs.signature("b", one), "so do steps"


def test_o10_1_the_step_is_kept_as_it_is_and_stands_alone_without_a_message() -> None:
    step = "ci test ops/tests/test_a.py::test_x[case-12-3f9a2b7c]"
    assert bugs.signature(step, "") == step
    assert bugs.signature(step, "took 5 s") == f"{step}: took <n> s"


def test_o10_1_a_signature_is_cut_to_120_characters() -> None:
    assert bugs.signature("s", "x" * 117) == "s: " + "x" * 117
    assert bugs.signature("s", "x" * 118) == "s: " + "x" * 117
    assert bugs.signature("t" * 130, "") == "t" * 120


@pytest.mark.parametrize(
    "message",
    [f'copied "{LEAK}" twice', f"copied `{LEAK}` twice", f"copied \u201c{LEAK}\u201d twice",
     f"copied \u2018{LEAK}\u2019 twice", f"copied '{LEAK}' twice",
     f'copied "{LEAK}', f"copied `{LEAK}", f"copied \u201c{LEAK}", f"copied '{LEAK}",
     f'copied "one" then "{LEAK}', f'copied "it\'s said {LEAK}" twice', f"copied '{LEAK} \"so\" {LEAK}' twice"],
)
def test_o10_1_quoted_text_never_survives(message: str) -> None:
    sig = bugs.signature("summarise", message)
    title, body = bugs.draft(1, sig, [case(sig, ago(1))], [])
    for text in (sig, title, body):
        assert not [w for w in ("minister", "wept", "dawn") if w in text], text
    assert sig.startswith("summarise: copied")


def test_o10_2_the_key_is_the_start_of_the_signatures_sha_256() -> None:
    assert bugs.key("s: no") == hashlib.sha256(b"s: no").hexdigest()[:16]


# ================================================================ O10-2: what is new


def test_o10_2_new_signatures_most_cases_first_then_by_name_and_three_at_most() -> None:
    seen = [*cases("d", 1), *cases("c", 1, 2), *cases("b", 1, 2), *cases("a", 3), *cases("e", 1, 2, 3)]
    got = find(seen)
    assert got.to_file == (New("e", 3), New("b", 2), New("c", 2))
    assert got.held == (New("a", 1), New("d", 1))
    assert find(seen, max_drafts=1).to_file == (New("e", 3),)


def test_o10_2_the_week_is_the_seven_ist_days_before_today() -> None:
    start, end = ago(7, 0), ago(0, 0)
    seen = [case("before", start - SECOND), case("first", start), case("last", end - SECOND), case("today", end)]
    seen += [case("utc", datetime(2026, 12, 27, 18, 30, tzinfo=UTC)), *cases("both", 1, 8, 9)]
    got = find(seen, max_drafts=9)
    assert got.to_file == (New("both", 1), New("first", 1), New("last", 1), New("utc", 1)), "counts are the week's"


def test_o10_2_a_known_signature_opens_nothing_open_or_closed() -> None:
    known = [bug(1, "a"), bug(2, "b", open=False, closed=ago(3)), bug(3, None, title="B3 c")]
    got = find([*cases("a", 1), *cases("b", 1), *cases("c", 1)], known)
    assert (got.to_file, got.held) == ((New("c", 1),), ()), "a title alone is not the marker"


def test_o10_2_the_limit_counts_what_the_job_already_filed_today() -> None:
    seen = [c for s in "abcde" for c in cases(s, 1)]
    midnight = ago(0, 0)
    today = [bug(1, "x", created=midnight), bug(2, "y", created=ago(0), open=False, closed=ago(0, 13))]
    assert [n.signature for n in find(seen, today).to_file] == ["a"]
    assert [n.signature for n in find(seen, today).held] == ["b", "c", "d", "e"]
    others = [bug(1, "x", created=midnight - SECOND), bug(2, None, created=ago(0))]
    assert len(find(seen, others).to_file) == 3, "yesterday's, and one a person opened today"
    full = [bug(n, f"x{n}", created=ago(0)) for n in range(1, 5)]
    assert (find(seen, full).to_file, len(find(seen, full).held)) == ((), 5), "over the limit already"


# ================================================================ O10-3: regressions


def rises(seen: Sequence[Case], *merges: Merged, **config: Any) -> list[tuple[str, int, int, int]]:
    got = find(seen, (), merges, **config).regressions
    assert got == find(seen, (), merges[::-1], **config).regressions, "the order given doesn't matter"
    return sorted((r.signature, r.before, r.after, r.merge.number) for r in got)


@pytest.mark.parametrize(
    ("before", "after", "want"),
    [(0, 0, False), (0, 1, True), (1, 1, False), (1, 2, False), (1, 3, True), (2, 3, False), (2, 4, True),
     (3, 5, False), (3, 6, True), (3, 1, False)],
)
def test_o10_3_a_signature_regresses_when_new_or_doubled_with_three(before: int, after: int, want: bool) -> None:
    m = merge(9, ago(5))
    seen = [case("s", m.at - timedelta(hours=n + 1)) for n in range(before)]
    seen += [case("s", m.at + timedelta(hours=n + 1)) for n in range(after)]
    got = find(seen, (), [m]).regressions
    assert got == ((Regression("s", before, after, m),) if want else ())


def test_o10_3_doubled_min_comes_from_the_config() -> None:
    seen = [case("s", ago(6)), case("s", ago(4)), case("s", ago(3))]
    assert rises(seen, merge(9, ago(5))) == []
    assert rises(seen, merge(9, ago(5)), doubled_min=2) == [("s", 1, 2, 9)]


def test_o10_3_a_case_at_the_merges_own_instant_counts_as_after() -> None:
    m = merge(9, ago(5))
    assert rises([case("s", m.at)], m) == [("s", 0, 1, 9)]
    assert rises([case("s", m.at - SECOND)], m) == []
    assert rises([case("s", m.at - SECOND), case("s", m.at)], m) == []


def test_o10_3_the_windows_are_seven_days_each_way() -> None:
    m, week = merge(9, ago(9)), timedelta(days=7)
    assert rises([case("s", m.at + week - SECOND)], m) == [("s", 0, 1, 9)]
    assert rises([case("s", m.at + week + SECOND)], m) == []
    m = merge(9, ago(5))
    after = cases("s", 1, 2, 3)
    assert rises([case("s", m.at - week + SECOND), *after], m) == [("s", 1, 3, 9)]
    assert rises([case("s", m.at - week - SECOND), *after], m) == [("s", 0, 3, 9)]


def test_o10_3_an_older_case_means_it_is_not_new() -> None:
    m = merge(9, ago(4))
    old = case("s", ago(15))
    assert rises([old, *cases("s", 1)], m) == []
    assert rises([old, *cases("s", 1, 2)], m) == []
    assert rises([old, *cases("s", 1, 2, 3)], m) == [("s", 0, 3, 9)], "none in the 7 days, then three"


def test_o10_3_only_merges_of_the_14_days_before_today_count() -> None:
    edge = ago(14, 0)
    seen = cases("s", 10, 2)
    assert rises(seen, merge(9, edge)) == [("s", 0, 1, 9)]
    assert rises(seen, merge(9, edge - SECOND)) == []


def test_o10_3_the_count_stops_at_the_start_of_today_and_needs_a_case_this_week() -> None:
    m = merge(9, ago(2))
    assert rises([case("s", ago(0, 0) - SECOND), case("s", ago(0, 0))], m) == [("s", 0, 1, 9)]
    assert rises([case("s", ago(0, 0))], m) == []
    m = merge(9, ago(10))
    assert rises([case("s", ago(7, 0) - SECOND)], m) == [], "over before the week began"
    assert rises([case("s", ago(7, 0))], m) == [("s", 0, 1, 9)]


def test_o10_3_one_merge_is_named_the_biggest_rise_then_the_latest() -> None:
    early, late = merge(20, ago(6)), merge(10, ago(4))
    # 0 to 5 after the early one, 1 to 4 after the late one.
    assert rises([*cases("s", 5, 3, 2, 1), case("s", ago(1, 13))], early, late) == [("s", 0, 5, 20)]
    # No case between them: the same rise, so the latest, whatever its number.
    assert rises(cases("s", 2), early, late) == [("s", 0, 1, 10)]
    # 0 to 1 after the first, 1 to 3 after the second: a rise of 2 beats 1.
    assert rises(cases("s", 7, 4, 3, 2), merge(20, ago(13)), merge(10, ago(5))) == [("s", 1, 3, 10)]


def test_o10_3_each_signature_is_judged_alone_and_known_bugs_too() -> None:
    m = merge(9, ago(5))
    seen = [*cases("new", 2), *cases("same", 6, 2), *cases("known", 1)]
    got = find(seen, [bug(1, "known")], [m]).regressions
    assert sorted(r.signature for r in got) == ["known", "new"]


# ================================================================ O10-4: back, open, oldest, decide


def test_o10_4_a_closed_bug_is_back_when_seen_this_week_after_the_closing() -> None:
    known = [bug(1, "again", open=False, created=ago(20), closed=ago(4)),
             bug(2, "before", open=False, created=ago(20), closed=ago(2)),
             bug(3, "last week", open=False, created=ago(20), closed=ago(15)),
             bug(4, "still open", created=ago(20)),
             bug(5, None, open=False, created=ago(20), closed=ago(15)),
             bug(6, "today", open=False, created=ago(20), closed=ago(2))]
    seen = [*cases("again", 3), *cases("before", 3), *cases("last week", 9), *cases("still open", 1),
            *cases("today", 0)]
    assert find(seen, known).back == (known[0],)


def test_o10_4_open_count_oldest_and_the_bugs_to_decide() -> None:
    old, fresh = bug(1, "a", created=ago(25)), bug(2, None, title="App problem: blank", created=ago(3))
    shut = bug(3, "c", open=False, created=ago(60), closed=ago(50))
    got = find([], [fresh, old, shut])
    assert (got.open_count, got.oldest_days, got.decide) == (2, 25, ((old, 25),))
    assert find([], [fresh, old, shut], decide_days=2).decide in (((old, 25), (fresh, 3)), ((fresh, 3), (old, 25)))


def test_o10_4_nothing_open_has_no_oldest() -> None:
    assert find([]) == Findings()
    got = find([], [bug(3, "c", open=False, created=ago(60), closed=ago(50))])
    assert (got.open_count, got.oldest_days, got.decide) == (0, None, ())


def test_o10_4_a_decision_is_asked_past_21_days_not_at_21() -> None:
    at_21 = bug(1, "a", created=datetime(2026, 12, 13, 18, 30, tzinfo=UTC))  # 00:00 IST on 14 Dec
    at_22 = bug(2, "b", created=datetime(2026, 12, 13, 18, 29, 59, tzinfo=UTC))  # 13 Dec in IST
    got = find([], [at_21])
    assert (got.oldest_days, got.decide) == (21, ())
    got = find([], [at_21, at_22])
    assert (got.oldest_days, got.decide) == (22, ((at_22, 22),))


# ================================================================ O10-2: numbers and the draft


def test_o10_2_the_next_number_is_one_past_the_highest_open_or_closed() -> None:
    assert bugs.next_number([]) == 1
    none = Bug(5, None, "App problem: blank", "u", True, ago(1))
    assert bugs.next_number([none]) == 1
    closed = Bug(80, "B12", "B12 x", "u", False, ago(9), ago(8))
    assert bugs.next_number([closed, none, Bug(90, "B9", "B9 y", "u", True, ago(1))]) == 13


def dated(text: str, day: date) -> int:
    """Where the date is written, as 2026-12-20 or as 20 Dec."""
    m = re.search(rf"{day.isoformat()}|(?<!\d){day.day} {day:%b}", text)
    assert m, f"no {day} in {text}"
    return m.start()


def test_o10_2_the_draft_holds_its_parts_in_order() -> None:
    sig = "daily / run / Run it: no space left"
    seen = [case(sig, datetime(2026, 12, 19, 18, 30, tzinfo=UTC), 11), case(sig, ago(6), 12), case(sig, ago(3), 13),
            *[case("another", ago(n), 77) for n in (20, 1)]]
    m = merge(131, datetime(2026, 12, 19, 12, tzinfo=UTC), "Swap [the] cache @home #9")
    title, body = bugs.draft(4, sig, seen, [m])
    assert title == f"B4 {sig}"
    lines = body.splitlines()
    assert lines[0].strip() == f"<!-- bug:{bugs.key(sig)} -->"
    note = "Drafted by the weekly Health job. Not `ready`: Kirushanth decides whether it is worth fixing."
    code = re.search(rf"`\s*{re.escape(sig)}\s*`", body)
    assert code, body
    plain = re.sub(r"\d{4}-\d\d-\d\d|21 days", "", body)
    assert re.search(r"(?<![\w/#-])3\b", plain) and not re.search(r"(?<![\w/#-])5\b", plain), "3 cases, not 5"
    assert safe(m.title) in body
    places = [body.index(note), code.start(), dated(body, date(2026, 12, 20)), dated(body, date(2027, 1, 1)),
              *[body.index(f"/actions/runs/{n}") for n in (13, 12, 11)], body.index(m.url)]
    assert places == sorted(places), body
    assert "/actions/runs/77" not in body and "another" not in body


def test_o10_2_the_draft_links_the_five_newest_runs_each_once() -> None:
    seen = [case("s", ago(n), 900 + n) for n in range(1, 8)] + [case("s", ago(1, 13), 901)]
    _, body = bugs.draft(1, "s", seen[::-1], [])
    found = re.findall(r"/actions/runs/(\d+)(?![\d\]])", body)
    assert found == ["901", "902", "903", "904", "905"]


def test_o10_2_the_draft_lists_the_merges_from_the_day_before_the_first_case() -> None:
    first = ago(5, 10)
    edge = ago(6, 0)
    listed = [merge(1, edge), merge(2, first - SECOND)]
    other = [merge(3, edge - SECOND), merge(4, first + SECOND)]
    _, body = bugs.draft(1, "s", [case("s", ago(2)), case("s", first)], [*other, *listed])
    assert sorted(re.findall(r"/pull/(\d+)(?![\d\]])", body)) == ["1", "2"]
    _, body = bugs.draft(1, "s", [case("s", first)], other)
    assert "/pull/" not in body and re.search(r"\bnone\b", body), body
    many = [merge(n, first - timedelta(minutes=n)) for n in range(1, 13)]
    _, body = bugs.draft(1, "s", [case("s", first)], many)
    assert len(re.findall(r"/pull/\d+(?![\d\]])", body)) == 10


def test_o10_2_the_title_is_safe_and_at_most_100_characters() -> None:
    sig = "ci test a[x] <!-- @someone #12"
    title, _ = bugs.draft(3, sig, [case(sig, ago(1))], [])
    assert title == "B3 ci test a[x] <!-- @\u200bsomeone #\u200b12", "GitHub shows titles as plain text"
    for char, shown in {"x": "x", "@": "@\u200b", "#": "#\u200b", "<": "<"}.items():
        title, _ = bugs.draft(12, char * 120, [case(char * 120, ago(1))], [])
        assert len(title) <= 100 and title.startswith("B12 " + shown), title
    for char in "x<":
        assert bugs.draft(12, char * 120, [case(char * 120, ago(1))], [])[0] == "B12 " + char * 96


def test_o10_2_a_number_mark_is_literal_in_the_title_and_escaped_in_the_section() -> None:
    sig = "daily / run / Run it: got <n> rows"
    title, _ = bugs.draft(3, sig, [case(sig, ago(1))], [])
    assert title == "B3 daily / run / Run it: got <n> rows"
    filed = bug(3, sig, title=title, created=ago(0))
    lines = bugs.section(Findings(open_count=1, oldest_days=0), [(filed, 1)], [], TODAY).splitlines()
    new = [ln for ln in lines if ln.startswith("- New: ")]
    assert len(new) == 1 and "got &lt;n> rows" in new[0] and "<n>" not in new[0], lines


# ================================================================ O10-4: the section


def test_o10_4_a_quiet_week_is_one_line() -> None:
    assert bugs.section(Findings(), [], [], TODAY).strip() == "Bugs: 0 new, 0 regressions, 0 open"


def test_o10_4_the_section_lists_each_kind_of_finding() -> None:
    sig = "daily / run / Run it: got <n> of <n>"
    filed = bug(3, sig, created=ago(0))
    again = bug(4, "x", title="B4 it came back", open=False, closed=ago(3))
    old = bug(1, None, title="B1 an old one", created=ago(25))
    m = merge(132, ago(5), "Swap [the] cache")
    found = Findings(held=(New("held <n> @one", 2), New("held two", 1)), open_count=6, oldest_days=25,
                     regressions=(Regression(sig, 1, 3, m), Regression("other", 0, 2, m)), back=(again,),
                     decide=((old, 25),))
    text = bugs.section(found, [(filed, 4)], [], TODAY)
    lines = text.splitlines()
    assert lines[0] == "Bugs: 3 new, 2 regressions, 6 open, oldest 25 days", "one filed and two over the limit"
    assert f"- New: [{safe(filed.title)}]({filed.url}), 4 cases" in lines
    held = "\n".join(ln for ln in lines if ln.startswith("- New, not filed (3 a week): "))
    assert safe("held <n> @one") in held and "held two" in held
    assert f"- After a merge: {safe(sig)}, 1 before and 3 after [#132 {safe(m.title)}]({m.url})" in lines
    assert f"- After a merge: other, 0 before and 2 after [#132 {safe(m.title)}]({m.url})" in lines
    assert [ln for ln in lines if ln.startswith("- ") and f"[B4 it came back]({again.url})" in ln]
    assert f"- Decide: [B1 an old one]({old.url}) has been open 25 days. Label it `ready` or close it." in lines
    assert "Couldn't read" not in text
    kinds = [text.index(s) for s in ("- New: ", "- New, not filed", "- After a merge: ", "B4 it", "- Decide: ")]
    assert kinds == sorted(kinds), text


def test_o10_4_the_section_names_what_could_not_be_read() -> None:
    lines = bugs.section(Findings(), [], ["failed runs", "merges"], TODAY).splitlines()
    assert lines[0] == "Bugs: 0 new, 0 regressions, 0 open"
    assert "- Couldn't read: failed runs, merges" in lines


@pytest.mark.parametrize(("count", "more"), [(5, 0), (6, 1), (300, 295)])
def test_o10_4_the_section_lists_at_most_five_lines_of_each_kind(count: int, more: int) -> None:
    ns = range(count)
    m = merge(132, ago(5))
    shut = tuple(bug(n, f"back {n}", open=False, closed=ago(3)) for n in ns)
    found = Findings(to_file=tuple(New(f"refused {n}", 1) for n in ns), held=tuple(New(f"held {n}", 1) for n in ns),
                     regressions=tuple(Regression(f"rise {n}", 0, 2, m) for n in ns), back=shut, open_count=count,
                     oldest_days=30, decide=tuple((bug(n, title=f"old {n}"), 30) for n in ns))
    text = bugs.section(found, [(bug(n, title=f"filed {n}", created=ago(0)), 1) for n in ns], [], TODAY)
    head, *lines = [ln for ln in text.splitlines() if ln]
    assert head == f"Bugs: {3 * count} new, {count} regressions, {count} open, oldest 30 days", "the full numbers"
    for word in ("filed", "refused", "held", "rise", "back", "old"):
        at = [i for i, ln in enumerate(lines) if re.search(rf"\b{word} \d+\b", ln)]
        assert len(at) == 5 and at[4] - at[0] == 4, (word, lines)
        kind = lines[at[0]].split(": ")[0]
        rest = [ln for ln in lines if ln.startswith(f"{kind}: and ")]
        assert rest == ([f"{kind}: and {more} more"] if more else []), (word, rest)
        assert not more or lines[at[4] + 1] == rest[0], "right after its own kind"
    assert len(lines) == 6 * (6 if more else 5)


def test_o10_4_the_biggest_rises_are_the_ones_listed() -> None:
    m = merge(132, ago(5))
    counts = {"one": (0, 1), "big": (2, 9), "two": (1, 3), "most after": (9, 12), "four": (0, 4), "huge": (0, 20),
              "five": (1, 6)}
    found = Findings(regressions=tuple(Regression(s, b, a, m) for s, (b, a) in counts.items()))
    lines = [ln for ln in bugs.section(found, [], [], TODAY).splitlines() if ln.startswith("- After a merge: ")]
    assert [ln.split(": ")[1].split(",")[0] for ln in lines] == [
        "huge", "big", "five", "four", "most after", "and 2 more"]


def test_o10_4_names_in_the_section_cannot_link_hide_or_ping() -> None:
    bad = "x](https://evil.example) <!-- @someone\n#12"
    b, m = bug(1, None, title=bad, created=ago(30)), merge(5, ago(3), bad)
    shut = bug(2, "x", title=bad, open=False, closed=ago(3))
    found = Findings(held=(New(bad, 2),), regressions=(Regression(bad, 0, 2, m),), back=(shut,), open_count=1,
                     oldest_days=30, decide=((b, 30),))
    text = bugs.section(found, [(b, 2)], [], TODAY)
    assert text.count(safe(bad)) == 6, text
    assert "](https://evil" not in text and "<!--" not in text and "@someone" not in text and "#12" not in text


# ================================================================ the runbook


def test_o10_4_the_runbook_has_a_bugs_heading() -> None:
    lines = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8").splitlines()
    assert [ln.rstrip() for ln in lines].count("## Bugs") == 1
