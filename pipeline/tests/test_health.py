"""P9 unit tests for the health step (pipeline/health.py) and its call from `run.finish`, written from
the issue's criteria and the contract in pipeline/health.py's module docstring, `run.finish`'s
docstring and pipeline/README.md "Alert output" only.

Issue P9 criteria covered here:
- Unit: a feed failing a 3rd run in a row → one source-down failure; a 4th → no repeat
  (`test_unit_feed_failing_3rd_run_in_a_row_*`, `test_unit_feed_failing_4th_run_*`).
- The run side of criterion 35 (thin edition after publishing) at unit level (`test_finish_*`); the
  acceptance tests themselves are in tests/acceptance/pipeline/test_alerts.py and not repeated.
The rest test the contract: Health.line/exit_code/thin, read_counts, source_down, check, log_rows,
record.

Not tested here (pending the owner's decision): whether a retry or rerun of the same day re-alerts.

Fixtures are synthetic: made-up feed names on a made-up host, no fetched text, no network.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from pipeline import fetch, health, run
from pipeline.health import (
    EXIT_OK,
    EXIT_SOURCE_DOWN,
    EXIT_THIN,
    SOURCE_DOWN_AT,
    THIN_BELOW,
    Health,
    log_rows,
    read_counts,
    record,
    source_down,
)
from pipeline.ids import story_id
from pipeline.models import PublishOutput, RunContext, ValidateOutput
from pipeline.sources import load_sources, source_id

DATE = "2026-12-11"
NOW = "2026-12-11T05:07:00+05:30"
NOW_DT = datetime(2026, 12, 10, 23, 37, tzinfo=UTC)  # 05:07 IST on 11 Dec
HOST = "news.example.test"
NAMES = ["Alpha Wire", "Beta Daily", "Gamma (tech)", "Delta News"]
IDS = [source_id(n) for n in NAMES]  # alpha-wire, beta-daily, gamma-tech, delta-news
TOPICS = ["India", "World", "Business", "Economy", "Tech", "Science"]


# --- helpers ----------------------------------------------------------------------------------------


def sources_file(folder: Path, names: list[str]) -> Path:
    lines = ["# synthetic", "feeds:"] + [
        f'  - {{name: {n}, topic: india, url: "https://{HOST}/{source_id(n)}.rss"}}' for n in names
    ]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "sources.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def make_ctx(tmp_path: Path, counts: dict[str, Any] | None = None, *, names: list[str] | None = None,
             health_file: bool = True, version: int = 1) -> RunContext:
    """A run context whose --health file holds `counts` (written as given; None leaves it absent)."""
    cfg = tmp_path / "cfg"
    src = sources_file(cfg, NAMES if names is None else names)
    hpath = cfg / "health.json"
    if counts is not None:
        hpath.write_text(json.dumps(counts), encoding="utf-8")
    out = tmp_path / "runs" / DATE / f"v{version}"
    out.mkdir(parents=True, exist_ok=True)
    return RunContext(now=NOW_DT, edition_date=date(2026, 12, 11), edition_version=version,
                      feeds_dir=tmp_path / "feeds", sources_file=src,
                      health_file=hpath if health_file else None, out_dir=out)


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def down_row(sid: str) -> dict[str, Any]:
    return {"stage": "health", "id": sid, "topic": None, "score": None, "kept": False,
            "decision": "source_down", "reason": f"{sid} failed 3 runs in a row"}


def thin_row(n: int, version: int = 1) -> dict[str, Any]:
    return {"stage": "health", "id": f"{DATE}.v{version}", "topic": None, "score": None, "kept": True,
            "decision": "thin", "reason": f"{n} stories, fewer than 5"}


# --- constants --------------------------------------------------------------------------------------


def test_constants_match_readme_alert_output() -> None:
    assert (EXIT_OK, EXIT_SOURCE_DOWN, EXIT_THIN) == (0, 5, 6)
    assert THIN_BELOW == 5
    assert SOURCE_DOWN_AT == 3


def test_run_reexports_the_health_exit_codes() -> None:
    assert run.EXIT_OK == EXIT_OK
    assert run.EXIT_THIN == EXIT_THIN
    assert run.EXIT_SOURCE_DOWN == EXIT_SOURCE_DOWN


# --- Health -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("stories", "down", "line", "code"), [
    (5, (), "ok 5 stories", 0),
    (6, (), "ok 6 stories", 0),
    (20, (), "ok 20 stories", 0),
    (1, (), "thin 1 stories", 6),
    (3, (), "thin 3 stories", 6),
    (4, (), "thin 4 stories", 6),
    (5, ("alpha-wire",), "source-down: alpha-wire", 5),
    (20, ("alpha-wire", "beta-daily"), "source-down: alpha-wire, beta-daily", 5),
    (1, ("alpha-wire",), "source-down: alpha-wire; thin 1 stories", 5),
    (4, ("beta-daily", "alpha-wire", "gamma-tech"),
     "source-down: beta-daily, alpha-wire, gamma-tech; thin 4 stories", 5),
])
def test_health_line_and_exit_code_for_every_combination(stories: int, down: tuple[str, ...], line: str,
                                                         code: int) -> None:
    h = Health(stories=stories, down=down)
    assert h.line() == line
    assert h.exit_code() == code


@pytest.mark.parametrize(("stories", "thin"), [(1, True), (2, True), (4, True), (5, False), (6, False), (20, False)])
def test_health_thin_is_fewer_than_5_stories(stories: int, thin: bool) -> None:
    assert Health(stories=stories, down=()).thin is thin
    assert Health(stories=stories, down=("alpha-wire",)).thin is thin


def test_health_source_down_wins_over_thin_and_thin_over_ok() -> None:
    assert Health(stories=2, down=("x",)).exit_code() == EXIT_SOURCE_DOWN
    assert Health(stories=2, down=()).exit_code() == EXIT_THIN
    assert Health(stories=7, down=()).exit_code() == EXIT_OK


def test_health_line_is_one_line() -> None:
    for h in (Health(5, ()), Health(2, ()), Health(9, ("a", "b")), Health(2, ("a",))):
        assert "\n" not in h.line()


# --- read_counts ------------------------------------------------------------------------------------


def test_read_counts_none_is_empty() -> None:
    assert read_counts(None) == {}


def test_read_counts_missing_file_is_empty(tmp_path: Path) -> None:
    assert read_counts(tmp_path / "nope" / "health.json") == {}


@pytest.mark.parametrize("counts", [{}, {"alpha-wire": 0}, {"alpha-wire": 3, "beta-daily": 0, "retired": 7}])
def test_read_counts_reads_the_json_object(tmp_path: Path, counts: dict[str, int]) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps(counts), encoding="utf-8")
    assert read_counts(path) == counts


@pytest.mark.parametrize("text", [
    "", "not json", "[1, 2]", '"alpha-wire"', "3", "null",
    '{"alpha-wire": "3"}', '{"alpha-wire": 1.5}', '{"alpha-wire": null}', '{"alpha-wire": [3]}',
    '{"alpha-wire": {"n": 3}}', '{"alpha-wire": 2, "beta-daily": "x"}',
])
def test_read_counts_anything_but_a_json_object_of_ints_is_a_value_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "health.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        read_counts(path)


def test_read_counts_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text('{"alpha-wire": 3}', encoding="utf-8")
    before = snapshot(tmp_path)
    read_counts(path)
    assert snapshot(tmp_path) == before


# --- source_down ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("count", "down"), [(0, False), (1, False), (2, False), (3, True), (4, False), (5, False),
                                              (30, False)])
def test_source_down_fires_at_exactly_3(count: int, down: bool) -> None:
    assert source_down({"alpha-wire": count}, ["alpha-wire"]) == (("alpha-wire",) if down else ())


def test_source_down_keeps_feed_list_order_not_counts_order() -> None:
    counts = {"delta-news": 3, "alpha-wire": 3, "gamma-tech": 3, "beta-daily": 1}
    assert source_down(counts, IDS) == ("alpha-wire", "gamma-tech", "delta-news")
    assert source_down(counts, list(reversed(IDS))) == ("delta-news", "gamma-tech", "alpha-wire")


def test_source_down_ignores_ids_not_in_the_feed_list() -> None:
    assert source_down({"retired": 3, "alpha-wire": 3}, ["alpha-wire", "beta-daily"]) == ("alpha-wire",)
    assert source_down({"retired": 3}, IDS) == ()


def test_source_down_missing_id_counts_as_zero() -> None:
    assert source_down({}, IDS) == ()
    assert source_down({"beta-daily": 3}, IDS) == ("beta-daily",)


def test_source_down_returns_a_tuple() -> None:
    assert isinstance(source_down({"alpha-wire": 3}, IDS), tuple)


# --- check ------------------------------------------------------------------------------------------


def test_check_reads_health_and_sources_and_names_down_feeds_in_sources_order(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"delta-news": 3, "beta-daily": 3, "alpha-wire": 2, "gamma-tech": 4})
    h = health.check(ctx, 6)
    assert h == Health(stories=6, down=("beta-daily", "delta-news"))


def test_check_no_health_file_flag_means_never_down(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, None, health_file=False)
    assert health.check(ctx, 3) == Health(stories=3, down=())


def test_check_missing_health_file_means_never_down(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, None)  # --health given, file absent
    assert ctx.health_file is not None and not ctx.health_file.exists()
    assert health.check(ctx, 7) == Health(stories=7, down=())


def test_check_a_count_left_for_a_feed_no_longer_listed_never_alerts(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"retired-feed": 3, "alpha-wire": 0})
    assert health.check(ctx, 5).down == ()


def test_check_invalid_health_file_is_a_value_error(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": "three"})
    with pytest.raises(ValueError):
        health.check(ctx, 5)


def test_check_reads_but_never_writes(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": 3, "beta-daily": 4})
    before = snapshot(tmp_path)
    health.check(ctx, 2)
    assert snapshot(tmp_path) == before, "check writes nothing: not the health file, not log.jsonl"


def test_check_keeps_the_story_count(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {})
    for n in (1, 4, 5, 20):
        assert health.check(ctx, n).stories == n


# --- the P9 unit criterion: 3rd failure alerts once, 4th doesn't, through fetch's own counts ----------


def run_health_over(tmp_path: Path, failures: list[bool]) -> list[tuple[str, ...]]:
    """Each run: fetch.update_health records whether alpha-wire failed (beta-daily always works),
    then the health step checks. Returns each run's down tuple."""
    ctx = make_ctx(tmp_path, None)
    assert ctx.health_file is not None
    feeds = load_sources(ctx.sources_file)
    seen = []
    for failed in failures:
        fetch.update_health(ctx.health_file, feeds, ["alpha-wire"] if failed else [])
        seen.append(health.check(ctx, 6).down)
    return seen


