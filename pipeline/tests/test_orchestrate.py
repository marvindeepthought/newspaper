"""P8 unit tests for run orchestration, resume and rerun (pipeline/run.py), written from the issue's
criteria and the contract in pipeline/run.py's module docstring only.

Issue P8 criteria:
- Acceptance (criterion 7) and (criterion 8): tests/acceptance/pipeline/test_run.py and test_resume.py
  (pending); not repeated here. The unit side of their contract (the end of a run, resume after
  publishing) is here (`test_finish_*`, `test_cli_full_run_*`, `test_cli_restart_after_publishing_*`).
- Unit: `--rerun` writes v2 in its own folder and reuses v1's fetch, cluster and score; `--from <stage>`
  starts earlier (`test_unit_rerun_*`, `test_unit_from_*`).
The rest test the contract: version_of, plan_rerun and every RerunError, copy_reused, context, finish,
the budget's exit 2, and `--from` without `--rerun`.

Not tested here: taking a plain run's version from the --out folder name (so a crashed rerun's v2
resumes) and refusing a run whose --now IST date differs from the date folder, the two rules of the
owner's 10 Dec card, are tested in pipeline/tests/test_rerun_rules.py. P9's
outcomes (1 to 4 stories, source-down exits 5 and 6) are P9's tests.

Fixtures are synthetic: made-up words on a made-up host, never fetched article text. No test opens a
socket (pytest-socket); every model reply is a recorded file written by the test.
"""
from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from pipeline import run, stages
from pipeline.__main__ import main, parser
from pipeline.ids import story_id
from pipeline.meter import CostCapError
from pipeline.models import PublishOutput, RunContext, ValidateOutput
from pipeline.run import (
    DEFAULT_FROM,
    REUSED_FILES,
    STAGES,
    STATE_STAGES,
    Rerun,
    RerunError,
    copy_reused,
    finish,
    plan_rerun,
    version_of,
)

NOW = "2026-12-11T05:07:00+05:30"
NOW_DT = datetime(2026, 12, 10, 23, 37, tzinfo=UTC)  # 05:07 IST on 11 Dec
DATE = "2026-12-11"
HOST = "news.example.test"
LOGGER = "pipeline.run"
VOCAB = ("amber birch cobalt dune ember fjord glade heron iris juniper kelp lichen moss nectar opal "
         "pebble quartz reed sorrel thistle umber vetch willow yarrow zinnia").split()
TOPICS = ["India", "World", "Business", "Economy", "Tech", "Science"]


# --- helpers ----------------------------------------------------------------------------------------


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file under root, by relative path, with its bytes ({} if root doesn't exist)."""
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_state(folder: Path, *names: str) -> None:
    (folder / "state").mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / "state" / f"{name}.json").write_text(f'{{"synthetic": "{name}"}}\n', encoding="utf-8")


def version_folder(tmp_path: Path, n: int, states: Sequence[str] = STATE_STAGES) -> Path:
    folder = tmp_path / "runs" / DATE / f"v{n}"
    folder.mkdir(parents=True)
    write_state(folder, *states)
    return folder


def errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]


# --- version_of -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "n"), [("v1", 1), ("v2", 2), ("v9", 9), ("v12", 12), ("v100", 100)])
def test_version_of_reads_the_folder_name(tmp_path: Path, name: str, n: int) -> None:
    assert version_of(Path("runs") / DATE / name) == n
    assert version_of(Path(f"runs/{DATE}/{name}/")) == n, "a trailing slash is the same folder"
    assert version_of(tmp_path / name) == n


@pytest.mark.parametrize("name", ["v0", "v", "v01", "1", "latest", "V1", "v-1", "v1a", "v 1", "version1"])
def test_version_of_any_other_name_is_a_rerun_error(name: str) -> None:
    with pytest.raises(RerunError):
        version_of(Path("runs") / DATE / name)
    with pytest.raises(RerunError):
        version_of(Path(f"runs/{DATE}/{name}/"))


def test_rerun_error_is_a_value_error() -> None:
    assert issubclass(RerunError, ValueError)


# --- plan_rerun -------------------------------------------------------------------------------------


