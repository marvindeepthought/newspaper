"""P1 unit tests for the runner: edition date from --now, fetch state, --kill-after, error line."""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.__main__ import main
from pipeline.ids import story_id

HOST = "news.example.test"
FEED = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>'
    f"<item><title>A</title><link>https://{HOST}/story/a</link><description>lamp</description>"
    "<pubDate>Thu, 10 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>"
)


def setup(tmp_path: Path) -> list[str]:
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "wire.xml").write_text(FEED)
    (tmp_path / "sources.yaml").write_text(f'feeds:\n  - {{name: Wire, topic: india, url: "https://{HOST}/f"}}\n')
    return [
        "run", "--sources", str(tmp_path / "sources.yaml"), "--feeds", str(tmp_path / "feeds"),
        "--replies", str(tmp_path / "replies"), "--out", str(tmp_path / "out"),
    ]


def test_kill_after_fetch_exits_9_with_state_and_no_summary(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-10T23:37:00+00:00", "--kill-after", "fetch"]) == 9
    state = json.loads((tmp_path / "out" / "state" / "fetch.json").read_text())
    assert [i["url"] for i in state["items"]] == [f"https://{HOST}/story/a"]
    assert not (tmp_path / "out" / "summary.txt").exists()


def test_fetch_state_is_final_on_restart(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    now = ["--now", "2026-12-11T05:07:00+05:30"]
    assert main([*argv, *now, "--kill-after", "fetch"]) == 9
    (tmp_path / "feeds" / "wire.xml").unlink()  # a re-fetch would now find nothing
    assert main([*argv, *now, "--kill-after", "fetch"]) == 9
    state = json.loads((tmp_path / "out" / "state" / "fetch.json").read_text())
    assert [i["url"] for i in state["items"]] == [f"https://{HOST}/story/a"]
    rows = (tmp_path / "out" / "log.jsonl").read_text().splitlines()
    assert [json.loads(r)["id"] for r in rows] == [story_id(f"https://{HOST}/story/a")]


def test_a_full_run_ends_at_the_first_unbuilt_stage_with_an_error_line(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-11T05:07:00+05:30"]) == 1
    assert (tmp_path / "out" / "summary.txt").read_text().startswith("error: NotImplementedError")


def test_now_without_an_offset_is_an_error(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    assert main([*argv, "--now", "2026-12-11T05:07:00"]) == 1
    assert "needs an offset" in (tmp_path / "out" / "summary.txt").read_text()
    assert not (tmp_path / "out" / "state").exists()