def test_unit_feed_failing_3rd_run_in_a_row_raises_one_source_down(tmp_path: Path) -> None:
    seen = run_health_over(tmp_path, [True, True, True])
    assert seen == [(), (), ("alpha-wire",)]


def test_unit_feed_failing_4th_run_in_a_row_does_not_repeat(tmp_path: Path) -> None:
    seen = run_health_over(tmp_path, [True, True, True, True, True])
    assert seen == [(), (), ("alpha-wire",), (), ()]
    assert sum(1 for d in seen if d) == 1, "once per outage"


def test_unit_feed_recovering_then_failing_3_more_runs_alerts_again(tmp_path: Path) -> None:
    seen = run_health_over(tmp_path, [True, True, True, True, False, True, True, True])
    assert seen == [(), (), ("alpha-wire",), (), (), (), (), ("alpha-wire",)]


def test_unit_two_failures_then_a_success_never_alerts(tmp_path: Path) -> None:
    assert run_health_over(tmp_path, [True, True, False, True, True, False]) == [()] * 6


# --- log_rows ---------------------------------------------------------------------------------------


def test_log_rows_nothing_alerts_is_empty(tmp_path: Path) -> None:
    assert log_rows(make_ctx(tmp_path, {}), Health(stories=5, down=())) == []
    assert log_rows(make_ctx(tmp_path, {}), Health(stories=20, down=())) == []


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_log_rows_thin_only(tmp_path: Path, n: int) -> None:
    assert log_rows(make_ctx(tmp_path, {}), Health(stories=n, down=())) == [thin_row(n)]