def test_unit_rerun_plan_default_is_v2_reusing_fetch_cluster_and_score(tmp_path: Path) -> None:
    v1 = version_folder(tmp_path, 1)
    before = snapshot(tmp_path)
    plan = plan_rerun(v1)
    assert plan == Rerun(previous=v1, out_dir=v1.parent / "v2", version=2, from_stage=DEFAULT_FROM,
                         reused=("fetch", "cluster", "score"))
    assert DEFAULT_FROM == "select"
    assert snapshot(tmp_path) == before, "planning writes nothing"
    assert not (v1.parent / "v2").exists()


def test_plan_rerun_with_a_trailing_slash_out(tmp_path: Path) -> None:
    v1 = version_folder(tmp_path, 1)
    plan = plan_rerun(Path(str(v1) + "/"))
    assert plan.version == 2
    assert plan.out_dir == v1.parent / "v2"


@pytest.mark.parametrize("from_stage", STAGES)
def test_unit_from_stage_reuses_every_stage_before_it(tmp_path: Path, from_stage: str) -> None:
    v1 = version_folder(tmp_path, 1)
    plan = plan_rerun(v1, from_stage)
    i = STAGES.index(from_stage)
    assert plan == Rerun(previous=v1, out_dir=v1.parent / "v2", version=2, from_stage=from_stage,
                         reused=tuple(STAGES[:i]))


def test_unit_from_fetch_reuses_nothing_and_needs_no_state(tmp_path: Path) -> None:
    v1 = version_folder(tmp_path, 1, states=())
    plan = plan_rerun(v1, "fetch")
    assert plan.reused == ()
    assert plan.version == 2


def test_plan_rerun_needs_only_the_reused_stages_state(tmp_path: Path) -> None:
    # Default --from select: select is redone, so its state file may be missing.
    v1 = version_folder(tmp_path, 1, states=("fetch", "cluster"))
    assert plan_rerun(v1).reused == ("fetch", "cluster", "score")
    # --from cluster: only fetch is reused.
    v1b = version_folder(tmp_path / "b", 1, states=("fetch",))
    assert plan_rerun(v1b, "cluster").reused == ("fetch",)


def test_plan_rerun_missing_jsonl_or_full_text_is_not_an_error(tmp_path: Path) -> None:
    # No score.jsonl, summary.jsonl or full-text artifact: those stages then send or fetch what they need.
    v1 = version_folder(tmp_path, 1)
    plan = plan_rerun(v1, "validate")
    assert plan.reused == tuple(STAGES[: STAGES.index("validate")])


def test_plan_rerun_from_the_latest_of_several_versions(tmp_path: Path) -> None:
    version_folder(tmp_path, 1)
    version_folder(tmp_path, 2)
    v3 = version_folder(tmp_path, 3)
    plan = plan_rerun(v3)
    assert plan.previous == v3
    assert plan.version == 4
    assert plan.out_dir == v3.parent / "v4"


def test_plan_rerun_ignores_other_folders_beside_it(tmp_path: Path) -> None:
    v2 = version_folder(tmp_path, 2)
    (v2.parent / "notes").mkdir()
    assert plan_rerun(v2).version == 3


@pytest.mark.parametrize("name", ["latest", "v0", "v01", "1"])
def test_plan_rerun_out_not_named_v_n_is_a_rerun_error(tmp_path: Path, name: str) -> None:
    folder = tmp_path / "runs" / DATE / name
    folder.mkdir(parents=True)
    write_state(folder, *STATE_STAGES)
    before = snapshot(tmp_path)
    with pytest.raises(RerunError):
        plan_rerun(folder)
    assert snapshot(tmp_path) == before


def test_plan_rerun_out_missing_is_a_rerun_error(tmp_path: Path) -> None:
    (tmp_path / "runs" / DATE).mkdir(parents=True)
    with pytest.raises(RerunError):
        plan_rerun(tmp_path / "runs" / DATE / "v1")
    assert sorted(p.name for p in (tmp_path / "runs" / DATE).iterdir()) == []


def test_plan_rerun_out_a_file_is_a_rerun_error(tmp_path: Path) -> None:
    (tmp_path / "runs" / DATE).mkdir(parents=True)
    (tmp_path / "runs" / DATE / "v1").write_text("not a folder\n", encoding="utf-8")
    with pytest.raises(RerunError):
        plan_rerun(tmp_path / "runs" / DATE / "v1")
    assert sorted(p.name for p in (tmp_path / "runs" / DATE).iterdir()) == ["v1"]


