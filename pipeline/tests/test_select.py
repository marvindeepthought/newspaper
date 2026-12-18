"""P4 unit tests for the select stage (pipeline/selection.py), written from the issue's criteria,
PRD section 5.2, TDD section 6 stage 4 and the stage's contract (its module docstring) only.

Select is code only: no model call, no recordings. Fixtures are synthetic (made-up words on a
made-up host), never fetched article text. No test opens a socket (pytest-socket).
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pipeline import selection
from pipeline.__main__ import main
from pipeline.ids import story_id
from pipeline.models import Cluster, ClusterOutput, FeedItem, RunContext, Score, ScoreOutput, SelectOutput

HOST = "https://news.example.test/story/"
BASE = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]
T = selection.THRESHOLD  # 6 until E4's card of 18 Dec ("Filter low, rank for the 20"), then 2
BELOW, FURTHER_BELOW = T - 1, max(T - 2, 0)  # scores under the threshold, whatever it is


# --- fixtures -------------------------------------------------------------------------------------


class Fx:
    """Builds clusters and their scores; each new cluster's items are a minute newer than the last."""

    def __init__(self) -> None:
        self.clusters: list[Cluster] = []
        self.scores: list[Score] = []
        self.minute = 0

    def add(self, key: str, topic: str = "India", score: int = 8, excluded: bool = False,
            continues: str | None = None, new_fact: str | None = None, sources: int = 1,
            minutes: int | None = None, reason: str | None = None, scored: bool = True) -> str:
        when = self.minute if minutes is None else minutes
        self.minute += 1
        items = [FeedItem(source=f"Wire {n}", url=f"{HOST}{key}-{n}", title=f"Synthetic headline {key}",
                          description="river stone lamp garden", published_at=BASE + timedelta(minutes=when))
                 for n in range(sources)]
        cid = story_id(items[0].url)
        self.clusters.append(Cluster(id=cid, items=items))
        if scored:
            self.scores.append(Score(cluster_id=cid, topic=topic, score=score, excluded=excluded,  # type: ignore[arg-type]
                                     reason=reason or f"synthetic reason for {key}", continues=continues,
                                     new_fact=new_fact))
        return cid

    def run(self, c: RunContext) -> SelectOutput:
        return selection.run(c, ClusterOutput(clusters=self.clusters), ScoreOutput(scores=self.scores))


def ctx(tmp_path: Path) -> RunContext:
    return RunContext(now=datetime(2026, 12, 11, 5, 7, tzinfo=UTC), edition_date=date(2026, 12, 11),
                      edition_version=1, feeds_dir=tmp_path / "feeds", out_dir=tmp_path / "runs" / "2026-12-11" / "v1")


def log(c: RunContext) -> list[dict[str, Any]]:
    path = c.out_dir / "log.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    return [r for r in rows if r.get("stage") == "select"]


def decisions(c: RunContext) -> dict[str, str]:
    return {r["id"]: r["decision"] for r in log(c)}


def ids(out: SelectOutput) -> list[str]:
    return [s.cluster_id for s in out.stories]


# --- criterion 1: threshold, cap 20, sports cap 2, no excluded, highest first ---------------------------


