"""The health step: thin-edition and source-down alerts after publishing (issue P9).

Sources: PRD section 9; TDD section 11 ("Thin edition", "Source down", "Each failure writes a
one-line reason ... The health step records sent alerts in the run log, so each problem emails
once"); pipeline/README.md "Alert output" and `--health`.

Where it runs. `pipeline.run.finish` calls it once, after `publish` and only when validate passed
with at least one story (exits 2, 3, 4 and 1 are decided earlier and never reach it). There is no
separate health CLI.

Inputs.
- `n`: the number of stories in the published edition (1 or more).
- `--health <file>` (`RunContext.health_file`): `{"<source id>": <consecutive failures>}` as
  `pipeline.fetch.update_health` rewrote it during this run's fetch (+1 for a feed that failed,
  0 for one that worked, other ids kept). None or a missing file means all zero, so source-down
  never fires. A file that isn't a JSON object of ints is an error (`ValueError`).
- `--sources <file>` (`RunContext.sources_file`): only feeds in the current list can be down, in
  file order. A count left behind for a feed no longer listed never alerts.

Rules.
- **Thin:** `n < THIN_BELOW` (1 to 4 stories). The edition is already published; the alert exists
  only to send the email.
- **Source down:** a listed feed whose count is exactly `SOURCE_DOWN_AT` (3). A 4th, 5th ...
  consecutive failure has count 4, 5 ... and doesn't alert again; a success resets the count to 0
  (fetch does that), so a later outage alerts again at its 3rd failure. Once per outage.

Outputs (`Health`).
- `Health.line()`, the one line `run.finish` writes to `summary.txt` (README "Alert output"):
  - nothing to alert: `ok <n> stories` (exit 0, `EXIT_OK`)
  - thin only: `thin <n> stories` (exit 6, `EXIT_THIN`)
  - source down only: `source-down: <id>, <id>` (exit 5, `EXIT_SOURCE_DOWN`)
  - both: `source-down: <id>, <id>; thin <n> stories` (exit 5)
  Ids are joined with `", "`, in `--sources` order.
- `Health.exit_code()`: the exit code above (5 wins over 6, 6 over 0).
- `log_rows(...)`: one `log.jsonl` row per alert raised, appended to the run folder's `log.jsonl`
  by `record` (the run log records sent alerts, TDD section 11), in the README "Log lines" shape:
  `{"stage": "health", "id": <source id>, "topic": null, "score": null, "kept": false,
  "decision": "source_down", "reason": "<source id> failed <count> runs in a row"}` per down feed
  (in `--sources` order), then for a thin edition `{"stage": "health", "id": "<date>.v<version>",
  "topic": null, "score": null, "kept": true, "decision": "thin", "reason": "<n> stories, fewer than
  5"}`. No row when nothing alerts.

Files. Reads `ctx.health_file` and `ctx.sources_file`; never writes the health file (fetch owns it).
Appends to `<out>/log.jsonl` (`record`). `summary.txt` is written by `run.finish`, not here.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pipeline.models import RunContext
from pipeline.sources import load_sources

EXIT_OK = 0  # `ok <n> stories`
EXIT_SOURCE_DOWN = 5  # `source-down: <ids>` (with `; thin <n> stories` when also thin)
EXIT_THIN = 6  # `thin <n> stories`: published with 1 to THIN_BELOW - 1 stories
THIN_BELOW = 5  # PRD section 5.2 floor: fewer stories than this is a thin edition
SOURCE_DOWN_AT = 3  # consecutive failed runs that raise source-down, exactly once per outage


@dataclass(frozen=True)
class Health:
    """The health step's verdict for one published edition (module docstring, "Outputs")."""

    stories: int  # n, the published edition's story count (>= 1)
    down: tuple[str, ...]  # source ids whose count is exactly SOURCE_DOWN_AT, in --sources order

    @property
    def thin(self) -> bool:
        """`stories < THIN_BELOW`."""
        return self.stories < THIN_BELOW

    def line(self) -> str:
        """The `summary.txt` line: `ok <n> stories`, `thin <n> stories`, `source-down: <ids>` or
        `source-down: <ids>; thin <n> stories`."""
        thin = f"thin {self.stories} stories"
        if self.down:
            down = f"source-down: {', '.join(self.down)}"
            return f"{down}; {thin}" if self.thin else down
        return thin if self.thin else f"ok {self.stories} stories"

    def exit_code(self) -> int:
        """EXIT_SOURCE_DOWN if any feed is down, else EXIT_THIN if thin, else EXIT_OK."""
        if self.down:
            return EXIT_SOURCE_DOWN
        return EXIT_THIN if self.thin else EXIT_OK


def read_counts(path: Path | None) -> dict[str, int]:
    """The `--health` file's counts. None or a missing file → `{}`. Raises `ValueError` when the
    file isn't a JSON object whose values are all ints."""
    if path is None or not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"{path}: not JSON: {e}") from e
    # bool is an int subclass in Python, but `true` is not a count.
    if not isinstance(loaded, dict) or not all(isinstance(v, int) and not isinstance(v, bool)
                                               for v in loaded.values()):
        raise ValueError(f"{path}: expected {{\"<source id>\": <count>}}")
    return {str(k): v for k, v in loaded.items()}


def source_down(counts: Mapping[str, int], feed_ids: Sequence[str]) -> tuple[str, ...]:
    """The ids in `feed_ids` (kept in that order) whose count is exactly SOURCE_DOWN_AT. Ids in
    `counts` but not in `feed_ids` are ignored; an id missing from `counts` counts as 0."""
    return tuple(fid for fid in feed_ids if counts.get(fid, 0) == SOURCE_DOWN_AT)


def check(ctx: RunContext, stories: int) -> Health:
    """The verdict for a published edition of `stories` stories: reads `ctx.health_file`
    (`read_counts`) and the feed ids of `ctx.sources_file`, then `source_down`. Writes nothing."""
    counts = read_counts(ctx.health_file)
    feed_ids = [feed.id for feed in load_sources(ctx.sources_file)]
    return Health(stories=stories, down=source_down(counts, feed_ids))


def log_rows(ctx: RunContext, health: Health) -> list[dict[str, object]]:
    """The `log.jsonl` rows for the alerts in `health` (module docstring, "Outputs"); `[]` when
    nothing alerts. The thin row's id is `<ctx.edition_date>.v<ctx.edition_version>`. `health.down`
    names the counts; the reason quotes SOURCE_DOWN_AT for each down feed."""
    rows: list[dict[str, object]] = [
        {"stage": "health", "id": sid, "topic": None, "score": None, "kept": False,
         "decision": "source_down", "reason": f"{sid} failed {SOURCE_DOWN_AT} runs in a row"}
        for sid in health.down
    ]
    if health.thin:
        rows.append({"stage": "health", "id": f"{ctx.edition_date.isoformat()}.v{ctx.edition_version}",
                     "topic": None, "score": None, "kept": True, "decision": "thin",
                     "reason": f"{health.stories} stories, fewer than {THIN_BELOW}"})
    return rows


def record(ctx: RunContext, health: Health) -> None:
    """Append `log_rows(ctx, health)` to `<ctx.out_dir>/log.jsonl`, one JSON object per line."""
    rows = log_rows(ctx, health)
    if not rows:
        return
    with (ctx.out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
