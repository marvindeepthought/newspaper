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
and `--rerun`/`--from` (below). P9 adds the health step in `finish` (pipeline/health.py): thin
editions (exit 6) and source-down (exit 5), after the edition file is written.

P8 (run orchestration and resume; PRD sections 5.1 and 12 criteria 7 and 8; TDD sections 4 and 6;
pipeline/README.md CLI, Run folder, Alert output). This is the contract P8's tests are written from:

- **A run** is `python -m pipeline run ... --out <runs>/<date>/v1/`: `--out` is its folder, and its
  version comes from that folder's name (`version_from_out`, owner's card 10 Dec): `v<n>` (n >= 1) is
  version n, with artifact folder `artifacts/<date>/v<n>/` and edition `<date>.v<n>.json`, so a crashed
  rerun's `v2/` is resumed by running again without `--rerun` with `--out .../v2/`; any other name
  (`latest`, `out`, `v0`, `v01`) is version 1. Every stage runs in order through `run_stages`; state
  already in `--out` is reused (resume, below).
- **Resume** (criterion 8; the 6:07 retry is the same command with the same `--out`). Fetch, cluster
  and select reuse `state/<stage>.json` once it exists (final for the version); score and summarise
  reuse their `score.jsonl` and `summary.jsonl` lines and send only clusters or stories with no line
  yet; full text reuses `<artifacts>/full_text.json` when it covers exactly the selected stories.
  Thin check and validate are code and always run again. So a restart after `--kill-after score`
  makes no cluster or score call and resumes at summarise; a restart after publishing makes no model
  call, leaves the published file as it is (P7) and writes the summary line again.
- **The end of a run** (`finish`, after publish). `summary.txt` is one line and the exit code says
  which (README "Alert output"): 5 or more stories in the published edition → `ok <n> stories`, exit
  0 (P8). 1 to 4 stories → `thin <n> stories`, exit 6; a feed at exactly 3 consecutive failures →
  `source-down: <ids>`, exit 5 (with `; thin <n> stories` when also thin) (P9, pipeline/health.py).
  The edition is already published either way. `<n>` is the number of stories in the published edition.
- **Budget** (TDD section 7). A `CostCapError` from the meter anywhere in the run stops it with exit 2
  and `summary.txt` exactly `str(error)` (`cost-cap <run or month>: $<spent> + $<reserved> > $<cap>`),
  before publishing, so nothing is published and `edition.json` is not written. Precedence: 2, then
  3, then 4, then 1 (any other exception, `error: <type>: <message>`), then 7 (O7), 5, 6, 0. `--kill-after`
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
  (`state/fetch.json`, `state/cluster.json`, `state/select.json`) missing in `v<n>/`; `--now`'s IST
  date not the date the folder above `--out` is named for (`check_date_folder`, owner's card 10 Dec;
  also checked for a plain run whose `--out` is named `v<n>`, and skipped when that folder is not named
  as a real `YYYY-MM-DD` date). These are found
  before anything is written: exit 1, an `error: RerunError: <message>` console line, and no file
  written anywhere (no `summary.txt` in `v<n>/`, no `v<n+1>/`). A missing `score.jsonl`,
  `summary.jsonl` or full-text artifact is not an error: that stage then sends or fetches what it
  needs. Once `v<n+1>/` exists, any later failure writes its `summary.txt` there, never in `v<n>/`.

🆕 O7 (backup stories; pipeline/README.md, "Backup stories (issue O7)"; pipeline/promote.py):

- Select also writes `state/reserves.json` (`selection.reserves`), before `state/select.json`; once
  `state/select.json` exists both are reused, and a missing `state/reserves.json` means no reserves.
- Right after summarise, as part of that stage, `promote.run` refills the edition toward 20 from the
  reserves; validate and publish get the surviving kept stories plus the promoted reserves. A
  `CostCapError` during promotion ends promotion only (promote.py), so the run publishes what is
  done and then alerts: `cost-cap-published: <str(error)>; <health line>`, exit 7
  (`EXIT_COST_CAP_PUBLISHED`, overriding 0, 5 and 6; his card, 27 Dec). A cost cap before
  promotion is still exit 2.
- `--rerun` copies `state/reserves.json` with `state/select.json`, and
  `artifacts/<date>/v<n>/reserve_full_text.json` with `full_text.json`; `promote` log rows are never
  copied (promotion runs again and logs again).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pipeline import health, promote, selection, stages
