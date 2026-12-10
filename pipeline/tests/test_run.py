"""P1 unit tests for the runner: edition date from --now, fetch state, --kill-after, error line."""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.__main__ import main
from pipeline.ids import story_id

HOST = "news.example.test"
# Laid out as production does: the meter reads every cost.jsonl under <out>/../../ for the month cap.
RUN_DIR = "runs/2026-12-11/v1"
FEED = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>'
    f"<item><title>A</title><link>https://{HOST}/story/a</link><description>lamp</description>"
    "<pubDate>Thu, 10 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>"
)


def setup(tmp_path: Path) -> list[str]:
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "wire.xml").write_text(FEED)
    (tmp_path / "sources.yaml").write_text(f'feeds:\n  - {{name: Wire, topic: india, url: "https://{HOST}/f"}}\n')
    # P2: the run now clusters before stopping, so it needs the recorded cluster reply.
    (tmp_path / "replies").mkdir()
    reply = {"clusters": [{"urls": [f"https://{HOST}/story/a"]}]}
    (tmp_path / "replies" / "cluster-0.json").write_text(json.dumps({
        "prompt_version": "cluster_v1", "model": "claude-haiku-5-5", "request_id": "req_cluster_0",
        "response": {"content": [{"type": "text", "text": json.dumps(reply)}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 10, "output_tokens": 5}},
    }))
    # P3: the run now scores before stopping, so it needs the recorded score reply too.
    scores = {"scores": [{"cluster_id": story_id(f"https://{HOST}/story/a"), "topic": "India", "score": 7,
                          "excluded": False, "reason": "7 to 8: synthetic", "continues": None, "new_fact": None}]}
    (tmp_path / "replies" / "score-0.json").write_text(json.dumps({
        "prompt_version": "score_v1", "model": "claude-haiku-5-5", "request_id": "req_score_0",
        "response": {"content": [{"type": "text", "text": json.dumps(scores)}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 10, "output_tokens": 5}},
    }))
    return [
        "run", "--sources", str(tmp_path / "sources.yaml"), "--feeds", str(tmp_path / "feeds"),
        "--replies", str(tmp_path / "replies"), "--out", str(tmp_path / RUN_DIR),
    ]


def test_kill_after_fetch_exits_9_with_state_and_no_summary(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-10T23:37:00+00:00", "--kill-after", "fetch"]) == 9
    state = json.loads((tmp_path / RUN_DIR / "state" / "fetch.json").read_text())
    assert [i["url"] for i in state["items"]] == [f"https://{HOST}/story/a"]
    assert not (tmp_path / RUN_DIR / "summary.txt").exists()


def test_fetch_state_is_final_on_restart(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    now = ["--now", "2026-12-11T05:07:00+05:30"]
    assert main([*argv, *now, "--kill-after", "fetch"]) == 9
    (tmp_path / "feeds" / "wire.xml").unlink()  # a re-fetch would now find nothing
    assert main([*argv, *now, "--kill-after", "fetch"]) == 9
    state = json.loads((tmp_path / RUN_DIR / "state" / "fetch.json").read_text())
    assert [i["url"] for i in state["items"]] == [f"https://{HOST}/story/a"]
    rows = (tmp_path / RUN_DIR / "log.jsonl").read_text().splitlines()
    assert [json.loads(r)["id"] for r in rows] == [story_id(f"https://{HOST}/story/a")]


def test_a_full_run_with_only_a_thin_story_ends_empty_with_exit_4(tmp_path: Path) -> None:
    # P7: the one story's text is a single word, so the thin check drops it and validate has 0 stories.
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-11T05:07:00+05:30"]) == 4
    assert (tmp_path / RUN_DIR / "summary.txt").read_text().splitlines() == ["empty: 0 stories"]
    assert not (tmp_path / RUN_DIR / "edition.json").exists()


def test_now_without_an_offset_is_an_error(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-11T05:07:00"]) == 1
    assert "needs an offset" in (tmp_path / RUN_DIR / "summary.txt").read_text()
    assert not (tmp_path / RUN_DIR / "state").exists()


def test_kill_after_score_leaves_score_lines_and_a_restart_makes_no_new_score_call(tmp_path: Path) -> None:
    # P3: the run scores after cluster; score.jsonl is its resume state (TDD section 6).
    argv = setup(tmp_path)
    now = ["--now", "2026-12-11T05:07:00+05:30"]
    assert main([*argv, *now, "--kill-after", "score"]) == 9
    lines = (tmp_path / RUN_DIR / "score.jsonl").read_text().splitlines()
    assert [json.loads(r)["cluster_id"] for r in lines] == [story_id(f"https://{HOST}/story/a")]
    (tmp_path / "replies" / "score-0.json").unlink()  # a new score call would now fail
    assert main([*argv, *now, "--kill-after", "score"]) == 9
    costs = (tmp_path / RUN_DIR / "cost.jsonl").read_text().splitlines()
    assert [json.loads(r)["stage"] for r in costs] == ["cluster", "score"]
