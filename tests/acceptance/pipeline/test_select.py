"""PRD section 12, criteria 1, 2, 4 and 5: selection, floor, continuing stories, thin sources.

Each test runs the CLI with --kill-after at the stage the criterion is about and reads
state/select.json and log.jsonl (pipeline/README.md, "Run folder"). Synthetic fixtures only.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pipeline.selection import THRESHOLD
from tests.acceptance.pipeline.scenario import Scenario, Story, edition_story, words

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]


def test_criterion_1_select_keeps_threshold_cap_20_two_sports_no_excluded_highest_first(tmp_path: Path) -> None:
    # 30 scored clusters (threshold selection.THRESHOLD, cap 20, sports cap 2, topic cap 6). The
    # scores are relative to the threshold (2 since his card, 18 Dec, "Filter low, rank for the
    # 20"), so the fixture holds for any threshold from 2 to 6.
    assert 2 <= THRESHOLD <= 6, f"fixture needs two scores below the threshold and edge below 7, not {THRESHOLD}"
    sports = [Story(f"sport{i}", topic="Sports", score=s) for i, s in enumerate([10, 9, 8, 7])]
    excluded = [Story(f"excluded{i}", topic="India", score=s, excluded=True) for i, s in enumerate([10, 9, 8])]
    below = [Story(f"below{i}", topic="World", score=s) for i, s in enumerate([THRESHOLD - 1, THRESHOLD - 2])]
    # 18 eligible non-sports at 8 to 10, three per topic, so the topic cap never binds.
    strong = [Story(f"strong{i}", topic=NON_SPORTS[i % 6], score=10 - (i // 6) % 4) for i in range(18)]
    # 3 eligible at exactly the threshold: below every kept score, so the cap of 20 drops them.
    edge = [Story(f"edge{i}", topic=NON_SPORTS[i], score=THRESHOLD) for i in range(3)]
    stories = sports + excluded + below + strong + edge
    assert len(stories) == 30
    sc = Scenario(tmp_path, stories).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    selected = sc.state("select")["stories"]
    expected_kept = {s.id for s in strong + sports[:2]}
    assert {s["story_id"] for s in selected} == expected_kept
    assert len(selected) == 20
    scores = [s["score"] for s in selected]
    assert scores == sorted(scores, reverse=True), "highest score first"
    assert min(scores) >= THRESHOLD
    assert sum(1 for s in selected if s["topic"] == "Sports") == 2

    rows = {row["id"]: row for row in sc.log("select")}
    assert set(rows) == {s.id for s in stories}, "select logs one line for every cluster"
    assert len(sc.log("select")) == 30
    expected_decision = {
        **{s.id: "excluded" for s in excluded},
        **{s.id: "threshold" for s in below},
        **{s.id: "sports_cap" for s in sports[2:]},
        **{s.id: "cap" for s in edge},
        **{s.id: "kept" for s in strong + sports[:2]},
    }
    for sid, decision in expected_decision.items():
        assert rows[sid]["decision"] == decision, (sid, rows[sid])
        assert rows[sid]["kept"] is (decision == "kept"), (sid, rows[sid])


def test_criterion_2_select_fills_to_floor_of_5_with_next_highest_eligible(tmp_path: Path) -> None:
    # Scores relative to selection.THRESHOLD (2 since his card, 18 Dec), so this holds for any
    # threshold from 2 to 7: three at or above it, the rest below it.
    assert 2 <= THRESHOLD <= 7, f"fixture needs two score levels below the threshold, not {THRESHOLD}"
    above = [Story(f"above{i}", topic=NON_SPORTS[i], score=s) for i, s in enumerate([9, 8, 7])]
    # Scores above every fill story: high enough, but never eligible.
    excluded = Story("excluded", topic="India", score=9, excluded=True)
    # Both fill stories score one below the threshold; the tie goes to the newer item (README
    # rank order), so fill0 is given the newer time and ranks first.
    times = [datetime(2026, 12, 10, 13, m, tzinfo=UTC) for m in (50, 40)]
    fill = [Story(f"fill{i}", topic=NON_SPORTS[3 + i], score=THRESHOLD - 1, published=t) for i, t in enumerate(times)]
    rest = [Story(f"rest{i}", topic="World", score=THRESHOLD - 2) for i in range(2)]
    stories = above + [excluded] + fill + rest
    sc = Scenario(tmp_path, stories).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    selected = sc.state("select")["stories"]
    assert [s["story_id"] for s in selected] == [s.id for s in above + fill], "top 5 eligible, highest first"

    rows = {row["id"]: row for row in sc.log("select")}
    assert set(rows) == {s.id for s in stories}
    for s in above + fill:
        assert rows[s.id]["kept"] is True, rows[s.id]
    for s in [excluded, *rest]:
        assert rows[s.id]["kept"] is False, rows[s.id]
    assert rows[excluded.id]["decision"] == "excluded"
    for s in rest:
        assert rows[s.id]["decision"] == "threshold", rows[s.id]


def test_criterion_4_continuing_story_needs_a_new_fact_and_is_flagged_update(tmp_path: Path) -> None:
    yesterday = [edition_story("yesterday-one", 0), edition_story("yesterday-two", 5)]
    no_new = Story("follow-up-none", topic="India", score=9, continues=yesterday[0]["id"], new_fact=None)
    fact = "Synthetic council approves the second phase"
    with_new = Story("follow-up-new", topic="World", score=8, continues=yesterday[1]["id"], new_fact=fact)
    # Six fresh stories above threshold, so the floor of 5 never has a reason to take the dropped one back.
    fresh = [Story(f"fresh{i}", topic=NON_SPORTS[i], score=9 - i % 3) for i in range(6)]
    sc = Scenario(tmp_path, [no_new, with_new, *fresh], yesterday=yesterday).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    selected = {s["story_id"]: s for s in sc.state("select")["stories"]}
    assert no_new.id not in selected, "a continuing story with no new fact is not selected"
    assert with_new.id in selected, "a continuing story with a new fact is selected"
    assert selected[with_new.id]["is_update"] is True
    assert selected[with_new.id]["new_fact"] == fact
    for s in fresh:
        assert selected[s.id]["is_update"] is False

    rows = {row["id"]: row for row in sc.log("select")}
    assert rows[no_new.id]["kept"] is False
    assert rows[no_new.id]["decision"] == "no_new_fact"
    assert rows[with_new.id]["kept"] is True
    assert rows[with_new.id]["decision"] == "update"


def test_criterion_5_thin_source_under_40_words_after_full_text_is_skipped(tmp_path: Path) -> None:
    # No page file: the full-text attempt fails and the 30-word RSS text is all there is.
    thin_rss = Story("thin-rss-only", topic="India", score=9, rss_words=30)
    # A page that does load, but holds only 30 words too.
    thin_page = Story("thin-page", topic="World", score=9, rss_words=30, page_text=words(30, 11))
    # 30 RSS words but a 60-word page: the full text saves it, so it is not thin.
    saved = Story("page-saves", topic="India", score=9, rss_words=30, page_text=words(60, 17))
    ok = [Story(f"enough{i}", topic=NON_SPORTS[i], score=8, rss_words=60) for i in range(6)]
    sc = Scenario(tmp_path, [thin_rss, thin_page, saved, *ok]).write()

    r = sc.run("--kill-after", "thin_check")

    assert r.returncode == 9, r.describe()
    selected = {s["story_id"] for s in sc.state("select")["stories"]}
    assert {thin_rss.id, thin_page.id, saved.id} <= selected, "all three reach the full-text attempt"
    thin_rows = [row for row in sc.log("thin_check") if row["decision"] == "thin_source"]
    assert {row["id"] for row in thin_rows} == {thin_rss.id, thin_page.id}
    assert all(row["kept"] is False for row in thin_rows)
