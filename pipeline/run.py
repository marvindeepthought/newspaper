"""`python -m pipeline run`: resolve the CLI into a RunContext and run the stages (pipeline/README.md).

Issue P1 builds the parts fetch needs: the edition date from `--now`, version 1 in `--out`,
fetch's state file, `--kill-after`, and the exit-1 `error:` line in `summary.txt` for any
failure. P2 adds cluster and its state file, and `--dump-requests`. P3 adds score, whose
`score.jsonl` lines are its resume state. P4 adds select and its state file. P5 adds full text,
saved to the run's artifact folder (`artifacts/<date>/v1/full_text.json`, never the run folder)
and reused on a restart, and the thin check. P6 adds summarise, whose `summary.jsonl` lines are
its resume state. P7 adds validate and publish (pipeline/assemble.py): validate errors stop the
run with exit 3 and `invalid: <first error>`, a valid edition with 0 stories with exit 4 and
`empty: 0 stories`, both before publishing; otherwise publish writes the edition. P8 adds the
summary line after publishing for 5 or more stories (`ok <n> stories`, exit 0), the cost-cap exit 2,
and `--rerun`/`--from` (below). Thin editions and source-down (exits 6 and 5) arrive with P9; until
then a run that publishes 1 to 4 stories ends `error: NotImplementedError: ...` (exit 1) after the
edition file is written.

P8 (run orchestration and resume; PRD sections 5.1 and 12 criteria 7 and 8; TDD sections 4 and 6;
pipeline/README.md CLI, Run folder, Alert output). This is the contract P8's tests are written from:

- **A run** is `python -m pipeline run ... --out <runs>/<date>/v1/`: version 1, `--out` is its folder.
  Every stage runs in order through `run_stages`; state already in `--out` is reused (resume, below).
- **Resume** (criterion 8; the 6:07 retry is the same command with the same `--out`). Fetch, cluster
  and select reuse `state/<stage>.json` once it exists (final for the version); score and summarise
  reuse their `score.jsonl` and `summary.jsonl` lines and send only clusters or stories with no line
  yet; full text reuses `<artifacts>/full_text.json` when it covers exactly the selected stories.
  Thin check and validate are code and always run again. So a restart after `--kill-after score`
  makes no cluster or score call and resumes at summarise; a restart after publishing makes no model
  call, leaves the published file as it is (P7) and writes the summary line again.
- **The end of a run** (`finish`, after publish). `summary.txt` is one line and the exit code says
  which (README "Alert output"): 5 or more stories in the published edition → `ok <n> stories`, exit
  0 (P8). 1 to 4 stories (`thin <n> stories`, exit 6) and `source-down: ...` (exit 5) are P9's; until
  P9, `finish` raises `NotImplementedError` for them, which ends the run `error: ...` (exit 1)
  with the edition already published. `<n>` is the number of stories in the published edition.
- **Budget** (TDD section 7). A `CostCapError` from the meter anywhere in the run stops it with exit 2
  and `summary.txt` exactly `str(error)` (`cost-cap <run or month>: $<spent> + $<reserved> > $<cap>`),
  before publishing, so nothing is published and `edition.json` is not written. Precedence: 2, then
  3, then 4, then 1 (any other exception, `error: <type>: <message>`), then 5, 6, 0. `--kill-after`
  is not an alert: exit 9, no `summary.txt`.
- **`--rerun`** (`plan_rerun`, then `copy_reused`, then the same `run_stages`). `--out` names the
  latest version's folder `<runs>/<date>/v<n>/` (`version_of`); the run is version `n + 1` in the
  sibling folder `v<n+1>/`, which must not exist yet, and nothing in `v<n>/` is ever written. The
  edition date still comes from `--now`. The stages before `--from <stage>` (default `select`, so
  fetch, cluster and score) are the reused stages; their saved outputs are copied from `v<n>/` into
  `v<n+1>/` before any stage runs (`REUSED_FILES`): `state/fetch.json`, `state/cluster.json`,
  `score.jsonl`, `state/select.json`, `summary.jsonl`, and for full_text the artifact file
  `artifacts/<date>/v<n>/full_text.json` to `artifacts/<date>/v<n+1>/full_text.json`. `log.jsonl`
  rows whose `stage` is a reused stage with a state file (fetch, cluster, select) are copied too, in
  order, because those stages don't run again and so don't log again; score's `refused`, thin_check's
  `thin_source` and summarise's `summary_failed` rows are not copied, because those stages run again
  on the copied lines and log again. Never copied: `cost.jsonl` (each rerun is a new run against the
  $1 run cap; the month cap already counts every version's file), `summary.txt`, `edition.json`. The
  stages from `--from` on then run as in a resume: a reused stage with a state file is read, not
  run, and score and summarise send only what has no line (so a default rerun makes no cluster
  call and no score call, unless version n left a cluster unscored). Publish writes
  `<editions>/<date>.v<n+1>.json`; version n's file stays.
- **`--from <stage>`** needs `--rerun`; alone it is an error (exit 1, nothing written). `--from
  fetch` reuses nothing. `--from validate` and `--from publish` reuse up to summarise.
- **Rerun errors** (`RerunError`): `--out` not named `v<n>` (n >= 1) or not a folder; a later
  version `v<m>` (m > n) already beside it, including `v<n+1>`; a reused stage's state file
  (`state/fetch.json`, `state/cluster.json`, `state/select.json`) missing in `v<n>/`. These are found
  before anything is written: exit 1, an `error: RerunError: <message>` console line, and no file
  written anywhere (no `summary.txt` in `v<n>/`, no `v<n+1>/`). A missing `score.jsonl`,
  `summary.jsonl` or full-text artifact is not an error: that stage then sends or fetches what it
  needs. Once `v<n+1>/` exists, any later failure writes its `summary.txt` there, never in `v<n>/`.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pipeline import stages
from pipeline.fetch import edition_date
from pipeline.health import EXIT_SOURCE_DOWN as EXIT_SOURCE_DOWN  # P9; re-exported
from pipeline.health import EXIT_THIN as EXIT_THIN  # P9: published with 1 to THIN_BELOW - 1 stories
from pipeline.health import THIN_BELOW  # PRD section 5.2 floor: fewer stories than this is a thin edition
from pipeline.meter import CostCapError
from pipeline.models import (
    ClusterOutput,
    FetchOutput,
    FullTextOutput,
    Model,
    PublishOutput,
    RunContext,
    SelectOutput,
    ValidateOutput,
)

log = logging.getLogger("pipeline.run")

STAGES = ("fetch", "cluster", "score", "select", "full_text", "thin_check", "summarise", "validate", "publish")
EXIT_OK = 0  # `ok <n> stories`: published with at least THIN_BELOW stories (P8)
EXIT_ERROR = 1
EXIT_COST_CAP = 2  # the meter refused a call: `summary.txt` is `str(CostCapError)`, nothing published (P8)
EXIT_INVALID = 3  # validate failed: `invalid: <first error>`, nothing published (P7)
EXIT_EMPTY = 4  # 0 stories: `empty: 0 stories`, nothing published (P7)
# The run's artifact folder for fetched article text, under the working directory (the repo root in
# production, where the data branch is checked out at ./data/). Git-ignored; the workflow uploads it
# as a 3-day Actions artifact (TDD section 6). Never under --out, which is committed.
ARTIFACTS = Path("artifacts")
EXIT_KILLED = 9

DEFAULT_FROM = "select"  # `--rerun` without `--from` redoes select onward, reusing fetch, cluster, score
# What a rerun copies from v<n>/ into v<n+1>/ for each reused stage, as paths inside the run folder.
# full_text's output lives in the artifact folder (ARTIFACTS/<date>/v<n>/full_text.json), never the run
# folder; thin_check, validate and publish save nothing and always run again.
REUSED_FILES: Mapping[str, tuple[str, ...]] = {
    "fetch": ("state/fetch.json",),
    "cluster": ("state/cluster.json",),
    "score": ("score.jsonl",),
    "select": ("state/select.json",),
    "summarise": ("summary.jsonl",),
}
STATE_STAGES = ("fetch", "cluster", "select")  # final once written; required in v<n>/ when reused
FULL_TEXT_FILE = "full_text.json"  # in the run's artifact folder
_VERSION_NAME = re.compile(r"v([1-9][0-9]*)")  # a run folder's name: v1, v2, ... (never v0 or v01)


class RerunError(ValueError):
    """`--rerun` can't start: a bad or not-latest `--out`, or a reused stage's state file missing.
    Raised before anything is written (module docstring, "Rerun errors")."""


@dataclass(frozen=True)
class Rerun:
    """A planned `--rerun` (module docstring): copy `reused` stages from `previous` into `out_dir`."""

    previous: Path  # --out: <runs>/<date>/v<n>/, read only
    out_dir: Path  # <runs>/<date>/v<n+1>/, the new run folder (doesn't exist when planned)
    version: int  # n + 1
    from_stage: str  # the first stage redone: --from, or DEFAULT_FROM
    reused: tuple[str, ...]  # every stage before from_stage, in STAGES order


class Killed(Exception):
    """`--kill-after <stage>`: stop as a crash would (exit 9, no summary.txt)."""


def parse_now(value: str) -> datetime:
    now = datetime.fromisoformat(value)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError(f"--now needs an offset, e.g. 2026-12-11T05:07:00+05:30: {value!r}")
    return now


def context(args: argparse.Namespace, rerun: Rerun | None = None) -> RunContext:
    """The RunContext for the CLI arguments. With a planned `rerun`, the version is `rerun.version`
    and the run folder `rerun.out_dir`, and the artifact folder is `ARTIFACTS/<date>/v<version>`;
    without, version 1 in `--out` (README: without `--rerun` the run is version 1)."""
    now = parse_now(args.now)

    def path(value: str | None) -> Path | None:
        return Path(value) if value else None

    version = rerun.version if rerun is not None else 1
    out_dir = rerun.out_dir if rerun is not None else Path(args.out)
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
        out_dir=out_dir,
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
    published = stages.publish(ctx, validated)
    _checkpoint("publish", kill_after)
    return finish(ctx, validated, published)


def finish(ctx: RunContext, validated: ValidateOutput, published: PublishOutput) -> int:
    """After publishing: write the one-line `summary.txt` and return the exit code (module docstring,
    "The end of a run"). `validated` has no errors and at least one story; `<n>` is its story count.
    P8: n >= THIN_BELOW → `ok <n> stories`, EXIT_OK. P9 adds `thin <n> stories` (EXIT_THIN) and
    `source-down: <ids>` (EXIT_SOURCE_DOWN; with a thin edition `source-down: <ids>; thin <n> stories`).
    P9 contract (pipeline/health.py): `h = health.check(ctx, n)`, then `health.record(ctx, h)`,
    `write_summary(ctx.out_dir, h.line())`, return `h.exit_code()`, for every n >= 1, so an edition
    of 5 or more stories with a feed down exits 5 too."""
    stories = validated.edition.get("stories")
    n = len(stories) if isinstance(stories, list) else 0
    if n >= THIN_BELOW:
        write_summary(ctx.out_dir, f"ok {n} stories")
        return EXIT_OK
    raise NotImplementedError(f"P9: thin edition ({n} stories) after publishing {published.path}")


def version_of(folder: Path) -> int:
    """The version a run folder holds, from its name: `v1` → 1, `v12` → 12. Raises `RerunError` for
    any other name (`v0`, `v`, `v01`, `1`, `latest`), with or without a trailing slash."""
    match = _VERSION_NAME.fullmatch(folder.name)
    if match is None:
        raise RerunError(f"--out must be a run folder named v<n> (n >= 1): {str(folder)!r}")
    return int(match.group(1))


def plan_rerun(previous: Path, from_stage: str | None = None) -> Rerun:
    """Plan `--rerun` from `previous` (`--out`, the latest version's folder `<runs>/<date>/v<n>/`).
    Reads only; writes nothing. Returns `Rerun(previous, previous.parent / f"v{n + 1}", n + 1,
    from_stage or DEFAULT_FROM, <the STAGES before it>)`. Raises `RerunError` when `previous` is not
    an existing folder named `v<n>`, when any `v<m>` with m > n is beside it, or when a reused stage
    in STATE_STAGES has no `state/<stage>.json` in `previous`; also for a `from_stage` not in STAGES."""
    stage = from_stage or DEFAULT_FROM
    if stage not in STAGES:
        raise RerunError(f"--from must be one of {', '.join(STAGES)}: {stage!r}")
    n = version_of(previous)
    if not previous.is_dir():
        raise RerunError(f"--out is not an existing folder: {str(previous)!r}")
    later = sorted(
        m for m in (_version_or_none(p.name) for p in previous.parent.iterdir()) if m is not None and m > n
    )
    if later:
        raise RerunError(f"--out is v{n}, but v{later[-1]} is beside it; rerun from the latest version")
    reused = STAGES[: STAGES.index(stage)]
    for name in reused:
        if name in STATE_STAGES and not (previous / "state" / f"{name}.json").is_file():
            raise RerunError(f"{name} is reused but {str(previous / 'state' / f'{name}.json')!r} is missing")
    return Rerun(previous=previous, out_dir=previous.parent / f"v{n + 1}", version=n + 1,
                 from_stage=stage, reused=reused)


def _version_or_none(name: str) -> int | None:
    match = _VERSION_NAME.fullmatch(name)
    return int(match.group(1)) if match else None


def copy_reused(rerun: Rerun, artifacts_root: Path) -> None:
    """Create `rerun.out_dir` and copy into it what the reused stages saved in `rerun.previous`
    (module docstring, "`--rerun`"): each REUSED_FILES path that exists, byte for byte; the
    `log.jsonl` rows (in order, unchanged) whose `stage` is a reused STATE_STAGES stage; and, when
    full_text is reused, `artifacts_root/v<n>/FULL_TEXT_FILE` to `artifacts_root/v<n+1>/` if it
    exists. `artifacts_root` is `ARTIFACTS/<date>` (the edition date from `--now`). Never copies
    `cost.jsonl`, `summary.txt`, `edition.json` or anything else. Never writes in `rerun.previous`."""
    previous, out_dir = rerun.previous, rerun.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in rerun.reused:
        for rel in REUSED_FILES.get(name, ()):
            src = previous / rel
            if src.is_file():
                dst = out_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
    log_stages = {name for name in rerun.reused if name in STATE_STAGES}
    log_src = previous / "log.jsonl"
    if log_stages and log_src.is_file():
        kept = [line for line in log_src.read_text(encoding="utf-8").splitlines(keepends=True)
                if line.strip() and _log_stage(line) in log_stages]
        if kept:
            (out_dir / "log.jsonl").write_text("".join(row if row.endswith("\n") else row + "\n" for row in kept),
                                               encoding="utf-8")
    if "full_text" in rerun.reused:
        src = artifacts_root / previous.name / FULL_TEXT_FILE
        if src.is_file():
            dst = artifacts_root / out_dir.name / FULL_TEXT_FILE
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)


def _log_stage(line: str) -> object:
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        return None
    return row.get("stage") if isinstance(row, dict) else None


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
    """Run the CLI (module docstring): exit 0 ok, 2 cost cap, 3 invalid, 4 empty, 9 killed, 1 any
    other error (5 and 6 arrive with P9). `--from` without `--rerun`, and any error while planning a
    rerun (before `v<n+1>/` exists), exit 1 with a console `error:` line and write no file."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.from_stage and not args.rerun:
        log.error("error: --from needs --rerun")
        return EXIT_ERROR
    rerun: Rerun | None = None
    if args.rerun:
        try:
            rerun = plan_rerun(Path(args.out), args.from_stage)
            day: date = edition_date(parse_now(args.now))
        except Exception as e:
            log.error("error: %s: %s", type(e).__name__, e)
            return EXIT_ERROR
    out_dir = rerun.out_dir if rerun is not None else Path(args.out)
    try:
        if rerun is not None:
            copy_reused(rerun, ARTIFACTS / day.isoformat())
        ctx = context(args, rerun)
        return run_stages(ctx, args.kill_after)
    except Killed as k:
        log.warning("killed after %s (--kill-after)", k)
        return EXIT_KILLED
    except CostCapError as e:  # module docstring, "Budget": before publishing, so nothing is published
        log.error("stopped: %s", e)
        write_summary(out_dir, str(e))
        return EXIT_COST_CAP
    except Exception as e:
        log.exception("run failed")
        write_summary(out_dir, f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