@pytest.mark.parametrize("later", [2, 3, 10])
def test_plan_rerun_a_later_version_beside_it_is_a_rerun_error(tmp_path: Path, later: int) -> None:
    v1 = version_folder(tmp_path, 1)
    (v1.parent / f"v{later}").mkdir()
    before = snapshot(tmp_path)
    with pytest.raises(RerunError):
        plan_rerun(v1)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(("missing", "from_stage"), [
    ("fetch", None), ("cluster", None), ("fetch", "cluster"), ("select", "full_text"), ("select", "publish"),
])
def test_plan_rerun_a_reused_stage_state_missing_is_a_rerun_error(tmp_path: Path, missing: str,
                                                                  from_stage: str | None) -> None:
    v1 = version_folder(tmp_path, 1, states=[s for s in STATE_STAGES if s != missing])
    before = snapshot(tmp_path)
    with pytest.raises(RerunError):
        plan_rerun(v1, from_stage)
    assert snapshot(tmp_path) == before
    assert not (v1.parent / "v2").exists()


def test_plan_rerun_unknown_from_stage_is_a_rerun_error(tmp_path: Path) -> None:
    v1 = version_folder(tmp_path, 1)
    with pytest.raises(RerunError):
        plan_rerun(v1, "summarize")
    assert not (v1.parent / "v2").exists()


# --- copy_reused ------------------------------------------------------------------------------------

LOG_ROWS: list[dict[str, Any]] = [
    {"stage": "fetch", "id": "f1", "topic": None, "score": None, "kept": True, "decision": "in_window",
     "reason": "synthetic in window"},
    {"stage": "fetch", "id": "f2", "topic": None, "score": None, "kept": False, "decision": "out_of_window",
     "reason": "synthetic out of window"},
    {"stage": "score", "id": "s1", "topic": None, "score": None, "kept": False, "decision": "refused",
     "reason": "synthetic refused"},
    {"stage": "cluster", "id": "c1", "topic": None, "score": None, "kept": True, "decision": "kept",
     "reason": "synthetic cluster row"},
    {"stage": "select", "id": "k1", "topic": "India", "score": 8, "kept": True, "decision": "kept",
     "reason": "synthetic kept"},
    {"stage": "thin_check", "id": "k2", "topic": "World", "score": 7, "kept": False, "decision": "thin_source",
     "reason": "synthetic thin"},
    {"stage": "select", "id": "k3", "topic": "Tech", "score": 3, "kept": False, "decision": "threshold",
     "reason": "synthetic threshold"},
    {"stage": "summarise", "id": "k4", "topic": "India", "score": 6, "kept": False, "decision": "summary_failed",
     "reason": "synthetic failed"},
]


def full_v1(tmp_path: Path) -> tuple[Path, Path]:
    """A finished v1 with every run file, plus its artifact folder. Returns (v1, artifacts_root)."""
    v1 = version_folder(tmp_path, 1)
    (v1 / "score.jsonl").write_text('{"cluster_id": "s1", "score": 8}\n{"cluster_id": "s2", "score": 5}\n',
                                    encoding="utf-8")
    (v1 / "summary.jsonl").write_text('{"story_id": "k1", "headline": "synthetic"}\n', encoding="utf-8")
    # Written with distinctive spacing so a re-serialised row would differ from the original line.
    (v1 / "log.jsonl").write_text("".join(json.dumps(r, separators=(", ", ":  ")) + "\n" for r in LOG_ROWS),
                                  encoding="utf-8")
    (v1 / "cost.jsonl").write_text('{"stage": "cluster", "usd": 0.01}\n', encoding="utf-8")
    (v1 / "summary.txt").write_text("ok 5 stories\n", encoding="utf-8")
    (v1 / "edition.json").write_text('{"synthetic": "edition"}\n', encoding="utf-8")
    (v1 / "notes.txt").write_text("not a run file\n", encoding="utf-8")
    (v1 / "state" / "other.json").write_text("{}\n", encoding="utf-8")
    root = tmp_path / "artifacts" / DATE
    (root / "v1").mkdir(parents=True)
    (root / "v1" / "full_text.json").write_text('{"bodies": [{"story_id": "k1", "text": "synthetic"}]}\n',
                                                encoding="utf-8")
    (root / "v1" / "other.bin").write_bytes(b"\x00synthetic")
    return v1, root