from pipeline.fetch import edition_date
from pipeline.health import EXIT_SOURCE_DOWN as EXIT_SOURCE_DOWN  # P9; re-exported
from pipeline.health import EXIT_THIN as EXIT_THIN  # P9: published with 1 to THIN_BELOW - 1 stories
from pipeline.health import THIN_BELOW as THIN_BELOW  # PRD section 5.2 floor: fewer stories than this is a thin edition
from pipeline.meter import CostCapError
from pipeline.models import (
    ClusterOutput,
    FeedItem,
    FetchOutput,
    FullTextOutput,
    Model,
    PublishOutput,
    ReserveOutput,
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
# 🆕 O7 (his card, 27 Dec): a cost cap ended promotion and the edition then published:
# `cost-cap-published: <str(error)>; <health line>`; overrides 0, 5 and 6.
EXIT_COST_CAP_PUBLISHED = 7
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
RESERVE_FULL_TEXT_FILE = promote.RESERVE_FULL_TEXT_FILE  # 🆕 O7: copied with full_text.json
# 🆕 O7: copied with state/select.json when it exists; a pre-O7 v<n> has none (no reserves, not an error)
RESERVES_FILE = "state/reserves.json"
_VERSION_NAME = re.compile(r"v([1-9][0-9]*)")  # a run folder's name: v1, v2, ... (never v0 or v01)
_DATE_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # a date folder's name: <runs>/<YYYY-MM-DD>/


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


@dataclass
class HeldoutCount:
    """R1 fix round 2: how many fetched items this run's held-out filter dropped, handed from
    `run_stages` to `recordings.finish` (the manifest's `heldout_dropped`). 0 when nothing was
    filtered (a run that doesn't record, or a resume that reused `state/fetch.json`)."""

    dropped: int = 0


class Killed(Exception):
    """`--kill-after <stage>`: stop as a crash would (exit 9, no summary.txt)."""


def parse_now(value: str) -> datetime:
    now = datetime.fromisoformat(value)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError(f"--now needs an offset, e.g. 2026-12-11T05:07:00+05:30: {value!r}")
    return now


def context(args: argparse.Namespace, rerun: Rerun | None = None) -> RunContext:
    """The RunContext for the CLI arguments. With a planned `rerun`, the version is `rerun.version`
    and the run folder `rerun.out_dir`; without, the run folder is `--out` and the version comes from
    its name (`version_from_out`: `v<n>` → n, any other name → 1). Either way the artifact folder is
    `ARTIFACTS/<date>/v<version>`, with the edition date from `--now`. The date-folder check
    (`check_date_folder`) is `main`'s, before this is called.

    O5: `--month-costs <dir>` (repeatable) becomes `RunContext.month_cost_dirs`, in order, and
    `llm.make_meter` passes it as `Meter(extra_cost_roots=...)` (pipeline/devcost.py). A folder
    that doesn't exist counts 0."""
    now = parse_now(args.now)

    def path(value: str | None) -> Path | None:
        return Path(value) if value else None

    version = rerun.version if rerun is not None else version_from_out(Path(args.out))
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
        month_cost_dirs=tuple(Path(d) for d in getattr(args, "month_costs", None) or ()),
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


def run_stages(ctx: RunContext, kill_after: str | None = None, heldout: HeldoutCount | None = None) -> int:
    """Run the stages in order. Fetch's, cluster's and select's state files, once written, are final
    for this version (TDD §6), so a restart makes no new cluster call and doesn't select again.

    R1 fix round 2 (pipeline/README.md, "Held-out filter"): a run that records
    (`recordings.record_dir_for` returns a folder) drops held-out items after fetch and before
    `state/fetch.json` is written, and stores the count in `heldout`. It reads the split files
    before fetching, so unreadable ones stop the run (`RecordingError`) before any model call and
    before any state is written. A run that doesn't record never reads them."""
    state = _state_path(ctx, "fetch")
    if state.exists():
        fetched = FetchOutput.model_validate_json(state.read_text(encoding="utf-8"))
        log.info("fetch: reusing %s", state)
    else:
        drop = _heldout_predicate(ctx)
        fetched = stages.fetch(ctx)
        if drop is not None:
            kept = [it for it in fetched.items if not drop(it)]
            dropped = len(fetched.items) - len(kept)
            fetched = fetched.model_copy(update={"items": kept})
            log.info("heldout_dropped: %d", dropped)
            if heldout is not None:
                heldout.dropped = dropped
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
    reserves_state = _state_path(ctx, "reserves")
    if state.exists():
        selected = SelectOutput.model_validate_json(state.read_text(encoding="utf-8"))
        log.info("select: reusing %s", state)
        # 🆕 O7: a pre-O7 run (or a v<n> copied from one) has no reserves file: no reserves.
        reserves = (ReserveOutput.model_validate_json(reserves_state.read_text(encoding="utf-8"))
                    if reserves_state.exists() else ReserveOutput(reserves=[]))
    else:
        selected = stages.select(ctx, clusters, scores)
        reserves = selection.reserves(clusters, scores)
        _write_state(ctx, "reserves", reserves)  # before select.json, so select.json implies it
        _write_state(ctx, "select", selected)
    _checkpoint("select", kill_after)
    bodies = _full_text(ctx, selected, clusters)
    _checkpoint("full_text", kill_after)
    thin = stages.thin_check(ctx, selected, bodies)
    _checkpoint("thin_check", kill_after)
    summaries = stages.summarise(ctx, selected, bodies, thin)  # summary.jsonl is its resume state
    # 🆕 O7: promotion is part of summarise; from here `selected` is the published set.
    selected, summaries, cost_cap = promote.run(ctx, selected, reserves, clusters, bodies, summaries)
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
    return finish(ctx, validated, published, cost_cap)


def _heldout_predicate(ctx: RunContext) -> Callable[[FeedItem], bool] | None:
    """The held-out filter for a recording run, or None for a run that doesn't record."""
    from pipeline import recordings

    if recordings.record_dir_for(ctx.out_dir, ctx.replies_dir, os.environ) is None:
        return None
    held = recordings.load_heldout()
    return recordings.heldout_filter(held, frozenset(row.id for row in held))


def finish(ctx: RunContext, validated: ValidateOutput, published: PublishOutput,
           cost_cap: str | None = None) -> int:
    """After publishing: write the one-line `summary.txt` and return the exit code (module docstring,
    "The end of a run"). `validated` has no errors and at least one story; `<n>` is its story count.
    The health step (pipeline/health.py) decides it for every n >= 1: `h = health.check(ctx, n)`, then
    `health.record(ctx, h)`, `write_summary(ctx.out_dir, h.line())`, return `h.exit_code()`. So
    n >= THIN_BELOW with no feed down → `ok <n> stories`, EXIT_OK; 1 to 4 → `thin <n> stories`,
    EXIT_THIN; a feed down → `source-down: <ids>` (`; thin <n> stories` when also thin),
    EXIT_SOURCE_DOWN, also for 5 or more stories. `published` is not read: the edition is final.
    🆕 O7: `cost_cap` (the CostCapError line that ended promotion, or None) turns the line into
    `cost-cap-published: <cost_cap>; <health line>` and the exit into EXIT_COST_CAP_PUBLISHED; the
    health counts are still recorded."""
    stories = validated.edition.get("stories")
    n = len(stories) if isinstance(stories, list) else 0
    verdict = health.check(ctx, n)
    health.record(ctx, verdict)
    if cost_cap is not None:
        write_summary(ctx.out_dir, f"cost-cap-published: {cost_cap}; {verdict.line()}")
        return EXIT_COST_CAP_PUBLISHED
    write_summary(ctx.out_dir, verdict.line())
    return verdict.exit_code()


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


def version_from_out(out: Path) -> int:
    """A plain run's version (no `--rerun`): n when `--out` is named `v<n>` (n >= 1, as `version_of`
    reads it), so a crashed rerun's `v2/` resumes as version 2; 1 for any other name (`latest`, `out`,
    `v0`, `v01`). Owner's card, 10 Dec."""
    return _version_or_none(out.name) or 1


def _date_folder(out: Path) -> date | None:
    """The date the folder directly above `out` is named for (`<runs>/<YYYY-MM-DD>/v<n>/`), or None
    when its name is not `YYYY-MM-DD` or not a real date (`2026-13-45`)."""
    name = out.parent.name
    if _DATE_NAME.fullmatch(name) is None:
        return None
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None


def check_date_folder(out: Path, day: date) -> None:
    """Raise `RerunError` when the folder above `out` is named for a date other than `day` (the IST
    date of `--now`), so no run writes one day's edition into another day's folder. Nothing to compare,
    and no error, when that folder is not named as a date. Owner's card, 10 Dec."""
    folder_day = _date_folder(out)
    if folder_day is not None and folder_day != day:
        raise RerunError(f"--now is {day.isoformat()} in IST, but --out is under {folder_day.isoformat()}: "
                         f"{str(out)!r}")


def copy_reused(rerun: Rerun, artifacts_root: Path) -> None:
    """Create `rerun.out_dir` and copy into it what the reused stages saved in `rerun.previous`
    (module docstring, "`--rerun`"): each REUSED_FILES path that exists, byte for byte; the
    `log.jsonl` rows (in order, unchanged) whose `stage` is a reused STATE_STAGES stage; and, when
    full_text is reused, `artifacts_root/v<n>/FULL_TEXT_FILE` to `artifacts_root/v<n+1>/` if it
    exists. 🆕 O7: `RESERVES_FILE` with select, and `RESERVE_FULL_TEXT_FILE` with full_text, each
    when it exists. `artifacts_root` is `ARTIFACTS/<date>` (the edition date from `--now`). Never copies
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
    if "select" in rerun.reused and (previous / RESERVES_FILE).is_file():
        dst = out_dir / RESERVES_FILE
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(previous / RESERVES_FILE, dst)
    log_stages = {name for name in rerun.reused if name in STATE_STAGES}
    log_src = previous / "log.jsonl"
    if log_stages and log_src.is_file():
        kept = [line for line in log_src.read_text(encoding="utf-8").splitlines(keepends=True)
                if line.strip() and _log_stage(line) in log_stages]
        if kept:
            (out_dir / "log.jsonl").write_text("".join(row if row.endswith("\n") else row + "\n" for row in kept),
                                               encoding="utf-8")
    if "full_text" in rerun.reused:
        for name in (FULL_TEXT_FILE, RESERVE_FULL_TEXT_FILE):
            src = artifacts_root / previous.name / name
            if src.is_file():
                dst = artifacts_root / out_dir.name / name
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
    rerun (before `v<n+1>/` exists), or a date-folder mismatch (`check_date_folder`, for `--rerun` and
    for a plain run whose `--out` is named `v<n>`), exit 1 with a console `error:` line and write no file."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.from_stage and not args.rerun:
        log.error("error: --from needs --rerun")
        return EXIT_ERROR
    rerun: Rerun | None = None
    if args.rerun:
        try:
            rerun = plan_rerun(Path(args.out), args.from_stage)
            day: date = edition_date(parse_now(args.now))
            check_date_folder(Path(args.out), day)
        except Exception as e:
            log.error("error: %s: %s", type(e).__name__, e)
            return EXIT_ERROR
    elif _version_or_none(Path(args.out).name) is not None:
        # A plain run into v<n> (a resume of that version): the same date check, before anything is
        # written. A bad --now is left to `context`, which fails as before (summary.txt, exit 1).
        try:
            plain_day = edition_date(parse_now(args.now))
        except ValueError:
            pass
        else:
            try:
                check_date_folder(Path(args.out), plain_day)
            except RerunError as e:
                log.error("error: %s: %s", type(e).__name__, e)
                return EXIT_ERROR
    out_dir = rerun.out_dir if rerun is not None else Path(args.out)
    code = EXIT_ERROR
    heldout = HeldoutCount()
    try:
        code = _run(args, rerun, out_dir, heldout)
    finally:
        code = _finish_recording(args, out_dir, code, heldout)
    return code


def _finish_recording(args: argparse.Namespace, out_dir: Path, code: int,
                      heldout: HeldoutCount | None = None) -> int:
    """R1 (pipeline/README.md, "Real recordings"): a live run with only the test key ends by
    finishing its recording set (`recordings.finish`), even when the run failed, so the set is
    marked `complete: false`. When the article-text guard finds a fetched page's words in the set,
    the set is deleted and the run fails: exit 1 with an `error: RecordingError:` line naming the
    file. Any other run records nothing and keeps its exit code."""
    from pipeline import recordings

    record_dir = recordings.record_dir_for(out_dir, Path(args.replies) if args.replies else None, os.environ)
    if record_dir is None:
        return code
    try:
        now = parse_now(args.now)
        artifacts = ARTIFACTS / edition_date(now).isoformat() / f"v{version_from_out(out_dir)}"
        recordings.finish(record_dir, out_dir, artifacts, Path(args.sources), now, os.environ,
                          heldout_dropped=heldout.dropped if heldout is not None else 0)
    except Exception as e:
        log.error("error: %s: %s", type(e).__name__, e)
        write_summary(out_dir, f"error: {type(e).__name__}: {e}")
        return EXIT_ERROR
    return code


def _run(args: argparse.Namespace, rerun: Rerun | None, out_dir: Path, heldout: HeldoutCount | None = None) -> int:
    try:
        if rerun is not None:
            copy_reused(rerun, ARTIFACTS / edition_date(parse_now(args.now)).isoformat())
        ctx = context(args, rerun)
        return run_stages(ctx, args.kill_after, heldout)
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
