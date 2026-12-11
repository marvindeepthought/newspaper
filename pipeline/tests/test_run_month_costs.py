"""O5: the run CLI's `--month-costs <dir>` flag (contract: pipeline/README.md's `--month-costs` row and
"Meter" paragraph; pipeline/run.py `context` docstring: the flag becomes `RunContext.month_cost_dirs`,
in order, and `llm.make_meter` passes it as `Meter(extra_cost_roots=...)`).

Synthetic feed and recorded replies, laid out as pipeline/tests/test_run.py does; no network.

The meter's clock is the wall clock (`datetime.now(UTC)`), so rows meant to be "this month" are
written at the time of the test and five minutes later: whichever UTC month the meter reads in, at
least one of them is in it, and the outcome doesn't depend on when the test runs.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pipeline import llm
from pipeline import run as runner
from pipeline.__main__ import main, parser
from pipeline.ids import story_id

HOST = "news.example.test"
RUN_DIR = "runs/2026-12-11/v1"
NOW = "2026-12-11T05:07:00+05:30"
FEED = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>'
    f"<item><title>A</title><link>https://{HOST}/story/a</link><description>lamp</description>"
    "<pubDate>Thu, 10 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>"
)


def setup(tmp_path: Path) -> list[str]:
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "wire.xml").write_text(FEED)
    (tmp_path / "sources.yaml").write_text(f'feeds:\n  - {{name: Wire, topic: india, url: "https://{HOST}/f"}}\n')
    (tmp_path / "replies").mkdir()
    clusters = {"clusters": [{"urls": [f"https://{HOST}/story/a"]}]}
    (tmp_path / "replies" / "cluster-0.json").write_text(json.dumps({
        "prompt_version": "cluster_v1", "model": "claude-haiku-5-5", "request_id": "req_cluster_0",
        "response": {"content": [{"type": "text", "text": json.dumps(clusters)}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 10, "output_tokens": 5}},
    }))
    scores = {"scores": [{"cluster_id": story_id(f"https://{HOST}/story/a"), "topic": "India", "score": 7,
                          "excluded": False, "reason": "7 to 8: synthetic", "continues": None, "new_fact": None}]}
    (tmp_path / "replies" / "score-0.json").write_text(json.dumps({
        "prompt_version": "score_v1", "model": "claude-haiku-5-5", "request_id": "req_score_0",
        "response": {"content": [{"type": "text", "text": json.dumps(scores)}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 10, "output_tokens": 5}},
    }))
    return [
        "run", "--now", NOW, "--sources", str(tmp_path / "sources.yaml"), "--feeds", str(tmp_path / "feeds"),
        "--replies", str(tmp_path / "replies"), "--out", str(tmp_path / RUN_DIR),
    ]


def this_month_rows(folder: Path, usd_each: float) -> None:
    """Two rows: one now and one 5 minutes on, so one of them is in the meter's UTC month."""
    now = datetime.now(UTC)
    lines = []
    for at in (now, now + timedelta(minutes=5)):
        lines.append(json.dumps({
            "stage": "score", "prompt_version": "score_v1", "model": "claude-haiku-5-5", "input_tokens": 1,
            "output_tokens": 1, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "usd": usd_each,
            "request_id": "req_fixture", "at": at.isoformat(),
        }))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cost.jsonl").write_text("".join(line + "\n" for line in lines))


def summary(tmp_path: Path) -> str:
    return (tmp_path / RUN_DIR / "summary.txt").read_text().strip()


def run_rows(tmp_path: Path) -> list[str]:
    p = tmp_path / RUN_DIR / "cost.jsonl"
    return [line for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


# ---------------------------------------------------------------- criterion: --month-costs wiring


def test_month_costs_flag_becomes_run_context_month_cost_dirs_in_order(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    a, b = tmp_path / "dev-costs", tmp_path / "data" / "runs"
    ctx = runner.context(parser().parse_args([*argv, "--month-costs", str(a), "--month-costs", str(b)]))
    dirs = getattr(ctx, "month_cost_dirs")  # noqa: B009 (added by O5)
    assert [Path(d) for d in dirs] == [a, b]


def test_month_costs_flag_reaches_the_meter_as_extra_cost_roots(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    a, b = tmp_path / "dev-costs", tmp_path / "data" / "runs"
    ctx = runner.context(parser().parse_args([*argv, "--month-costs", str(a), "--month-costs", str(b)]))
    meter = llm.make_meter(ctx)
    assert [Path(d) for d in meter.extra_cost_roots] == [a, b]
    assert meter.out_dir == tmp_path / RUN_DIR


def test_month_costs_dev_rows_reaching_the_cap_stop_the_run_before_any_call(tmp_path: Path) -> None:
    argv = setup(tmp_path)
    this_month_rows(tmp_path / "dev-costs" / "501-9001", usd_each=15.0)
    assert main([*argv, "--month-costs", str(tmp_path / "dev-costs")]) == 2
    assert summary(tmp_path).startswith("cost-cap month: $"), summary(tmp_path)
    assert run_rows(tmp_path) == [], "the cluster call is never made"


def test_month_costs_a_missing_folder_counts_zero(tmp_path: Path) -> None:
    """Same run as test_run's thin-story case (exit 4, empty edition), with a folder that isn't there."""
    argv = setup(tmp_path)
    assert main([*argv, "--month-costs", str(tmp_path / "no-such-folder")]) == 4
    assert summary(tmp_path) == "empty: 0 stories"


def test_month_costs_a_file_reached_twice_is_counted_once(tmp_path: Path) -> None:
    """$8 in an earlier run under the runs folder, which is also passed as --month-costs: once is $8
    (the run goes on to exit 4); twice would be $16 and a cost-cap stop."""
    argv = setup(tmp_path)
    this_month_rows(tmp_path / "runs" / "2026-12-10" / "v1", usd_each=4.0)
    assert main([*argv, "--month-costs", str(tmp_path / "runs")]) == 4, summary(tmp_path)
    assert summary(tmp_path) == "empty: 0 stories"