def plan(v1: Path, from_stage: str) -> Rerun:
    i = STAGES.index(from_stage)
    return Rerun(previous=v1, out_dir=v1.parent / "v2", version=2, from_stage=from_stage, reused=tuple(STAGES[:i]))


def log_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def original_log_lines(v1: Path, stages_: Sequence[str]) -> list[str]:
    return [line for line, row in zip(log_lines(v1 / "log.jsonl"), LOG_ROWS, strict=True) if row["stage"] in stages_]


def test_unit_rerun_copy_default_copies_fetch_cluster_and_score_byte_for_byte(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, "select"), root)
    v2 = v1.parent / "v2"
    for rel in ("state/fetch.json", "state/cluster.json", "score.jsonl"):
        assert (v2 / rel).read_bytes() == (v1 / rel).read_bytes(), rel
    assert not (v2 / "state" / "select.json").exists(), "select is redone"
    assert not (v2 / "summary.jsonl").exists(), "summarise is redone"
    assert not (root / "v2" / "full_text.json").exists(), "full text is redone"


def test_copy_reused_through_summarise_copies_every_saved_output(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, "validate"), root)
    v2 = v1.parent / "v2"
    for files in REUSED_FILES.values():
        for rel in files:
            assert (v2 / rel).read_bytes() == (v1 / rel).read_bytes(), rel
    assert (root / "v2" / "full_text.json").read_bytes() == (root / "v1" / "full_text.json").read_bytes()
    assert not (v2 / "full_text.json").exists(), "article text never goes in the run folder"
    assert sorted(p.name for p in (root / "v2").iterdir()) == ["full_text.json"]


@pytest.mark.parametrize("from_stage", ["select", "full_text", "summarise", "validate", "publish"])
def test_copy_reused_copies_only_reused_state_stage_log_rows_in_order(tmp_path: Path, from_stage: str) -> None:
    v1, root = full_v1(tmp_path)
    rerun = plan(v1, from_stage)
    copy_reused(rerun, root)
    kept = [s for s in rerun.reused if s in STATE_STAGES]
    assert log_lines(v1.parent / "v2" / "log.jsonl") == original_log_lines(v1, kept)


def test_copy_reused_default_log_has_fetch_and_cluster_rows_only(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, "select"), root)
    rows = jsonl(v1.parent / "v2" / "log.jsonl")
    assert [(r["stage"], r["id"]) for r in rows] == [("fetch", "f1"), ("fetch", "f2"), ("cluster", "c1")]


def test_copy_reused_never_copies_score_thin_or_summarise_log_rows(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, "publish"), root)
    rows = jsonl(v1.parent / "v2" / "log.jsonl")
    assert {r["decision"] for r in rows}.isdisjoint({"refused", "thin_source", "summary_failed"})
    assert [r["stage"] for r in rows] == ["fetch", "fetch", "cluster", "select", "select"]


@pytest.mark.parametrize("from_stage", ["fetch", "select", "publish"])
def test_copy_reused_never_copies_cost_summary_edition_or_other_files(tmp_path: Path, from_stage: str) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, from_stage), root)
    v2 = v1.parent / "v2"
    assert v2.is_dir()
    for name in ("cost.jsonl", "summary.txt", "edition.json", "notes.txt", "state/other.json"):
        assert not (v2 / name).exists(), name
    allowed = {"log.jsonl"} | {rel for files in REUSED_FILES.values() for rel in files}
    assert set(snapshot(v2)) <= allowed


