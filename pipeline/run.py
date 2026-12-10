"""`python -m pipeline run`: resolve the CLI into a RunContext and run the stages (pipeline/README.md).

Issue P1 builds the parts fetch needs: the edition date from `--now`, version 1 in `--out`,
fetch's state file, `--kill-after`, and the exit-1 `error:` line in `summary.txt` for any
failure. P2 adds cluster and its state file, and `--dump-requests`. P3 adds score, whose
`score.jsonl` lines are its resume state. P4 adds select and its state file. P5 adds full text,
saved to the run's artifact folder (`artifacts/<date>/v1/full_text.json`, never the run folder)
and reused on a restart, and the thin check. P6 adds summarise, whose `summary.jsonl` lines are
its resume state. P7 adds validate and publish (pipeline/assemble.py): validate errors stop the
run with exit 3 and `invalid: <first error>`, a valid edition with 0 stories with exit 4 and
`empty: 0 stories`, both before publishing; otherwise publish writes the edition. The summary
line and exit after publishing (exits 0, 5 and 6) arrive with P8 and P9; until then a run that
publishes ends `error: NotImplementedError: ...` (exit 1) after the edition file is written.
`--rerun` and `--from` arrive with P8.
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime
from pathlib import Path

from pipeline import stages
from pipeline.fetch import edition_date
from pipeline.models import ClusterOutput, FetchOutput, FullTextOutput, Model, RunContext, SelectOutput

log = logging.getLogger("pipeline.run")

STAGES = ("fetch", "cluster", "score", "select", "full_text", "thin_check", "summarise", "validate", "publish")
EXIT_ERROR = 1
EXIT_INVALID = 3  # validate failed: `invalid: <first error>`, nothing published (P7)
EXIT_EMPTY = 4  # 0 stories: `empty: 0 stories`, nothing published (P7)
# The run's artifact folder for fetched article text, under the working directory (the repo root in
# production, where the data branch is checked out at ./data/). Git-ignored; the workflow uploads it
# as a 3-day Actions artifact (TDD section 6). Never under --out, which is committed.
ARTIFACTS = Path("artifacts")
EXIT_KILLED = 9


class Killed(Exception):
    """`--kill-after <stage>`: stop as a crash would (exit 9, no summary.txt)."""


def parse_now(value: str) -> datetime:
    now = datetime.fromisoformat(value)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError(f"--now needs an offset, e.g. 2026-12-11T05:07:00+05:30: {value!r}")
    return now


def context(args: argparse.Namespace) -> RunContext:
    now = parse_now(args.now)

    def path(value: str | None) -> Path | None:
        return Path(value) if value else None

    version = 1  # --rerun arrives with P8
    return RunContext(
        now=now,
        edition_date=edition_date(now),
        edition_version=version,
        feeds_dir=Path(args.feeds),
        editions_dir=path(args.editions),
        replies_dir=path(args.replies),
        sources_file=Path(args.sources),
        pages_dir=path(args.pages),
        health_file=path(args.health),
        dump_dir=path(args.dump_requests),
        artifacts_dir=ARTIFACTS / edition_date(now).isoformat() / f"v{version}",
        out_dir=Path(args.out),
    )


def _state_path(ctx: RunContext, stage: str) -> Path:
    return ctx.out_dir / "state" / f"{stage}.json"


def _write_state(ctx: RunContext, stage: str, model: Model) -> None:
    path = _state_path(ctx, stage)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _checkpoint(stage: str, kill_after: str | None) -> None:
    if stage == kill_after:
        raise Killed(stage)


def run_stages(ctx: RunContext, kill_after: str | None = None) -> int:
    """Run the stages in order. Fetch's, cluster's and select's state files, once written, are final
    for this version (TDD §6), so a restart makes no new cluster call and doesn't select again."""
    state = _state_path(ctx, "fetch")
    if state.exists():
        fetched = FetchOutput.model_validate_json(state.read_text(encoding="utf-8"))
        log.info("fetch: reusing %s", state)
    else:
        fetched = stages.fetch(ctx)
        _write_state(ctx, "fetch", fetched)
    _checkpoint("fetch", kill_after)
    state = _state_path(ctx, "cluster")
    if state.exists():
        clusters = ClusterOutput.model_validate_json(state.read_text(encoding="utf-8"))
        log.info("cluster: reusing %s", state)
    else:
        clusters = stages.cluster(ctx, fetched)
        _write_state(ctx, "cluster", clusters)
    _checkpoint("cluster", kill_after)
    scores = stages.score(ctx, clusters)  # score.jsonl is its resume state: a restart scores only what is left
    _checkpoint("score", kill_after)
    state = _state_path(ctx, "select")
    if state.exists():
        selected = SelectOutput.model_validate_json(state.read_text(encoding="utf-8"))
        log.info("select: reusing %s", state)
    else:
        selected = stages.select(ctx, clusters, scores)
        _write_state(ctx, "select", selected)
    _checkpoint("select", kill_after)
    bodies = _full_text(ctx, selected, clusters)
    _checkpoint("full_text", kill_after)
    thin = stages.thin_check(ctx, selected, bodies)
    _checkpoint("thin_check", kill_after)
    summaries = stages.summarise(ctx, selected, bodies, thin)  # summary.jsonl is its resume state
    _checkpoint("summarise", kill_after)
    validated = stages.validate(ctx, selected, summaries)
    _checkpoint("validate", kill_after)
    if validated.errors:  # README "Alert output": precedence cost-cap 2, then 3, then 4
        write_summary(ctx.out_dir, f"invalid: {validated.errors[0]}")
        return EXIT_INVALID
    stories = validated.edition.get("stories")
    if not isinstance(stories, list) or not stories:
        write_summary(ctx.out_dir, "empty: 0 stories")
        return EXIT_EMPTY
    stages.publish(ctx, validated)
    _checkpoint("publish", kill_after)
    raise NotImplementedError("the summary line and exit after publishing arrive with P8 and P9")


def _full_text(ctx: RunContext, selected: SelectOutput, clusters: ClusterOutput) -> FullTextOutput:
    """Full text holds article text, so it is saved only in the run's artifact folder, never under
    the run folder (pipeline/fulltext.py). A restart reuses it when it covers exactly the selected
    stories, so no page is requested twice; a stale file from another run is fetched over."""
    if ctx.artifacts_dir is None or not selected.stories:
        return stages.full_text(ctx, selected, clusters)
    path = ctx.artifacts_dir / "full_text.json"
    if path.exists():
        saved = FullTextOutput.model_validate_json(path.read_text(encoding="utf-8"))
        if [b.story_id for b in saved.bodies] == [s.story_id for s in selected.stories]:
            log.info("full_text: reusing %s", path)
            return saved
        log.warning("full_text: %s is for other stories; fetching again", path)
    bodies = stages.full_text(ctx, selected, clusters)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(bodies.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return bodies


def write_summary(out_dir: Path, line: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.txt").write_text(line.replace("\n", " ") + "\n", encoding="utf-8")


def main(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.rerun or args.from_stage:
        log.error("--rerun and --from arrive with P8")
        return EXIT_ERROR
    out_dir = Path(args.out)
    try:
        ctx = context(args)
        return run_stages(ctx, args.kill_after)
    except Killed as k:
        log.warning("killed after %s (--kill-after)", k)
        return EXIT_KILLED
    except Exception as e:
        log.exception("run failed")
        write_summary(out_dir, f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