def test_log_rows_thin_id_uses_the_edition_version(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {}, version=2)
    assert log_rows(ctx, Health(stories=3, down=())) == [thin_row(3, version=2)]


def test_log_rows_source_down_only_one_row_per_feed_in_order(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"beta-daily": 3, "delta-news": 3})
    rows = log_rows(ctx, Health(stories=8, down=("beta-daily", "delta-news")))
    assert rows == [down_row("beta-daily"), down_row("delta-news")]


def test_log_rows_both_down_rows_first_then_thin(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"gamma-tech": 3, "alpha-wire": 3})
    rows = log_rows(ctx, Health(stories=2, down=("alpha-wire", "gamma-tech")))
    assert rows == [down_row("alpha-wire"), down_row("gamma-tech"), thin_row(2)]


def test_log_rows_are_json_serialisable_with_readme_keys(tmp_path: Path) -> None:
    rows = log_rows(make_ctx(tmp_path, {"alpha-wire": 3}), Health(stories=1, down=("alpha-wire",)))
    for row in rows:
        assert set(row) == {"stage", "id", "topic", "score", "kept", "decision", "reason"}
        assert json.loads(json.dumps(row)) == row


def test_log_rows_writes_nothing(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": 3})
    before = snapshot(tmp_path)
    log_rows(ctx, Health(stories=2, down=("alpha-wire",)))
    assert snapshot(tmp_path) == before


# --- record -----------------------------------------------------------------------------------------


def test_record_appends_rows_after_existing_log_lines(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": 3})
    log = ctx.out_dir / "log.jsonl"
    earlier = {"stage": "fetch", "id": "alpha-wire", "topic": None, "score": None, "kept": False,
               "decision": "feed_failed", "reason": "synthetic"}
    log.write_text(json.dumps(earlier) + "\n", encoding="utf-8")
    record(ctx, Health(stories=3, down=("alpha-wire",)))
    assert jsonl(log) == [earlier, down_row("alpha-wire"), thin_row(3)]
    text = log.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert all(line.strip() for line in text.splitlines()), "one JSON object per line, no blank lines"


def test_record_creates_log_when_absent(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {})
    record(ctx, Health(stories=4, down=()))
    assert jsonl(ctx.out_dir / "log.jsonl") == [thin_row(4)]


def test_record_nothing_alerts_adds_no_rows(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {})
    log = ctx.out_dir / "log.jsonl"
    log.write_text('{"stage": "fetch"}\n', encoding="utf-8")
    record(ctx, Health(stories=6, down=()))
    assert log.read_text(encoding="utf-8") == '{"stage": "fetch"}\n'


def test_record_writes_only_log_jsonl(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": 3})
    before = snapshot(tmp_path)
    record(ctx, Health(stories=2, down=("alpha-wire",)))
    after = snapshot(tmp_path)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == {f"runs/{DATE}/v1/log.jsonl"}, "the health file and summary.txt are untouched"


# --- finish (run.py's call into the health step) ----------------------------------------------------


def story(i: int) -> dict[str, Any]:
    u = f"https://{HOST}/story/s{i}"
    words = " ".join(f"w{i}x{k}" for k in range(8))
    return {"id": story_id(u), "headline": words, "summary": words, "why": words,
            "topic": TOPICS[i % len(TOPICS)], "score": 8, "is_update": False,
            "sources": [{"name": "Wire", "url": u}]}


def finish_with(tmp_path: Path, n: int, counts: dict[str, Any] | None, *, health_file: bool = True,
                version: int = 1) -> tuple[int, RunContext, Path]:
    ctx = make_ctx(tmp_path, counts, health_file=health_file, version=version)
    editions = tmp_path / "editions"
    editions.mkdir(exist_ok=True)
    edition = {"schema_version": 1, "edition_date": DATE, "edition_version": version,
               "published_at": NOW, "stories": [story(i) for i in range(n)]}
    published = editions / f"{DATE}.v{version}.json"
    published.write_text(json.dumps(edition), encoding="utf-8")
    code = run.finish(ctx, ValidateOutput(edition=edition, errors=[]), PublishOutput(path=published))
    return code, ctx, published


def summary(ctx: RunContext) -> str:
    return (ctx.out_dir / "summary.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_finish_one_to_four_stories_is_thin_exit_6(tmp_path: Path, n: int) -> None:
    code, ctx, published = finish_with(tmp_path, n, {"alpha-wire": 0})
    assert code == EXIT_THIN == 6
    assert summary(ctx) == f"thin {n} stories\n"
    assert jsonl(ctx.out_dir / "log.jsonl") == [thin_row(n)]
    assert published.exists(), "the thin edition stays published"


def test_finish_thin_without_health_flag(tmp_path: Path) -> None:
    code, ctx, _ = finish_with(tmp_path, 3, None, health_file=False)
    assert code == EXIT_THIN
    assert summary(ctx) == "thin 3 stories\n"


def test_finish_thin_row_names_the_version(tmp_path: Path) -> None:
    code, ctx, _ = finish_with(tmp_path, 2, {}, version=3)
    assert code == EXIT_THIN
    assert jsonl(ctx.out_dir / "log.jsonl") == [thin_row(2, version=3)]


@pytest.mark.parametrize("n", [5, 6, 20])
def test_finish_five_or_more_stories_with_a_feed_down_exits_5(tmp_path: Path, n: int) -> None:
    code, ctx, _ = finish_with(tmp_path, n, {"alpha-wire": 1, "gamma-tech": 3, "beta-daily": 3})
    assert code == EXIT_SOURCE_DOWN == 5
    assert summary(ctx) == "source-down: beta-daily, gamma-tech\n"
    assert jsonl(ctx.out_dir / "log.jsonl") == [down_row("beta-daily"), down_row("gamma-tech")]


def test_finish_thin_and_a_feed_down_exits_5_naming_both(tmp_path: Path) -> None:
    code, ctx, _ = finish_with(tmp_path, 3, {"delta-news": 3})
    assert code == EXIT_SOURCE_DOWN
    assert summary(ctx) == "source-down: delta-news; thin 3 stories\n"
    assert jsonl(ctx.out_dir / "log.jsonl") == [down_row("delta-news"), thin_row(3)]


@pytest.mark.parametrize("counts", [{}, {"alpha-wire": 0, "beta-daily": 2, "gamma-tech": 4}, {"retired-feed": 3}])
def test_finish_ok_with_no_alert_exits_0_and_logs_nothing(tmp_path: Path, counts: dict[str, int]) -> None:
    code, ctx, _ = finish_with(tmp_path, 5, counts)
    assert code == EXIT_OK == 0
    assert summary(ctx) == "ok 5 stories\n"
    assert jsonl(ctx.out_dir / "log.jsonl") == []


def test_finish_never_writes_the_health_file(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, {"alpha-wire": 3})
    assert ctx.health_file is not None
    before = ctx.health_file.read_bytes()
    finish_with(tmp_path, 2, {"alpha-wire": 3})
    assert ctx.health_file.read_bytes() == before