def test_criterion_1_thirty_clusters_threshold_cap_20_two_sports_no_excluded_highest_first(tmp_path: Path) -> None:
    fx = Fx()
    sports = [fx.add(f"sport{i}", topic="Sports", score=s) for i, s in enumerate([10, 9, 8, 7])]
    excluded = [fx.add(f"excluded{i}", topic="India", score=s, excluded=True) for i, s in enumerate([10, 9, 8])]
    below = [fx.add(f"below{i}", topic="World", score=s) for i, s in enumerate([BELOW, FURTHER_BELOW])]
    strong = [fx.add(f"strong{i}", topic=NON_SPORTS[i % 6], score=10 - (i // 6)) for i in range(18)]
    edge = [fx.add(f"edge{i}", topic=NON_SPORTS[i], score=T) for i in range(3)]
    assert len(fx.clusters) == 30
    c = ctx(tmp_path)

    out = fx.run(c)

    assert set(ids(out)) == set(strong) | set(sports[:2])
    assert len(out.stories) == 20
    scores = [s.score for s in out.stories]
    assert scores == sorted(scores, reverse=True)
    assert min(scores) >= selection.THRESHOLD
    assert sum(1 for s in out.stories if s.topic == "Sports") == 2
    assert not set(ids(out)) & set(excluded)
    d = decisions(c)
    assert {d[i] for i in excluded} == {"excluded"}
    assert {d[i] for i in below} == {"threshold"}
    assert {d[i] for i in sports[2:]} == {"sports_cap"}
    assert {d[i] for i in edge} == {"cap"}


def test_criterion_1_excluded_never_goes_in_whatever_its_score(tmp_path: Path) -> None:
    fx = Fx()
    top = fx.add("excluded-ten", score=10, excluded=True)
    rest = [fx.add(f"fresh{i}", topic=NON_SPORTS[i], score=7) for i in range(6)]
    c = ctx(tmp_path)
    out = fx.run(c)
    assert top not in ids(out)
    assert set(ids(out)) == set(rest)
    assert decisions(c)[top] == "excluded"


# --- criterion 2: the floor of 5 ------------------------------------------------------------------------


def test_criterion_2_three_above_threshold_fills_to_5_with_next_highest_eligible(tmp_path: Path) -> None:
    fx = Fx()
    above = [fx.add(f"above{i}", topic=NON_SPORTS[i], score=s) for i, s in enumerate([9, 8, 7])]
    excluded = fx.add("excluded", topic="India", score=BELOW, excluded=True)
    # Below the threshold: the fill ranks above the rest on score where the threshold leaves room
    # (6: 5 over 4), else on source count (2: 1 over 0 has no room for a lower rest).
    fill = [fx.add(f"fill{i}", topic=NON_SPORTS[3 + i], score=BELOW, sources=3 - i) for i in range(2)]
    rest = [fx.add(f"rest{i}", topic="World", score=FURTHER_BELOW) for i in range(2)]
    c = ctx(tmp_path)

    out = fx.run(c)

    assert ids(out) == above + fill
    d = decisions(c)
    assert d[excluded] == "excluded"
    assert {d[i] for i in rest} == {"threshold"}
    assert {d[i] for i in above + fill} == {"kept"}


def test_criterion_2_floor_takes_every_eligible_when_fewer_than_5_exist(tmp_path: Path) -> None:
    fx = Fx()
    a = fx.add("a", topic="India", score=7)
    b = fx.add("b", topic="World", score=2)
    x = fx.add("x", topic="World", score=9, excluded=True)
    c = ctx(tmp_path)
    out = fx.run(c)
    assert ids(out) == [a, b]
    assert decisions(c)[x] == "excluded"


def test_criterion_2_floor_still_honours_the_sports_cap(tmp_path: Path) -> None:
    fx = Fx()
    sports = [fx.add(f"sport{i}", topic="Sports", score=s) for i, s in enumerate([9, 5, 5, 4])]
    world = fx.add("world", topic="World", score=3)
    c = ctx(tmp_path)
    out = fx.run(c)
    # sport2 ties sport1 on score and source count and is newer, so the floor takes it first.
    assert ids(out) == [sports[0], sports[2], world]
    d = decisions(c)
    assert d[sports[1]] == "sports_cap" and d[sports[3]] == "sports_cap"


def test_criterion_2_no_floor_when_5_pass_the_threshold(tmp_path: Path) -> None:
    fx = Fx()
    above = [fx.add(f"above{i}", topic=NON_SPORTS[i], score=T) for i in range(5)]
    below = fx.add("below", topic="Science", score=BELOW)
    c = ctx(tmp_path)
    out = fx.run(c)
    assert set(ids(out)) == set(above)
    assert decisions(c)[below] == "threshold"


# --- criterion 4: continuing stories --------------------------------------------------------------------


def test_criterion_4_continuing_story_without_new_fact_dropped_with_one_kept_as_update(tmp_path: Path) -> None:
    fx = Fx()
    none = fx.add("follow-up-none", topic="India", score=9, continues="aaaaaaaaaaaaaaaa", new_fact=None)
    fact = "Synthetic council approves the second phase"
    new = fx.add("follow-up-new", topic="World", score=8, continues="bbbbbbbbbbbbbbbb", new_fact=fact)
    fresh = [fx.add(f"fresh{i}", topic=NON_SPORTS[i], score=9 - i % 3) for i in range(6)]
    c = ctx(tmp_path)

    out = fx.run(c)

    by_id = {s.cluster_id: s for s in out.stories}
    assert none not in by_id
    assert by_id[new].is_update is True
    assert by_id[new].new_fact == fact
    for f in fresh:
        assert by_id[f].is_update is False
        assert by_id[f].new_fact is None
    d = decisions(c)
    assert d[none] == "no_new_fact"
    assert d[new] == "update"


def test_criterion_4_floor_never_takes_back_a_continuing_story_with_no_new_fact(tmp_path: Path) -> None:
    fx = Fx()
    none = fx.add("follow-up-none", score=9, continues="aaaaaaaaaaaaaaaa", new_fact=None)
    fresh = [fx.add(f"fresh{i}", topic=NON_SPORTS[i], score=7) for i in range(2)]
    c = ctx(tmp_path)
    out = fx.run(c)
    assert set(ids(out)) == set(fresh)
    assert decisions(c)[none] == "no_new_fact"


# --- unit: topic cap 6 and the tie-break -----------------------------------------------------------------


def test_topic_cap_8_tech_above_threshold_keeps_6_and_frees_slots_for_other_topics(tmp_path: Path) -> None:
    fx = Fx()
    tech = [fx.add(f"tech{i}", topic="Tech", score=10) for i in range(8)]
    others = [fx.add(f"other{i}", topic=NON_SPORTS[i % 5 if i % 5 != 4 else 5], score=7) for i in range(16)]
    c = ctx(tmp_path)

    out = fx.run(c)

    kept_tech = [s for s in out.stories if s.topic == "Tech"]
    assert len(kept_tech) == selection.TOPIC_CAP == 6
    assert len(out.stories) == 20
    assert sum(1 for s in out.stories if s.cluster_id in others) == 14, "the 2 freed slots go to other topics"
    d = decisions(c)
    assert sorted(d[t] for t in tech) == ["kept"] * 6 + ["topic_cap"] * 2
    assert sorted(d[o] for o in others) == ["cap"] * 2 + ["kept"] * 14


def test_topic_cap_drops_the_lowest_ranked_of_the_topic(tmp_path: Path) -> None:
    fx = Fx()
    tech = [fx.add(f"tech{i}", topic="Tech", score=10 - i // 2) for i in range(7)]  # 10, 10, 9, 9, 8, 8, 7
    c = ctx(tmp_path)
    out = fx.run(c)
    assert set(ids(out)) == set(tech[:6])
    assert decisions(c)[tech[6]] == "topic_cap"


def test_equal_scores_order_by_source_count_then_newest_item(tmp_path: Path) -> None:
    fx = Fx()
    old_one = fx.add("old-one-source", topic="India", score=8, sources=1, minutes=0)
    new_one = fx.add("new-one-source", topic="World", score=8, sources=1, minutes=50)
    three = fx.add("three-sources", topic="Business", score=8, sources=3, minutes=10)
    two = fx.add("two-sources", topic="Economy", score=8, sources=2, minutes=5)
    higher = fx.add("higher", topic="Science", score=9, sources=1, minutes=1)
    c = ctx(tmp_path)

    out = fx.run(c)

    assert ids(out) == [higher, three, two, new_one, old_one]


def test_source_count_counts_distinct_sources_not_items(tmp_path: Path) -> None:
    fx = Fx()
    items = [FeedItem(source="Same Wire", url=f"{HOST}same-{n}", title="Synthetic headline same",
                      description="river stone", published_at=BASE + timedelta(minutes=n)) for n in range(3)]
    many_items = story_id(items[0].url)
    fx.clusters.append(Cluster(id=many_items, items=items))
    fx.scores.append(Score(cluster_id=many_items, topic="India", score=8, excluded=False, reason="r"))
    two = fx.add("two-sources", topic="World", score=8, sources=2, minutes=0)
    c = ctx(tmp_path)
    out = fx.run(c)
    assert ids(out) == [two, many_items]


# --- unit: every drop has a reason in log.jsonl ------------------------------------------------------------


def test_every_drop_has_a_reason_in_the_log(tmp_path: Path) -> None:
    fx = Fx()
    made = {
        "excluded": fx.add("excluded", score=9, excluded=True, reason="excluded: synthetic crime story"),
        "no_new_fact": fx.add("none", score=9, continues="aaaaaaaaaaaaaaaa"),
        "update": fx.add("update", topic="World", score=9, continues="bbbbbbbbbbbbbbbb", new_fact="a new fact"),
        "threshold": fx.add("low", topic="World", score=BELOW),
    }
    sports = [fx.add(f"sport{i}", topic="Sports", score=9) for i in range(3)]
    tech = [fx.add(f"tech{i}", topic="Tech", score=10) for i in range(7)]
    for i in range(12):
        fx.add(f"rest{i}", topic=NON_SPORTS[i % 4], score=8)
    c = ctx(tmp_path)

    out = fx.run(c)

    rows = log(c)
    assert len(rows) == len(fx.scores), "one select line per scored cluster"
    assert {r["id"] for r in rows} == {s.cluster_id for s in fx.scores}
    reasons = {s.cluster_id: s.reason for s in fx.scores}
    by = {s.cluster_id: s for s in fx.scores}
    kept = set(ids(out))
    for r in rows:
        assert set(r) == {"stage", "id", "topic", "score", "kept", "decision", "reason"}, r
        assert r["decision"] in selection.DECISIONS, r
        assert r["kept"] is (r["id"] in kept), r
        assert r["kept"] is (r["decision"] in ("kept", "update")), r
        assert r["reason"] == reasons[r["id"]], r
        assert r["topic"] == by[r["id"]].topic and r["score"] == by[r["id"]].score, r
    d = decisions(c)
    for decision, cid in made.items():
        assert d[cid] == decision
    assert sorted(d[s] for s in sports) == ["kept", "kept", "sports_cap"]
    assert sorted(d[t] for t in tech) == ["kept"] * 6 + ["topic_cap"]
    seen = {r["decision"] for r in rows}
    assert {"excluded", "threshold", "sports_cap", "topic_cap", "no_new_fact", "cap", "kept", "update"} <= seen


# --- contract: the Selected fields, inputs and the runner ------------------------------------------------


def test_selected_story_id_and_sources_come_from_the_cluster_items(tmp_path: Path) -> None:
    def item(source: str, key: str, hours: int) -> FeedItem:
        return FeedItem(source=source, url=f"{HOST}{key}", title="t", description="d",
                        published_at=BASE + timedelta(hours=hours))

    items = [item("Wire B", "late", 2), item("Wire A", "early", 0), item("Wire B", "mid", 1)]
    cid = story_id(f"{HOST}early")
    fx = Fx()
    fx.clusters.append(Cluster(id=cid, items=items))
    fx.scores.append(Score(cluster_id=cid, topic="Science", score=7, excluded=False, reason="r"))
    out = fx.run(ctx(tmp_path))
    [s] = out.stories
    assert s.cluster_id == cid
    assert s.story_id == story_id(f"{HOST}early")
    assert s.topic == "Science" and s.score == 7 and s.is_update is False
    assert [(x.name, x.url) for x in s.sources] == [("Wire A", f"{HOST}early"), ("Wire B", f"{HOST}mid")]


def test_unscored_cluster_gets_no_line_and_unknown_score_is_ignored(tmp_path: Path) -> None:
    fx = Fx()
    unscored = fx.add("unscored", score=9, scored=False)
    kept = fx.add("kept", score=7)
    fx.scores.append(Score(cluster_id="ffffffffffffffff", topic="India", score=10, excluded=False, reason="r"))
    c = ctx(tmp_path)
    out = fx.run(c)
    assert ids(out) == [kept]
    assert {r["id"] for r in log(c)} == {kept}
    assert unscored not in decisions(c)


def test_no_clusters_selects_nothing(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    out = selection.run(c, ClusterOutput(clusters=[]), ScoreOutput(scores=[]))
    assert out.stories == []
    assert log(c) == []


def test_select_is_code_only_and_makes_no_model_call(tmp_path: Path) -> None:
    fx = Fx()
    fx.add("a", score=7)
    c = ctx(tmp_path)
    fx.run(c)
    assert not (c.out_dir / "cost.jsonl").exists()


def _cli_setup(tmp_path: Path) -> list[str]:
    host = "news.example.test"
    keys = ["a", "b", "c"]
    items = "".join(
        f"<item><title>Synthetic {k}</title><link>https://{host}/story/{k}</link><description>lamp</description>"
        f"<pubDate>Thu, 10 Dec 2026 12:0{n}:00 +0000</pubDate></item>" for n, k in enumerate(keys))
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "wire.xml").write_text(
        f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{items}</channel></rss>')
    (tmp_path / "sources.yaml").write_text(f'feeds:\n  - {{name: Wire, topic: india, url: "https://{host}/f"}}\n')
    (tmp_path / "replies").mkdir()

    def reply(name: str, version: str, body: dict[str, Any]) -> None:
        (tmp_path / "replies" / name).write_text(json.dumps({
            "prompt_version": version, "model": "claude-haiku-5-5", "request_id": f"req_{name}",
            "response": {"content": [{"type": "text", "text": json.dumps(body)}], "stop_reason": "end_turn",
                         "usage": {"input_tokens": 10, "output_tokens": 5}},
        }))

    reply("cluster-0.json", "cluster_v1", {"clusters": [{"urls": [f"https://{host}/story/{k}"]} for k in keys]})
    scores = [{"cluster_id": story_id(f"https://{host}/story/{k}"), "topic": "India", "score": s, "excluded": False,
               "reason": f"synthetic {k}", "continues": None, "new_fact": None}
              for k, s in zip(keys, [9, 3, 7], strict=True)]
    reply("score-0.json", "score_v1", {"scores": scores})
    return ["run", "--now", "2026-12-11T05:07:00+05:30", "--sources", str(tmp_path / "sources.yaml"),
            "--feeds", str(tmp_path / "feeds"), "--replies", str(tmp_path / "replies"),
            "--out", str(tmp_path / "runs" / "2026-12-11" / "v1")]


def test_cli_kill_after_select_writes_state_and_a_restart_reuses_it(tmp_path: Path) -> None:
    argv = _cli_setup(tmp_path)
    out = tmp_path / "runs" / "2026-12-11" / "v1"

    assert main([*argv, "--kill-after", "select"]) == 9

    state = json.loads((out / "state" / "select.json").read_text())
    assert [s["story_id"] for s in state["stories"]] == [
        story_id("https://news.example.test/story/a"), story_id("https://news.example.test/story/c"),
        story_id("https://news.example.test/story/b")], "floor of 5 takes the 3 there are, highest first"
    assert not (out / "summary.txt").exists()
    lines = (out / "log.jsonl").read_text().splitlines()

    assert main([*argv, "--kill-after", "select"]) == 9
    assert (out / "log.jsonl").read_text().splitlines() == lines, "select is final once its state exists"