def test_unit_from_fetch_copy_reuses_nothing(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    copy_reused(plan(v1, "fetch"), root)
    v2 = v1.parent / "v2"
    assert v2.is_dir(), "the new run folder is created"
    assert set(snapshot(v2)) <= {"log.jsonl"}
    assert jsonl(v2 / "log.jsonl") == []
    assert not (root / "v2" / "full_text.json").exists()


def test_copy_reused_never_writes_in_the_previous_version(tmp_path: Path) -> None:
    v1, root = full_v1(tmp_path)
    before_run, before_art = snapshot(v1), snapshot(root / "v1")
    copy_reused(plan(v1, "publish"), root)
    assert snapshot(v1) == before_run
    assert snapshot(root / "v1") == before_art


def test_copy_reused_skips_missing_optional_files(tmp_path: Path) -> None:
    v1 = version_folder(tmp_path, 1)  # state files only: no score.jsonl, summary.jsonl, log or artifact
    root = tmp_path / "artifacts" / DATE
    copy_reused(plan(v1, "validate"), root)
    v2 = v1.parent / "v2"
    for rel in ("state/fetch.json", "state/cluster.json", "state/select.json"):
        assert (v2 / rel).read_bytes() == (v1 / rel).read_bytes()
    assert not (v2 / "score.jsonl").exists()
    assert not (v2 / "summary.jsonl").exists()
    assert not (root / "v2" / "full_text.json").exists()


# --- context ----------------------------------------------------------------------------------------


def args_for(tmp_path: Path, out: Path, *extra: str) -> argparse.Namespace:
    return parser().parse_args(["run", "--now", NOW, "--feeds", str(tmp_path / "feeds"), "--out", str(out),
                                "--replies", str(tmp_path / "replies"), *extra])


def test_context_with_a_rerun_is_version_n_plus_1_in_its_folder_and_without_is_version_1(tmp_path: Path) -> None:
    v1 = tmp_path / "runs" / DATE / "v1"
    plain = run.context(args_for(tmp_path, v1))
    assert plain.edition_version == 1
    assert plain.out_dir == v1
    assert plain.artifacts_dir == run.ARTIFACTS / DATE / "v1"

    v3 = tmp_path / "runs" / DATE / "v3"
    rerun = Rerun(previous=v3, out_dir=v3.parent / "v4", version=4, from_stage="select",
                  reused=("fetch", "cluster", "score"))
    ctx = run.context(args_for(tmp_path, v3, "--rerun"), rerun)
    assert ctx.edition_version == 4
    assert ctx.out_dir == v3.parent / "v4"
    assert ctx.artifacts_dir == run.ARTIFACTS / DATE / "v4"
    assert ctx.edition_date == date(2026, 12, 11), "the edition date comes from --now"
    assert ctx.now == plain.now
    assert ctx.feeds_dir == plain.feeds_dir and ctx.replies_dir == plain.replies_dir


# --- finish -----------------------------------------------------------------------------------------


def story(i: int) -> dict[str, Any]:
    u = f"https://{HOST}/story/s{i}"
    return {"id": story_id(u), "headline": words(6, i), "summary": words(60, i + 1), "why": words(20, i + 2),
            "topic": TOPICS[i % len(TOPICS)], "score": 8, "is_update": False,
            "sources": [{"name": "Wire", "url": u}]}


@pytest.mark.parametrize("n", [5, 6, 12, 20])
def test_finish_five_or_more_stories_writes_ok_n_stories_and_exits_0(tmp_path: Path, n: int) -> None:
    out = tmp_path / "runs" / DATE / "v1"
    out.mkdir(parents=True)
    editions = tmp_path / "editions"
    editions.mkdir()
    ctx = RunContext(now=NOW_DT, edition_date=date(2026, 12, 11), edition_version=1, feeds_dir=tmp_path / "feeds",
                     editions_dir=editions, out_dir=out)
    edition = {"schema_version": 1, "edition_date": DATE, "edition_version": 1,
               "published_at": NOW, "stories": [story(i) for i in range(n)]}
    published = editions / f"{DATE}.v1.json"
    published.write_text(json.dumps(edition), encoding="utf-8")
    code = finish(ctx, ValidateOutput(edition=edition, errors=[]), PublishOutput(path=published))
    assert code == run.EXIT_OK == 0
    assert (out / "summary.txt").read_text(encoding="utf-8") == f"ok {n} stories\n"


# --- CLI: a whole run, offline ------------------------------------------------------------------------


def reply(prompt_version: str, body: dict[str, Any], request_id: str) -> str:
    return json.dumps({
        "prompt_version": prompt_version, "model": "claude-haiku-5-5", "request_id": request_id,
        "response": {"content": [{"type": "text", "text": json.dumps(body)}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 0,
                               "cache_creation_input_tokens": 0}},
    })


class Fixture:
    """Six synthetic stories on one synthetic feed, with every recorded reply a full run needs."""

    def __init__(self, tmp_path: Path, count: int = 6) -> None:
        self.tmp = tmp_path
        self.urls = [f"https://{HOST}/story/s{i}" for i in range(count)]
        self.ids = [story_id(u) for u in self.urls]
        self.feeds = tmp_path / "feeds"
        self.replies = tmp_path / "replies"
        self.editions = tmp_path / "editions"
        self.sources = tmp_path / "sources.yaml"
        self.v1 = tmp_path / "runs" / DATE / "v1"
        self.v2 = tmp_path / "runs" / DATE / "v2"
        for d in (self.feeds, self.replies, self.editions):
            d.mkdir(parents=True)
        self.sources.write_text(f'feeds:\n  - {{name: Wire, topic: india, url: "https://{HOST}/feed.xml"}}\n',
                                encoding="utf-8")
        items = "".join(
            f"<item><title>Synthetic {i}</title><link>{u}</link><description>{words(60, i)}</description>"
            f"<pubDate>Thu, 10 Dec 2026 12:{i:02d}:00 +0000</pubDate></item>"
            for i, u in enumerate(self.urls))
        (self.feeds / "wire.xml").write_text(
            f'<?xml version="1.0"?><rss version="2.0"><channel><title>Wire</title>{items}</channel></rss>',
            encoding="utf-8")
        self.write_cluster_and_score()
        for i, sid in enumerate(self.ids):
            body = {"headline": words(6, i), "summary": words(60, i + 3), "why": words(20, i + 7)}
            (self.replies / f"summarise-{sid}.json").write_text(reply("summarise_v1", body, f"req_sum_{i}"),
                                                               encoding="utf-8")

    def write_cluster_and_score(self) -> None:
        clusters = {"clusters": [{"urls": [u]} for u in self.urls]}
        (self.replies / "cluster-0.json").write_text(reply("cluster_v1", clusters, "req_cluster_0"), encoding="utf-8")
        scores = {"scores": [
            {"cluster_id": sid, "topic": TOPICS[self.ids.index(sid) % len(TOPICS)], "score": 8, "excluded": False,
             "reason": f"synthetic reason {sid}", "continues": None, "new_fact": None}
            for sid in sorted(self.ids)]}
        (self.replies / "score-0.json").write_text(reply("score_v1", scores, "req_score_0"), encoding="utf-8")

    def drop_cluster_and_score(self) -> None:
        """A cluster or score call after this has no recorded reply, so it is an error."""
        for p in [*self.replies.glob("cluster-*.json"), *self.replies.glob("score-*.json")]:
            p.unlink()

    def argv(self, out: Path, *extra: str) -> list[str]:
        return ["run", "--now", NOW, "--sources", str(self.sources), "--feeds", str(self.feeds),
                "--replies", str(self.replies), "--editions", str(self.editions), "--out", str(out), *extra]

    def published(self) -> list[str]:
        return sorted(p.name for p in self.editions.iterdir())

    def run_v1(self) -> int:
        code = main(self.argv(self.v1))
        assert (self.editions / f"{DATE}.v1.json").exists(), "v1 published"
        return code


def stage_calls(out: Path) -> list[str]:
    return [r["stage"] for r in jsonl(out / "cost.jsonl")]


def test_cli_full_run_with_six_stories_ends_ok_6_stories_exit_0(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    assert main(fx.argv(fx.v1)) == 0
    assert (fx.v1 / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert fx.published() == [f"{DATE}.v1.json"]


def test_cli_restart_after_publishing_makes_no_call_keeps_the_file_and_writes_the_summary_again(
        tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    published = (fx.editions / f"{DATE}.v1.json").read_bytes()
    costs = (fx.v1 / "cost.jsonl").read_bytes()
    (fx.v1 / "summary.txt").unlink()
    for p in fx.replies.iterdir():
        p.unlink()  # any model call now fails
    assert main(fx.argv(fx.v1)) == 0
    assert (fx.v1 / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    assert (fx.editions / f"{DATE}.v1.json").read_bytes() == published
    assert (fx.v1 / "cost.jsonl").read_bytes() == costs, "no model call"
    assert fx.published() == [f"{DATE}.v1.json"]


def test_cli_from_without_rerun_exits_1_and_writes_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    fx = Fixture(tmp_path)
    before = snapshot(tmp_path)
    caplog.set_level(logging.INFO)
    assert main(fx.argv(fx.v1, "--from", "select")) == 1
    assert snapshot(tmp_path) == before, "no file written anywhere"
    assert not fx.v1.exists()
    assert any(m.startswith("error:") for m in errors(caplog))


def _later_version(fx: Fixture) -> None:
    fx.v2.mkdir(parents=True)


def _missing_cluster_state(fx: Fixture) -> None:
    (fx.v1 / "state" / "cluster.json").unlink()


def _missing_fetch_state(fx: Fixture) -> None:
    (fx.v1 / "state" / "fetch.json").unlink()


def _v3_beside(fx: Fixture) -> None:
    (fx.v1.parent / "v3").mkdir()


@pytest.mark.parametrize(("breaker", "folders"), [
    (_later_version, ["v1", "v2"]), (_v3_beside, ["v1", "v3"]),
    (_missing_cluster_state, ["v1"]), (_missing_fetch_state, ["v1"]),
], ids=["v2-exists", "v3-exists", "no-cluster-state", "no-fetch-state"])
def test_cli_rerun_planning_error_exits_1_with_no_new_version_and_nothing_written(
        tmp_path: Path, caplog: pytest.LogCaptureFixture, breaker: Any, folders: list[str]) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    breaker(fx)
    before = snapshot(tmp_path)
    caplog.clear()
    assert main(fx.argv(fx.v1, "--rerun")) == 1
    assert snapshot(tmp_path) == before, "no file written anywhere, no summary.txt in v1"
    assert sorted(p.name for p in fx.v1.parent.iterdir()) == folders, "no new version folder"
    assert snapshot(fx.v1.parent / "v2") == {} and snapshot(fx.v1.parent / "v3") == {}
    assert fx.published() == [f"{DATE}.v1.json"]
    assert any(m.startswith("error: RerunError: ") for m in errors(caplog))


def test_cli_rerun_out_missing_exits_1_and_writes_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    fx = Fixture(tmp_path)
    before = snapshot(tmp_path)
    assert main(fx.argv(fx.v1, "--rerun")) == 1
    assert snapshot(tmp_path) == before
    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "artifacts").exists()
    assert any(m.startswith("error: RerunError: ") for m in errors(caplog))


def test_unit_rerun_default_makes_no_cluster_or_score_call_and_publishes_v2_leaving_v1(
        tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    v1_files = snapshot(fx.v1)
    v1_edition = (fx.editions / f"{DATE}.v1.json").read_bytes()
    fx.drop_cluster_and_score()
    dump = tmp_path / "dump"

    assert main(fx.argv(fx.v1, "--rerun", "--dump-requests", str(dump))) == 0

    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert (fx.editions / f"{DATE}.v1.json").read_bytes() == v1_edition, "version 1's file stays"
    assert snapshot(fx.v1) == v1_files, "nothing in v1/ is written"
    v2_edition = json.loads((fx.editions / f"{DATE}.v2.json").read_text(encoding="utf-8"))
    assert v2_edition["edition_version"] == 2
    assert v2_edition["edition_date"] == DATE
    assert sorted(s["id"] for s in v2_edition["stories"]) == sorted(fx.ids)
    assert (fx.v2 / "summary.txt").read_text(encoding="utf-8") == "ok 6 stories\n"
    for rel in ("state/fetch.json", "state/cluster.json", "score.jsonl"):
        assert (fx.v2 / rel).read_bytes() == v1_files[rel], rel
    assert (fx.v2 / "state" / "select.json").exists(), "select is redone in v2"
    calls = stage_calls(fx.v2)
    assert "cluster" not in calls and "score" not in calls
    assert sorted(calls) == ["summarise"] * 6, "v2's cost.jsonl is its own, not v1's copied"
    assert sorted(p.name for p in dump.glob("*.json")) == sorted(f"summarise-{sid}.json" for sid in fx.ids)
    log_stages = {r["stage"] for r in jsonl(fx.v2 / "log.jsonl")}
    assert {"fetch", "select"} <= log_stages
    assert (tmp_path / "artifacts" / DATE / "v2" / "full_text.json").exists(), "full text in v2's artifact folder"


def test_unit_from_fetch_rerun_reuses_nothing(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    v1_files = snapshot(fx.v1)
    dump = tmp_path / "dump"

    assert main(fx.argv(fx.v1, "--rerun", "--from", "fetch", "--dump-requests", str(dump))) == 0

    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]
    assert snapshot(fx.v1) == v1_files
    assert sorted(stage_calls(fx.v2)) == sorted(["cluster", "score"] + ["summarise"] * 6)
    sent = sorted(p.name for p in dump.glob("*.json"))
    assert sent == sorted(["cluster-0.json", "score-0.json"] + [f"summarise-{sid}.json" for sid in fx.ids])


def test_unit_from_score_rerun_scores_again_but_does_not_cluster(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    (fx.replies / "cluster-0.json").unlink()
    dump = tmp_path / "dump"

    assert main(fx.argv(fx.v1, "--rerun", "--from", "score", "--dump-requests", str(dump))) == 0

    assert sorted(stage_calls(fx.v2)) == sorted(["score"] + ["summarise"] * 6)
    assert "cluster-0.json" not in {p.name for p in dump.glob("*.json")}
    assert (fx.v2 / "state" / "cluster.json").read_bytes() == (fx.v1 / "state" / "cluster.json").read_bytes()
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json"]


def test_unit_from_validate_rerun_makes_no_model_call(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    for p in fx.replies.iterdir():
        p.unlink()

    assert main(fx.argv(fx.v1, "--rerun", "--from", "validate")) == 0

    assert stage_calls(fx.v2) == []
    assert (fx.v2 / "summary.jsonl").read_bytes() == (fx.v1 / "summary.jsonl").read_bytes()
    edition = json.loads((fx.editions / f"{DATE}.v2.json").read_text(encoding="utf-8"))
    assert edition["edition_version"] == 2
    assert len(edition["stories"]) == 6


def test_unit_second_rerun_from_v2_writes_v3(tmp_path: Path) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    fx.drop_cluster_and_score()
    assert main(fx.argv(fx.v1, "--rerun")) == 0
    assert main(fx.argv(fx.v2, "--rerun")) == 0
    assert fx.published() == [f"{DATE}.v1.json", f"{DATE}.v2.json", f"{DATE}.v3.json"]
    assert json.loads((fx.editions / f"{DATE}.v3.json").read_text(encoding="utf-8"))["edition_version"] == 3


# --- CLI: budget ------------------------------------------------------------------------------------


def _cap(scope: str = "run") -> CostCapError:
    return CostCapError("run" if scope == "run" else "month", 0.9876, 0.0213, 1.0 if scope == "run" else 15.0)


@pytest.mark.parametrize("scope", ["run", "month"])
def test_cli_cost_cap_exits_2_with_the_error_as_summary_and_publishes_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str) -> None:
    fx = Fixture(tmp_path)
    err = _cap(scope)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise err

    monkeypatch.setattr(stages, "summarise", refuse)
    assert main(fx.argv(fx.v1)) == 2
    assert (fx.v1 / "summary.txt").read_text(encoding="utf-8") == str(err) + "\n"
    assert str(err).startswith(f"cost-cap {scope}: $")
    assert fx.published() == [], "nothing published"
    assert not (fx.v1 / "edition.json").exists()


def test_cli_cost_cap_at_cluster_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fx = Fixture(tmp_path)
    err = _cap()

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise err

    monkeypatch.setattr(stages, "cluster", refuse)
    assert main(fx.argv(fx.v1)) == 2
    assert (fx.v1 / "summary.txt").read_text(encoding="utf-8").splitlines() == [str(err)]
    assert fx.published() == []


def test_cli_cost_cap_in_a_rerun_writes_its_summary_in_v2_never_v1(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fx = Fixture(tmp_path)
    fx.run_v1()
    v1_files = snapshot(fx.v1)
    err = _cap()

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise err

    monkeypatch.setattr(stages, "summarise", refuse)
    assert main(fx.argv(fx.v1, "--rerun")) == 2
    assert (fx.v2 / "summary.txt").read_text(encoding="utf-8") == str(err) + "\n"
    assert snapshot(fx.v1) == v1_files
    assert fx.published() == [f"{DATE}.v1.json"], "v2 is not published"
    assert not (fx.v2 / "edition.json").exists()
