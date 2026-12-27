"""Issue O7, backup stories fill the edition: red tests from pipeline/README.md "Backup stories (issue O7)".

Black-box through the `python -m pipeline run` CLI, offline on recorded replies and fixture pages, with the
acceptance fixture builder (tests/acceptance/pipeline/scenario.py, imported, never changed). Synthetic words on
news.example.test only; fixed clock (05:07 IST, 11 Dec 2026) and fixed zone (UTC) from the scenario. Each test
is named after its criterion (docs/issues.md, O7-1 to O7-9).
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tests.acceptance.pipeline.scenario import (
    DATE,
    Scenario,
    Story,
    reply_file,
    run_module,
    summary_reply,
)

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]
BASE = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # inside the fetch window
LOG_KEYS = {"stage", "id", "topic", "score", "kept", "decision", "reason"}


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def primaries(n: int = 20, score: int = 9, thin: int = 0, topics: list[str] | None = None) -> list[Story]:
    """`n` kept stories at `score`, at most 6 per topic; the first `thin` have 30 RSS words and no page."""
    topics = topics or [NON_SPORTS[i % 6] for i in range(n)]
    # Older items for later primaries, so select's tie-break (newest first) keeps them in list order.
    return [Story(f"p{i}", topic=topics[i], score=score, rss_words=30 if i < thin else 60, published=at(100 - i))
            for i in range(n)]


def reserve(key: str, topic: str, score: int, rank: int, thin: bool = False) -> Story:
    """A story that ranks below every primary; `rank` sets a newer item for a lower rank, so ties break by it."""
    return Story(key, topic=topic, score=score, rss_words=30 if thin else 60, published=at(300 - rank))


def artifacts(sc: Scenario, version: int = 1) -> Path:
    return sc.tmp / "cwd" / "artifacts" / DATE / f"v{version}"


def reserves_state(sc: Scenario, out: Path | None = None) -> list[dict[str, Any]]:
    path = (out or sc.out) / "state" / "reserves.json"
    assert path.is_file(), f"select writes {path.name} (README, Backup stories)"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"reserves"}, data.keys()
    return list(data["reserves"])


def edition(sc: Scenario, version: int = 1) -> dict[str, Any]:
    path = sc.editions / f"{DATE}.v{version}.json"
    assert path.is_file(), f"published {path.name}"
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def edition_ids(sc: Scenario, version: int = 1) -> list[str]:
    return [s["id"] for s in edition(sc, version)["stories"]]


def promote_rows(sc: Scenario, out: Path | None = None) -> dict[str, dict[str, Any]]:
    path = (out or sc.out) / "log.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    mine = [r for r in rows if r.get("stage") == "promote"]
    by_id = {r["id"]: r for r in mine}
    assert len(by_id) == len(mine), "one promote row per reserve"
    return by_id


def summarise_cost_rows(out: Path) -> int:
    path = out / "cost.jsonl"
    if not path.exists():
        return 0
    return sum(1 for x in path.read_text(encoding="utf-8").splitlines()
               if x.strip() and json.loads(x)["stage"] == "summarise")


def dumped_summarise(sc: Scenario) -> set[str]:
    return {p.name[len("summarise-"):-len(".json")] for p in sc.dump.glob("summarise-*.json")}


def set_reply(sc: Scenario, story: Story, reply: dict[str, Any], output_tokens: int = 200) -> None:
    (sc.replies / f"summarise-{story.id}.json").write_text(
        json.dumps(reply_file("summarise_v1", reply, f"req_summarise_{story.key}", output_tokens=output_tokens)),
        encoding="utf-8")


# --- O7-1: select ranks up to 20 reserves -------------------------------------------------------------


def test_o7_1_select_writes_up_to_20_reserves_in_rank_order_and_leaves_select_state_alone(tmp_path: Path) -> None:
    kept = primaries(score=10)
    # 25 more eligible clusters, rank k = 0..24: score 9 - k // 4, and within a score the newer item first.
    extra = [reserve(f"r{k}", "Tech", 9 - k // 4, k) for k in range(25)]
    excluded = Story("excl", topic="India", score=9, excluded=True, published=at(400))
    below = Story("below", topic="World", score=1, published=at(401))
    sc = Scenario(tmp_path, [*kept, *extra, excluded, below]).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    got = reserves_state(sc)
    assert [s["story_id"] for s in got] == [s.id for s in extra[:20]], "the next 20 eligible, in rank order"
    assert [s["score"] for s in got] == [s.score for s in extra[:20]]
    assert all(set(s) >= {"cluster_id", "story_id", "topic", "score", "is_update", "sources"} for s in got)
    state = sc.state("select")
    assert set(state) == {"stories"}, "state/select.json keeps its shape"
    assert {s["story_id"] for s in state["stories"]} == {s.id for s in kept}
    rows = {row["id"]: row for row in sc.log("select")}
    assert len(sc.log("select")) == len(kept) + len(extra) + 2, "select still logs every cluster once"
    for s in extra:
        assert rows[s.id]["decision"] == "cap" and rows[s.id]["kept"] is False, rows[s.id]


def test_o7_1_topic_and_sports_capped_clusters_are_reserves_too(tmp_path: Path) -> None:
    kept = primaries(n=8, score=9, topics=["India"] * 6 + ["Sports"] * 2)
    capped = [reserve("ind-extra", "India", 8, 0), reserve("sp-extra", "Sports", 7, 1)]
    sc = Scenario(tmp_path, [*kept, *capped]).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    assert [s["story_id"] for s in reserves_state(sc)] == [s.id for s in capped]
    rows = {row["id"]: row for row in sc.log("select")}
    assert rows[capped[0].id]["decision"] == "topic_cap"
    assert rows[capped[1].id]["decision"] == "sports_cap"


def test_o7_1_twenty_or_fewer_eligible_means_an_empty_reserve_list(tmp_path: Path) -> None:
    sc = Scenario(tmp_path, primaries(n=7, score=8)).write()

    r = sc.run("--kill-after", "select")

    assert r.returncode == 9, r.describe()
    assert reserves_state(sc) == []


# --- O7-2: refill to 20 from reserves, in reserve order ------------------------------------------------


def test_o7_2_thin_and_failed_stories_are_refilled_to_20_from_reserves(tmp_path: Path) -> None:
    kept = primaries(thin=3)
    res = [reserve(f"r{k}", NON_SPORTS[k], 8 - k, k) for k in range(6)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    set_reply(sc, kept[5], {"headline": "x"})  # invalid twice: summary_failed

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert sc.summary_line().startswith("ok 20 stories"), sc.summary_line()
    survivors = [s.id for s in kept[3:] if s is not kept[5]]
    assert edition_ids(sc) == survivors + [s.id for s in res[:4]], "16 survivors, then 4 reserves in order"


def test_o7_2_reserve_order_is_respected_and_a_failing_reserve_is_passed_over(tmp_path: Path) -> None:
    kept = primaries(thin=2)
    # Same score and topic: rank order comes from the newer item (reserve()).
    res = [reserve(f"r{k}", "Science", 7, k) for k in range(5)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    set_reply(sc, res[0], {"headline": "x"})

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert [s["story_id"] for s in reserves_state(sc)] == [s.id for s in res]
    ids = edition_ids(sc)
    assert len(ids) == 20
    assert ids[-2:] == [res[1].id, res[2].id], "the next reserves in rank order replace the failed one"
    assert res[0].id not in ids and res[3].id not in ids


def test_o7_2_a_promoted_reserve_takes_its_rank_place_in_the_edition(tmp_path: Path) -> None:
    india = [Story(f"ind{i}", topic="India", score=9, rss_words=30 if i == 0 else 60, published=at(100 - i))
             for i in range(6)]
    others = [Story(f"o{i}", topic=NON_SPORTS[1 + i % 5], score=7, published=at(50 - i)) for i in range(14)]
    topic_capped = reserve("ind-top", "India", 8, 0)  # outranks the score-7 stories; select's topic cap stopped it
    sc = Scenario(tmp_path, [*india, *others, topic_capped]).write()

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert [s["story_id"] for s in reserves_state(sc)] == [topic_capped.id]
    assert edition_ids(sc) == [s.id for s in india[1:]] + [topic_capped.id] + [s.id for s in others], (
        "select's rank order, the promoted reserve in its rank place")


# --- O7-3: caps hold on the published set ---------------------------------------------------------------


def test_o7_3_topic_cap_sports_cap_and_20_hold_after_promotion(tmp_path: Path) -> None:
    topics = ["India"] * 6 + ["Sports"] * 2 + ["World"] * 6 + ["Business"] * 6
    kept = primaries(topics=topics)
    # Thin: one India, one Sports, two World → 16 in: India 5, Sports 1, World 4, Business 6.
    for i in (0, 6, 8, 9):
        kept[i].rss_words = 30
    biz = reserve("biz", "Business", 8, 0)
    ind_a, ind_b = reserve("ind-a", "India", 8, 1), reserve("ind-b", "India", 8, 2)
    sp_a, sp_b = reserve("sp-a", "Sports", 7, 3), reserve("sp-b", "Sports", 7, 4)
    world = reserve("world", "World", 6, 5)
    tech_a, tech_b = reserve("tech-a", "Tech", 5, 6), reserve("tech-b", "Tech", 4, 7)
    res = [biz, ind_a, ind_b, sp_a, sp_b, world, tech_a, tech_b]
    sc = Scenario(tmp_path, [*kept, *res]).write()

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert [s["story_id"] for s in reserves_state(sc)] == [s.id for s in res]
    stories = edition(sc)["stories"]
    assert len(stories) == 20
    topics_in = Counter(s["topic"] for s in stories)
    assert topics_in["Sports"] == 2 and max(topics_in.values()) <= 6, topics_in
    assert {s["id"] for s in stories} >= {ind_a.id, sp_a.id, world.id, tech_a.id}
    assert {s["id"] for s in stories}.isdisjoint({biz.id, ind_b.id, sp_b.id, tech_b.id})
    rows = promote_rows(sc)
    assert {k: rows[s.id]["reason"] for k, s in
            {"biz": biz, "ind_b": ind_b, "sp_b": sp_b, "tech_b": tech_b}.items()} == {
        "biz": "topic_cap", "ind_b": "topic_cap", "sp_b": "sports_cap", "tech_b": "not_needed"}


# --- O7-4: lazy -----------------------------------------------------------------------------------------


def test_o7_4_unneeded_reserves_get_no_full_text_and_no_summarise_request(tmp_path: Path) -> None:
    kept = primaries(thin=2)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(6)]
    sc = Scenario(tmp_path, [*kept, *res]).write()

    r = sc.run("--dump-requests", str(sc.dump))

    assert r.returncode == 0, r.describe()
    assert dumped_summarise(sc) == {s.id for s in kept[2:]} | {res[0].id, res[1].id}
    assert summarise_cost_rows(sc.out) == 20, "one summarise call per published story, none for unused reserves"
    path = artifacts(sc) / "reserve_full_text.json"
    assert path.is_file(), "reserve bodies go to the artifact folder"
    bodies = json.loads(path.read_text(encoding="utf-8"))["bodies"]
    assert [b["story_id"] for b in bodies] == [res[0].id, res[1].id], "full text only for the reserves tried"
    full = json.loads((artifacts(sc) / "full_text.json").read_text(encoding="utf-8"))["bodies"]
    assert [b["story_id"] for b in full] == [s.id for s in kept], "full_text.json still holds the kept stories"
    thin_ids = {row["id"] for row in sc.log("thin_check")}
    assert thin_ids == {kept[0].id, kept[1].id}


def test_o7_4_a_full_edition_tries_no_reserve(tmp_path: Path) -> None:
    kept = primaries()
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(3)]
    sc = Scenario(tmp_path, [*kept, *res]).write()

    r = sc.run("--dump-requests", str(sc.dump))

    assert r.returncode == 0, r.describe()
    assert len(reserves_state(sc)) == 3
    assert dumped_summarise(sc) == {s.id for s in kept}
    assert summarise_cost_rows(sc.out) == 20
    assert {row["reason"] for row in promote_rows(sc).values()} == {"not_needed"}


# --- O7-5: logging --------------------------------------------------------------------------------------


def test_o7_5_every_reserve_gets_one_promote_row_in_the_log_row_schema(tmp_path: Path) -> None:
    kept = primaries(thin=3)
    res = [reserve("r0", "Tech", 8, 0, thin=True), reserve("r1", "Tech", 7, 1), reserve("r2", "Tech", 6, 2),
           reserve("r3", "Tech", 5, 3), reserve("r4", "Tech", 4, 4), reserve("r5", "Tech", 3, 5)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    set_reply(sc, res[1], {"headline": "x"})

    r = sc.run()

    assert r.returncode == 0, r.describe()
    rows = promote_rows(sc)
    assert set(rows) == {s.id for s in res}
    for row in rows.values():
        assert set(row) == LOG_KEYS, row
        assert row["kept"] is (row["decision"] == "promoted"), row
        assert row["decision"] in ("promoted", "reserve_unused"), row
    want = {res[0].id: ("reserve_unused", "thin_source"), res[1].id: ("reserve_unused", "summary_failed"),
            res[5].id: ("reserve_unused", "not_needed")}
    for sid, (decision, reason) in want.items():
        assert (rows[sid]["decision"], rows[sid]["reason"]) == (decision, reason), rows[sid]
    for s in res[2:5]:
        assert rows[s.id]["decision"] == "promoted", rows[s.id]
        assert (rows[s.id]["topic"], rows[s.id]["score"]) == (s.topic, s.score)
    assert res[0].id in {row["id"] for row in sc.log("thin_check") if row["decision"] == "thin_source"}
    assert res[1].id in {row["id"] for row in sc.log("summarise") if row["decision"] == "summary_failed"}
    # Promote rows come after summarise's, in reserve order.
    lines = [json.loads(x) for x in (sc.out / "log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    order = [row["id"] for row in lines if row["stage"] == "promote"]
    assert order == [s.id for s in res]


# --- O7-6: no usable reserves ---------------------------------------------------------------------------


def test_o7_6_no_usable_reserves_publishes_fewer_and_alerts_thin(tmp_path: Path) -> None:
    kept = primaries(thin=16)
    res = [reserve(f"r{k}", "Tech", 8 - k, k, thin=True) for k in range(3)]
    sc = Scenario(tmp_path, [*kept, *res]).write()

    r = sc.run()

    assert r.returncode == 6, r.describe()
    assert sc.summary_line() == "thin 4 stories"
    assert edition_ids(sc) == [s.id for s in kept[16:]]
    rows = promote_rows(sc)
    assert {(row["decision"], row["reason"]) for row in rows.values()} == {("reserve_unused", "thin_source")}
    assert set(rows) == {s.id for s in res}


# --- O7-7: cost cap mid-promotion -----------------------------------------------------------------------


def test_o7_7_cost_cap_during_promotion_ends_it_and_publishes_what_is_done(tmp_path: Path) -> None:
    kept = primaries(thin=3)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(5)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    # r0's recorded usage costs well over $1, so the meter refuses the next call (r1's).
    set_reply(sc, res[0], summary_reply(res[0], 40), output_tokens=50_000_000)

    r = sc.run()

    # His card (27 Dec, "Yes, 40 pages; publish and alert"): published AND alerted, exit 7 (O7-10).
    assert r.returncode == 7, r.describe()
    assert sc.summary_line().startswith("cost-cap-published: cost-cap run: "), sc.summary_line()
    assert sc.summary_line().endswith("; ok 18 stories"), sc.summary_line()
    assert edition_ids(sc) == [s.id for s in kept[3:]] + [res[0].id]
    assert (sc.out / "edition.json").is_file()
    rows = promote_rows(sc)
    assert rows[res[0].id]["decision"] == "promoted"
    for s in res[1:]:
        assert rows[s.id]["decision"] == "reserve_unused", rows[s.id]
        assert rows[s.id]["reason"].startswith("cost-cap run: "), rows[s.id]
    assert summarise_cost_rows(sc.out) == 18, "no call after the cap"


# --- O7-8: resume and rerun -----------------------------------------------------------------------------


def promoted_scenario(tmp_path: Path) -> tuple[Scenario, list[Story], list[Story]]:
    kept = primaries(thin=2)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(4)]
    return Scenario(tmp_path, [*kept, *res]).write(), kept, res


def test_o7_8_restart_after_publishing_makes_no_call_and_keeps_the_edition(tmp_path: Path) -> None:
    sc, kept, res = promoted_scenario(tmp_path)
    first = sc.run()
    assert first.returncode == 0, first.describe()
    published = (sc.editions / f"{DATE}.v1.json").read_bytes()
    costs = (sc.out / "cost.jsonl").read_text(encoding="utf-8")
    log_before = (sc.out / "log.jsonl").read_text(encoding="utf-8")
    assert edition_ids(sc)[-2:] == [res[0].id, res[1].id]

    again = sc.run()

    assert again.returncode == 0, again.describe()
    assert (sc.out / "cost.jsonl").read_text(encoding="utf-8") == costs, "no model call on the restart"
    assert (sc.editions / f"{DATE}.v1.json").read_bytes() == published
    assert (sc.out / "log.jsonl").read_text(encoding="utf-8").startswith(log_before), "log is append-only"


def test_o7_8_default_rerun_writes_v2_with_the_same_promotions_and_leaves_v1(tmp_path: Path) -> None:
    sc, kept, res = promoted_scenario(tmp_path)
    assert sc.run().returncode == 0
    v1_edition = (sc.editions / f"{DATE}.v1.json").read_bytes()
    v1_files = {p: p.read_bytes() for p in sc.out.rglob("*") if p.is_file()}

    r = run_module("pipeline", sc.args("--rerun"), cwd=sc.tmp / "cwd")

    assert r.returncode == 0, r.describe()
    v2 = sc.runs / DATE / "v2"
    assert edition_ids(sc, 2) == edition_ids(sc, 1)
    assert res[0].id in edition_ids(sc, 2) and res[1].id in edition_ids(sc, 2)
    assert reserves_state(sc, v2) == reserves_state(sc)
    rows = promote_rows(sc, v2)
    assert set(rows) == {s.id for s in res}
    assert (sc.editions / f"{DATE}.v1.json").read_bytes() == v1_edition
    assert {p: p.read_bytes() for p in sc.out.rglob("*") if p.is_file()} == v1_files, "v1 is never written"


def test_o7_8_rerun_from_validate_reuses_reserves_and_makes_no_model_call(tmp_path: Path) -> None:
    sc, kept, res = promoted_scenario(tmp_path)
    assert sc.run().returncode == 0

    r = run_module("pipeline", sc.args("--rerun", "--from", "validate"), cwd=sc.tmp / "cwd")

    assert r.returncode == 0, r.describe()
    v2 = sc.runs / DATE / "v2"
    assert summarise_cost_rows(v2) == 0 and not [
        x for x in ((v2 / "cost.jsonl").read_text(encoding="utf-8").splitlines() if (v2 / "cost.jsonl").exists()
                    else []) if x.strip()], "no model call"
    assert reserves_state(sc, v2) == reserves_state(sc), "state/reserves.json is reused"
    assert (artifacts(sc, 2) / "reserve_full_text.json").is_file()
    assert edition_ids(sc, 2) == edition_ids(sc, 1)
    assert {r_["decision"] for r_ in promote_rows(sc, v2).values()} == {"promoted", "reserve_unused"}


# --- O7-9: replay without a recorded reply for a reserve ------------------------------------------------


def test_o7_9_a_reserve_with_no_recorded_reply_is_skipped_not_an_error(tmp_path: Path) -> None:
    kept = primaries(thin=2)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(4)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    (sc.replies / f"summarise-{res[0].id}.json").unlink()

    r = sc.run()

    assert r.returncode == 0, r.describe()
    assert sc.summary_line().startswith("ok 20 stories"), sc.summary_line()
    assert edition_ids(sc)[-2:] == [res[1].id, res[2].id]
    rows = promote_rows(sc)
    assert (rows[res[0].id]["decision"], rows[res[0].id]["reason"]) == ("reserve_unused", "no_recorded_reply")
    summarised = [json.loads(x)["story_id"] for x in (sc.out / "summary.jsonl").read_text(encoding="utf-8")
                  .splitlines() if x.strip()]
    assert res[0].id not in summarised


# --- O7-10: a cost cap during promotion publishes AND alerts (exit 7) -----------------------------------
# His card, 27 Dec 14:31Z, "Yes, 40 pages; publish and alert" (docs/decisions.md Locked line). Contract:
# pipeline/README.md "Backup stories (issue O7)", Budget, and "Alert output": `summary.txt` is
# `cost-cap-published: <str(error)>; <health line>`, exit `run.EXIT_COST_CAP_PUBLISHED` (7), overriding 0/5/6.


def capped_promotion(tmp_path: Path, thin: int) -> tuple[Scenario, list[Story], list[Story]]:
    """`thin` kept stories are dropped; r0 is promoted, and its recorded usage makes the meter refuse r1."""
    kept = primaries(thin=thin)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(4)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    set_reply(sc, res[0], summary_reply(res[0], 40), output_tokens=50_000_000)
    return sc, kept, res


def test_o7_10_run_defines_exit_cost_cap_published_as_7() -> None:
    from pipeline import run

    assert getattr(run, "EXIT_COST_CAP_PUBLISHED", None) == 7, "run.EXIT_COST_CAP_PUBLISHED = 7 (README, Alert output)"
    others = {run.EXIT_OK, run.EXIT_ERROR, run.EXIT_COST_CAP, run.EXIT_INVALID, run.EXIT_EMPTY,
              run.EXIT_SOURCE_DOWN, run.EXIT_THIN, run.EXIT_KILLED}
    assert 7 not in others, others


def test_o7_10_cost_cap_in_promotion_summary_is_the_error_then_the_ok_line_exit_7(tmp_path: Path) -> None:
    sc, kept, res = capped_promotion(tmp_path, thin=3)

    r = sc.run()

    assert r.returncode == 7, r.describe()
    rows = promote_rows(sc)
    cap_line = rows[res[1].id]["reason"]
    assert cap_line.startswith("cost-cap run: $"), rows[res[1].id]
    assert sc.summary_line() == f"cost-cap-published: {cap_line}; ok 18 stories"
    assert sc.published() == [sc.editions / f"{DATE}.v1.json"], "the edition made so far is published"
    assert edition_ids(sc) == [s.id for s in kept[3:]] + [res[0].id]
    # The promote rows are unchanged by the alert: r0 promoted, every later reserve names the cap.
    assert rows[res[0].id]["decision"] == "promoted"
    assert [(rows[s.id]["decision"], rows[s.id]["reason"]) for s in res[1:]] == [("reserve_unused", cap_line)] * 3


def test_o7_10_cost_cap_in_promotion_overrides_thin_exit_6_with_7(tmp_path: Path) -> None:
    sc, kept, res = capped_promotion(tmp_path, thin=17)

    r = sc.run()

    assert r.returncode == 7, r.describe()
    cap_line = promote_rows(sc)[res[1].id]["reason"]
    assert sc.summary_line() == f"cost-cap-published: {cap_line}; thin 4 stories"
    assert edition_ids(sc) == [s.id for s in kept[17:]] + [res[0].id]


def test_o7_10_cost_cap_in_promotion_overrides_source_down_exit_5_with_7(tmp_path: Path) -> None:
    sc, kept, res = capped_promotion(tmp_path, thin=3)
    # A second feed with no feed file fails this run; its count was 2, so it reaches 3: source-down.
    with sc.sources.open("a", encoding="utf-8") as f:
        f.write('  - {name: Beta Daily, topic: india, url: "https://beta.example.test/feed.rss"}\n')
    health = tmp_path / "feed-health.json"
    health.write_text(json.dumps({"beta-daily": 2}), encoding="utf-8")

    r = sc.run("--health", str(health))

    assert r.returncode == 7, r.describe()
    cap_line = promote_rows(sc)[res[1].id]["reason"]
    assert sc.summary_line() == f"cost-cap-published: {cap_line}; source-down: beta-daily"
    assert json.loads(health.read_text(encoding="utf-8"))["beta-daily"] == 3
    assert sc.published(), "published before the alert"


def test_o7_10_cost_cap_before_promotion_stays_exit_2_and_publishes_nothing(tmp_path: Path) -> None:
    """Guard (green before and after O7-10): a cap while summarising the kept stories is the old exit 2."""
    kept = primaries(thin=3)
    res = [reserve(f"r{k}", "Tech", 8 - k, k) for k in range(4)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    set_reply(sc, kept[3], summary_reply(kept[3], 3), output_tokens=50_000_000)

    r = sc.run()

    assert r.returncode == 2, r.describe()
    assert sc.summary_line().startswith("cost-cap run: $"), sc.summary_line()
    assert not sc.summary_line().startswith("cost-cap-published"), sc.summary_line()
    assert sc.published() == [], "nothing published"
    assert not (sc.out / "edition.json").exists()


# --- O7-11: reserves have their own 20-page cap ---------------------------------------------------------
# Contract: pipeline/README.md "Backup stories", The page cap: `promote.MAX_RESERVE_PAGES` (20), read when
# promotion runs, counts reserve pages (requested online, `--pages` files read offline) separately from
# full_text's `fulltext.MAX_PAGES` (20); a reserve past it uses its RSS text with no request.

CAPPED_LAUNCHER = """\
import runpy
import pipeline.promote as promote
promote.MAX_RESERVE_PAGES = 2
runpy.run_module("pipeline", run_name="__main__", alter_sys=True)
"""


def test_o7_11_reserve_page_cap_is_20_and_separate_from_full_texts() -> None:
    from pipeline import fulltext, promote

    assert fulltext.MAX_PAGES == 20, "the kept stories' cap is unchanged"
    assert getattr(promote, "MAX_RESERVE_PAGES", None) == 20, "promote.MAX_RESERVE_PAGES = 20 (README, The page cap)"


def test_o7_11_reserves_past_their_page_cap_use_rss_after_kept_stories_used_20_pages(tmp_path: Path) -> None:
    # 20 kept stories, each with a page file (20 pages read for kept stories); the first 5 pages are thin.
    kept = [Story(f"p{i}", topic=NON_SPORTS[i % 6], score=9, rss_words=30 if i < 5 else 60, published=at(100 - i),
                  page_text=" ".join(f"keptword{i}x{j}" for j in range(30 if i < 5 else 80))) for i in range(20)]
    # 5 reserves, RSS text thin (30 words) but a full page (80 words): only a reserve that gets its page passes.
    res = [Story(f"r{k}", topic="Tech", score=8 - k, rss_words=30, published=at(300 - k),
                 page_text=" ".join(f"pageword{k}x{j}" for j in range(80))) for k in range(5)]
    sc = Scenario(tmp_path, [*kept, *res]).write()
    cwd = sc.tmp / "cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    (cwd / "o7_capped_reserve_pages.py").write_text(CAPPED_LAUNCHER, encoding="utf-8")

    r = run_module("o7_capped_reserve_pages", sc.args(), cwd=cwd)

    # Kept stories' 20 pages don't use up the reserves' cap: r0 and r1 get their pages, r2 to r4 don't.
    assert r.returncode == 0, r.describe()
    assert sc.summary_line() == "ok 17 stories", sc.summary_line()
    rows = promote_rows(sc)
    assert [rows[s.id]["decision"] for s in res] == ["promoted", "promoted"] + ["reserve_unused"] * 3, rows
    assert {rows[s.id]["reason"] for s in res[2:]} == {"thin_source"}, rows
    bodies = json.loads((artifacts(sc) / "reserve_full_text.json").read_text(encoding="utf-8"))["bodies"]
    from_rss = {b["story_id"]: b["from_rss"] for b in bodies}
    assert [from_rss.get(s.id) for s in res] == [False, False, True, True, True], from_rss
    assert edition_ids(sc) == [s.id for s in kept[5:]] + [res[0].id, res[1].id]
